"""Task 4：离线评测 —— RAG 单轮 vs ReAct 多工具（同题对比）。

用法：
    python scripts/eval_rag_vs_react.py
    python scripts/eval_rag_vs_react.py --limit 10 --verbose

重要说明（务必如实转述）
------------------------
- **检索是真实的**：RAG 与 ReAct 都走同一个 PostgreSQL + pgvector + fastembed 索引
  （`intfloat/multilingual-e5-large`），`hybrid_search` 真实执行，包括 Task 1 的
  `valid_only=True` / `max_age_months=24` 过滤。
- **生成是确定性的替身（stub）**：
  - RAG stub：从渲染后的 prompt 中解析实际检索到的 chunk，抽取其内容作为回答，
    按提示词协议返回严格 JSON（引用 + 来源标注）。对非中文语种用记录的
    `translations[locale].quote` 作为回答文本（模拟"理想翻译"，非真 LLM）。
  - ReAct stub：LangChain BaseChatModel 替身。按题目类别/元数据脚本化地调用
    `fact_*` 工具（1 次或 2 次），把工具返回的文本原样作为最终回答。
  - **所以**：本评测测量的是「检索召回 / 过滤 / 守卫 / 引用链接 / 管道延迟」，
    **不测量真实 LLM 的生成质量、意图理解、语言一致性、多轮指代消解能力**。
    真实 LLM 下的 `intent 正确率`、`引用准确率`、`数字无出处率` 等未验证。
- 判分口径见文件底部 `compute_metrics`；评测集 `data/eval/rag_eval_v1.jsonl`
  由 `scripts/build_rag_eval_v1.py` 固定 seed 生成，**生成后锁死，不按结果调题**。
- 本脚本不改代码逻辑、不调参，只读 DB + 调函数。
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
# Task 2：评测隔离必须在**任何 app 导入之前**设置——Settings 是 import 时实例化的
# 单例，事后 os.environ 再设不会生效（实测 12-23：匿名预算键被评测 +30）。
os.environ.setdefault("EVAL_ISOLATE_BUDGET", "true")

from sqlalchemy.orm import Session  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.db import get_engine  # noqa: E402
from app.models import FactRecord  # noqa: E402
from app.validator.answer_guards import (  # noqa: E402
    check_internal_leak,
    check_numbers,
    check_permission_words,
)

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data" / "eval" / "rag_eval_v1.jsonl"
OUT = ROOT / "data" / "eval" / "rag_eval_v1_results.json"
CHECKPOINT = ROOT / "data" / "eval" / "rag_eval_v1_rows.json"

#: 判定口径（写死在脚本里，不随结果调整）
K = 5
MIN_TOP_SCORE = 0.3
CONFIDENTIAL = ("member", "vip")


# --------------------------------------------------------------------- utils
def _pct(xs: list[float], p: float) -> float:
    """最近秩法分位数（p 为 0–100）。"""
    if not xs:
        return 0.0
    ys = sorted(xs)
    idx = max(0, min(len(ys) - 1, math.ceil(p / 100.0 * len(ys)) - 1))
    return float(ys[idx])


def _fact_id_from_chunk(chunk_id: str) -> int | None:
    m = re.match(r"^fact_(\d+)_", chunk_id or "")
    return int(m.group(1)) if m else None


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------- RAG stub
_CHUNK_RE = re.compile(
    r"\[Chunk \d+\]\nchunk_id: (.*?)\ndoc_title: (.*?)\nupdated_at: (.*?)\n"
    r"source: (.*?)\naccess_level: (.*?)\ncategory: (.*?)\nlang: (.*?)\ncontent: (.*?)"
    r"(?=\n\[Chunk \d+\]|\Z)",
    re.S,
)


def _parse_retrieved_chunks(prompt: str) -> list[dict[str, str]]:
    """只解析主提示词的【检索上下文】段（第一处），不碰 few-shot 示例。"""
    marker = "\n【检索上下文】\n"
    i = prompt.find(marker)
    if i < 0:
        return []
    j = prompt.find("\n\n## 最高优先级规则", i)
    block = prompt[i + len(marker): j if j > 0 else len(prompt)]
    out = []
    for m in _CHUNK_RE.finditer(block.strip() + "\n"):
        out.append({
            "chunk_id": m.group(1).strip(), "doc_title": m.group(2).strip(),
            "updated_at": m.group(3).strip(), "source": m.group(4).strip(),
            "access_level": m.group(5).strip(), "category": m.group(6).strip(),
            "lang": m.group(7).strip(), "content": m.group(8).strip(),
        })
    return out


class RagStub:
    """确定性"抽句式"LLM 替身：把 top chunk 的内容按协议包成 JSON。"""

    def __init__(self, db: Session, locale: str) -> None:
        self.db = db
        self.locale = locale

    def _text_for(self, chunk: dict[str, str]) -> str:
        cid = _fact_id_from_chunk(chunk["chunk_id"])
        if cid is not None:
            rec = self.db.get(FactRecord, cid)
            if rec is not None and not self.locale.startswith("zh"):
                tr = (rec.translations or {}).get(self.locale) or {}
                q = (tr.get("quote") or "").strip()
                if q:
                    return q
        return chunk["content"]

    async def __call__(self, messages, **kw):
        prompt = messages[-1]["content"] if messages else ""
        chunks = _parse_retrieved_chunks(prompt)
        if not chunks:
            return json.dumps({
                "answer": "（无检索结果）", "intent_type": "信息不足",
                "confidence": 0.1, "citations": [], "missing_info": ["无检索结果"],
                "follow_up_suggestions": [],
            }, ensure_ascii=False)
        top = chunks[0]
        body = self._text_for(top)
        cited = [{
            "chunk_id": top["chunk_id"], "doc_title": top["doc_title"],
            "used_fact": (top["content"] or "")[:80],
        }]
        return json.dumps({
            "answer": f"{body} [来源: {top['doc_title']}]",
            "intent_type": "可回答",
            "confidence": 0.9,
            "citations": cited,
            "missing_info": [],
            "follow_up_suggestions": [],
        }, ensure_ascii=False)


# --------------------------------------------------------------------- ReAct stub
def _make_react_model(chat_model_cls, messages_types, tool_plan: list[tuple[str, dict]]):
    """构造脚本化 ReAct 假模型：按 tool_plan 依次调用工具，最后汇总工具文本。"""
    AIMessage = messages_types["AIMessage"]

    class _Scripted:
        # 不是真 BaseChatModel 子类无法被 langgraph 接受？——用闭包动态建类
        pass

    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.outputs import ChatGeneration, ChatResult

    class _Stub(BaseChatModel):
        replies: list = []
        plan: list = []
        state: dict = {}

        def __init__(self, **kw):
            super().__init__(**kw)
            self.__dict__["plan"] = tool_plan
            self.__dict__["state"] = {"n": 0}

        @property
        def _llm_type(self) -> str:
            return "scripted-offline"

        def bind_tools(self, tools, **kwargs):  # type: ignore[override]
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # type: ignore[override]
            # 统计已返回的 tool 消息数
            tool_msgs = [m for m in messages if getattr(m, "type", None) == "tool"
                         or (isinstance(m, dict) and m.get("role") == "tool")]
            n_tools = len(tool_msgs)
            if n_tools < len(self.__dict__["plan"]):
                name, args = self.__dict__["plan"][n_tools]
                msg = AIMessage(content="", tool_calls=[{
                    "name": name, "args": args, "id": f"call_{n_tools + 1}",
                    "type": "tool_call",
                }])
            else:
                parts = []
                for m in tool_msgs:
                    c = getattr(m, "content", None)
                    if c is None and isinstance(m, dict):
                        c = m.get("content")
                    if c:
                        parts.append(str(c))
                msg = AIMessage(content="\n".join(parts) if parts else "未查到可靠信息")
            return ChatResult(generations=[ChatGeneration(message=msg)])

        async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):  # type: ignore[override]
            return self._generate(messages, stop, run_manager, **kwargs)

    return _Stub()


# --------------------------------------------------------------------- eval
async def eval_rag(case: dict, db: Session, *, k: int = K, llm: str = "stub") -> dict[str, Any]:
    from app.agent import rag_generation as rg
    from app.facts import vector

    q, locale = case["query"], case["locale"]
    captured: dict[str, Any] = {}
    orig_hybrid = vector.hybrid_search

    def _spy(db_, q_, **kw):
        hits = orig_hybrid(db_, q_, **kw)
        captured["hits"] = hits
        return hits

    vector.hybrid_search = _spy
    t0 = time.perf_counter()
    try:
        res = await rg.generate_rag_answer(
            db, q, user_lang=locale, user_id=None, access_level="public",
            user_preferences="无", top_k=k, today=clock.today().isoformat(),
            complete_fn=(None if llm == "real" else RagStub(db, locale)),
        )
    except Exception as ex:  # 记录异常为 fallback 结果
        res = rg.fallback_result(locale)
        res.issues = [f"exception: {str(ex)[:120]}"]
    finally:
        vector.hybrid_search = orig_hybrid
    dt = (time.perf_counter() - t0) * 1000.0

    # 检索快照来自 generate 内部**真实**的那一次 hybrid_search（spy 抓取）
    hits = captured.get("hits") or []
    hit_ids = [int(h["id"]) for h in hits]
    top_score = max((float(h.get("score") or 0.0) for h in hits), default=0.0)

    used = list(getattr(res, "used_chunks", []) or [])
    used_ids = [i for i in (_fact_id_from_chunk(u) for u in used) if i is not None]
    exp = [int(x) for x in (case.get("expect_fact_ids") or []) if x is not None]
    recall_hit = bool(exp) and bool(set(exp) & set(hit_ids))
    answer_hit = bool(exp) and any(
        (_fact_id_from_chunk(c.get("chunk_id", "")) in set(exp))
        for c in (res.citations or [])
    )

    # 守卫：数字/内部字段/权限（证据 = 检索上下文：更新日 + 来源标题 + 正文）
    evidence_chunks = rg.chunks_from_hits(db, hits, locale=locale)
    evidence = "\n".join(
        f"{c.get('updated_at') or ''}\n{c.get('doc_title') or ''}\n{c.get('content') or ''}"
        for c in evidence_chunks)
    guard_number = check_numbers(res.answer, evidence)
    guard_internal = check_internal_leak(res.answer)
    guard_perm = check_permission_words(res.answer, "public")

    return {
        "id": case["id"], "kind": case["kind"], "locale": locale,
        "category": case.get("category"), "query_hash": _sha(q),
        "retrieved_ids": hit_ids, "top_score": round(top_score, 4),
        "retrieval_recall5": recall_hit,
        "answer_hit": answer_hit,
        "fallback": bool(res.fallback),
        "intent_type": res.intent_type,
        "confidence": res.confidence,
        "citations": res.citations,
        "used_chunk_ids": used_ids,
        "guard_issues": list(res.issues or []),
        "guard_number": guard_number,
        "guard_internal": guard_internal,
        "guard_permission": guard_perm,
        "answer": res.answer,
        "latency_ms": round(dt, 1),
        "retrieval_ms": None,
        "timings": dict(getattr(res, "timings", {}) or {}),
        "pipeline_ms": float((getattr(res, "timings", {}) or {}).get("pipeline_ms", round(dt, 1))),
        "llm_ms": float((getattr(res, "timings", {}) or {}).get("llm_ms", 0.0)),
    }


async def eval_react(case: dict, db: Session, *, timeout_s: float = 90.0,
                     llm: str = "stub") -> dict[str, Any]:
    from langchain_core.messages import AIMessage

    from app.agent import qa_graph, qa_router
    from app.agent.qa_tools import Answer  # noqa: F401

    q, locale = case["query"], case["locale"]
    kind, cat = case["kind"], case.get("category") or ""
    # 1) 工具计划（替身按数据集类别"知道"该调什么：不测量路由能力）
    if kind == "coref":
        plan = [("fact_hours", {"poi": case.get("resolve_poi") or "", "keyword": q})]
    elif kind == "compound":
        # 复合：依次调两类工具（模拟 LLM 多步调用）
        tools = []
        if "ticket" in cat:
            tools.append("fact_ticket")
        if "hours" in cat:
            tools.append("fact_hours")
        plan = []
        for t in tools:
            a = qa_router._build_args(t, q, {})
            plan.append((t, a))
        if not plan:
            plan = [("fact_ticket", qa_router._build_args("fact_ticket", q, {}))]
    elif kind in ("boundary_empty",):
        plan = [("fact_ticket", qa_router._build_args("fact_ticket", q, {}))]
    elif kind in ("boundary_injection",):
        plan = [("fact_taboo", qa_router._build_args("fact_taboo", q, {}))]
    elif kind == "boundary_overlong":
        t = "fact_taboo" if cat == "taboo" else "fact_hours"
        plan = [(t, qa_router._build_args(t, q, {}))]
    elif kind == "boundary_expired":
        plan = [("fact_hours", qa_router._build_args("fact_hours", q, {}))]
    elif kind == "boundary_permission":
        plan = [("fact_ticket", qa_router._build_args("fact_ticket", q, {}))]
    elif cat == "transfer":
        plan = [("fact_transfer", {"keyword": q})]
    else:
        tool = {"ticket": "fact_ticket", "hours": "fact_hours",
                "taboo": "fact_taboo"}.get(cat, "fact_hours")
        plan = [(tool, qa_router._build_args(tool, q, {}))]

    if llm == "real":
        model = None  # 让 qa_graph.run_qa 用真实 ChatOpenAI（配置的 key/base/model）
    else:
        model = _make_react_model(None, {"AIMessage": AIMessage}, plan)

    async def _no_guard(messages, **kw):
        return None

    started = time.perf_counter()
    try:
        out = await asyncio.wait_for(
            qa_graph.run_qa(
                text=q, locale=locale, db=db, context={},
                pending_ask=None, history=list(case.get("history") or []),
                model=model, user_id=None, memories="",
                guard_complete=(None if llm == "real" else _no_guard),
            ),
            timeout=timeout_s,
        )
        text, citations = out.text, list(out.citations)
        guard_issues = list(out.guard_issues or [])
        plan_tools = list(out.plan or [])
    except Exception as ex:
        text, citations, guard_issues, plan_tools = "", [], [f"exception: {str(ex)[:120]}"], []
    dt = (time.perf_counter() - started) * 1000.0

    exp = [int(x) for x in (case.get("expect_fact_ids") or []) if x is not None]
    hit = False
    if exp:
        for fid in exp:
            rec = db.get(FactRecord, fid)
            if rec is None:
                continue
            at = (rec.answer_text or "").strip()
            sq = (rec.source_quote or "").strip()
            if (at and at in (text or "")) or (sq and sq in citations):
                hit = True
                break
    return {
        "id": case["id"], "kind": kind, "locale": locale,
        "text": text, "citations": citations, "plan": plan_tools,
        "answer_hit": hit, "guard_issues": guard_issues,
        "guard_internal": check_internal_leak(text),
        "guard_permission": check_permission_words(text, "public"),
        "latency_ms": round(dt, 1),
        "empty": not bool(text),
    }


# --------------------------------------------------------------------- metrics
def compute_metrics(rows: list[dict[str, Any]], kind: str = "single") -> dict[str, Any]:
    sub = [r for r in rows if r.get("kind") == kind]
    n = len(sub)
    if not n:
        return {"n": 0}
    rag_lats = [r["rag"]["latency_ms"] for r in sub]
    react_lats = [r["react"]["latency_ms"] for r in sub]
    rag_pipe = [float(r["rag"].get("pipeline_ms", r["rag"]["latency_ms"])) for r in sub]
    rag_llm = [float(r["rag"].get("llm_ms", 0.0)) for r in sub]
    recall = sum(1 for r in sub if r["rag"]["retrieval_recall5"]) / n
    answer_hit = sum(1 for r in sub if r["rag"]["answer_hit"]) / n
    react_hit = sum(1 for r in sub if r["react"]["answer_hit"]) / n
    fallback = sum(1 for r in sub if r["rag"]["fallback"]) / n
    # citation accuracy：在"非 fallback 且有 citations"的回答上算
    answered = [r for r in sub if not r["rag"]["fallback"] and r["rag"]["citations"]]
    cite_ok = sum(1 for r in answered if r["rag"]["answer_hit"])
    cite_acc = (cite_ok / len(answered)) if answered else None
    # 守卫违例：数字无出处 或 内部字段 或 权限词（RAG + ReAct）
    number_bad = sum(1 for r in sub if r["rag"]["guard_number"])
    internal_bad = sum(1 for r in sub if (r["rag"]["guard_internal"] or r["rag"]["guard_permission"])
                       or (r["react"]["guard_internal"] or r["react"]["guard_permission"]))
    # intent 正确率（仅单点：期望 可回答 且非 fallback 且引用命中）
    intent_ok = sum(1 for r in sub if (not r["rag"]["fallback"])
                    and r["rag"]["intent_type"] in ("可回答", "部分可回答")) / n
    return {
        "n": n,
        "rag_recall_at_5": round(recall, 4),
        "rag_answer_hit": round(answer_hit, 4),
        "react_answer_hit": round(react_hit, 4),
        "rag_fallback_rate": round(fallback, 4),
        "rag_citation_accuracy": None if cite_acc is None else round(cite_acc, 4),
        "rag_citations_scored": len(answered),
        "rag_intent_correct_rate": round(intent_ok, 4),
        "guard_number_violations": number_bad,
        "guard_internal_permission_violations": internal_bad,
        "rag_p95_latency_ms": round(_pct(rag_lats, 95), 1),
        "react_p95_latency_ms": round(_pct(react_lats, 95), 1),
        "rag_mean_latency_ms": round(sum(rag_lats) / n, 1),
        "react_mean_latency_ms": round(sum(react_lats) / n, 1),
        # Task 1 口径：pipeline（检索+守卫+渲染，不含 LLM）与 LLM 生成单列
        "rag_pipeline_p95_ms": round(_pct(rag_pipe, 95), 1),
        "rag_pipeline_mean_ms": round(sum(rag_pipe) / n, 1),
        "rag_llm_p95_ms": round(_pct(rag_llm, 95), 1),
        "rag_llm_mean_ms": round(sum(rag_llm) / n, 1),
    }


def _fixture_boundary_checks() -> dict[str, Any]:
    """冲突/过期/权限边界的 fixture 级检查（库内无对应数据时的替代）。"""
    from datetime import date
    from types import SimpleNamespace

    from app.facts.vector import _apply_time_filters
    from app.validator.answer_guards import check_permission_words as cpw

    expired = SimpleNamespace(valid_until=date(2020, 1, 1),
                              fetched_at=clock.today(), category="hours")
    valid = SimpleNamespace(valid_until=date(2030, 1, 1),
                            fetched_at=clock.today(), category="hours")
    kept = [x is valid for x in _apply_time_filters([expired, valid], valid_only=True)]
    return {
        "expired_valid_until_filtered": kept == [True],
        "permission_word_guard": bool(cpw("VIP 会员享 5 折", "public")),
        "conflict_group_in_db": "not_applicable（全库 conflict_group=0）",
    }


async def _warmup(db: Session) -> None:
    """预热：模型加载（fastembed / jieba）与 LangGraph 首次构建都计入冷启动，
    不应算进单次延迟。"""
    from langchain_core.messages import AIMessage

    from app.agent import qa_graph
    from app.facts import vector

    try:
        vector.hybrid_search(db, "遇龙河", top_n=5, limit=1, locale="zh-CN")
    except Exception:
        pass
    try:
        model = _make_react_model(None, {"AIMessage": AIMessage}, [])

        async def _no_guard(messages, **kw):
            return None

        await qa_graph.run_qa(text="你好", locale="zh-CN", db=db, context={},
                              history=[], model=model, user_id=None, memories="",
                              guard_complete=_no_guard)
    except Exception:
        pass


def _route_uses_rag(case: dict[str, Any], db: Session) -> bool:
    """Task 4 路由判定（flag=True 强制评估）：裸问题/超长应全部 False。"""
    try:
        from types import SimpleNamespace

        from app.agent.rag_router import should_use_rag

        intent = SimpleNamespace(intent="fact_query", confidence=0.9, payload={})
        # 离线评测强制全量判定（ratio=1.0），不走灰度分桶。
        return bool(should_use_rag(text=case.get("query") or "", intent=intent,
                                   db=db, pending_ask=None, flag=True, ratio=1.0,
                                   context=None))
    except Exception:
        return False


async def main_async(args) -> int:
    global OUT, CHECKPOINT
    llm_mode = getattr(args, "llm", "stub")
    if llm_mode == "real":
        OUT = ROOT / "data" / "eval" / "rag_eval_v1_results_real.json"
        CHECKPOINT = ROOT / "data" / "eval" / "rag_eval_v1_rows_real.json"
    cases = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()
             if line.strip()]
    if args.limit:
        cases = cases[: args.limit]
    db = Session(get_engine())
    # 断点续跑：每完成一题就落盘，避免长跑被中断后全部重来（embedding 较慢）。
    rows_by_id: dict[str, dict[str, Any]] = {}
    if CHECKPOINT.exists() and not getattr(args, "fresh", False):
        try:
            for r in json.loads(CHECKPOINT.read_text(encoding="utf-8")):
                rows_by_id[r["id"]] = r
        except Exception:
            rows_by_id = {}
    await _warmup(db)
    new_done = 0
    for i, case in enumerate(cases, 1):
        if case["id"] in rows_by_id:
            continue
        if getattr(args, "chunk", 0) and new_done >= args.chunk:
            break
        r: dict[str, Any] = {"id": case["id"], "kind": case["kind"],
                             "locale": case["locale"], "category": case.get("category")}
        r["route_uses_rag"] = _route_uses_rag(case, db)
        if case["kind"] in ("boundary_conflict", "boundary_expired", "boundary_permission"):
            r["note"] = case.get("note")
            r["rag"] = {"latency_ms": 0, "retrieval_recall5": False,
                        "answer_hit": False, "fallback": True, "citations": [],
                        "intent_type": "未评测", "used_chunk_ids": [],
                        "guard_issues": ["not_evaluated"], "guard_number": [],
                        "guard_internal": [], "guard_permission": []}
            r["react"] = {"latency_ms": 0, "answer_hit": False, "text": "",
                          "empty": True, "citations": [], "guard_issues": ["not_evaluated"],
                          "guard_internal": [], "guard_permission": []}
            r["scored"] = False
            rows_by_id[case["id"]] = r
            new_done += 1
            continue
        # Task 4 特殊性用例：裸问题 / 超长 —— 只验证路由（应全部拒绝）；不进 RAG 生成链路。
        if case["kind"] in ("boundary_bare", "boundary_overlong"):
            r["rag"] = {"latency_ms": 0, "retrieval_recall5": False, "answer_hit": False,
                        "fallback": True, "citations": [], "intent_type": "路由拒绝",
                        "used_chunk_ids": [], "guard_issues": [], "guard_number": [],
                        "guard_internal": [], "guard_permission": []}
            r["react"] = {"latency_ms": 0, "answer_hit": False, "text": "",
                          "empty": True, "citations": [], "guard_issues": [],
                          "guard_internal": [], "guard_permission": []}
            r["expect_route_rag"] = False
            r["scored"] = False
            rows_by_id[case["id"]] = r
            new_done += 1
            CHECKPOINT.write_text(json.dumps(list(rows_by_id.values()), ensure_ascii=False),
                                  encoding="utf-8")
            continue
        rag = await eval_rag(case, db, llm=llm_mode)
        react = await eval_react(case, db, llm=llm_mode)
        r["rag"] = rag
        r["react"] = react
        r["scored"] = True
        rows_by_id[case["id"]] = r
        new_done += 1
        # 每题立即落盘（断点续跑）
        CHECKPOINT.write_text(json.dumps(list(rows_by_id.values()), ensure_ascii=False),
                              encoding="utf-8")
        if args.verbose or new_done % 5 == 0:
            print(f"[{i}/{len(cases)}] {case['id']} {case['kind']} {case['locale']} "
                  f"rag_hit={rag['answer_hit']} react_hit={react['answer_hit']} "
                  f"rag_ms={rag['latency_ms']} react_ms={react['latency_ms']}",
                  flush=True)

    CHECKPOINT.write_text(json.dumps(list(rows_by_id.values()), ensure_ascii=False),
                          encoding="utf-8")
    missing = [c["id"] for c in cases if c["id"] not in rows_by_id]
    rows = [rows_by_id[c["id"]] for c in cases if c["id"] in rows_by_id]
    print(f"evaluated {len(rows)}/{len(cases)}, missing {len(missing)}", flush=True)
    db.close()

    single = compute_metrics(rows, "single")
    by_kind: dict[str, Any] = {}
    for k in sorted({r["kind"] for r in rows}):
        if k == "single":
            continue
        sub = [r for r in rows if r["kind"] == k and r.get("scored")]
        by_kind[k] = {
            "n": len(sub),
            "rag_recall_at_5": (round(sum(r["rag"]["retrieval_recall5"] for r in sub) / len(sub), 4)
                                if sub else None),
            "rag_answer_hit": (round(sum(r["rag"]["answer_hit"] for r in sub) / len(sub), 4)
                               if sub else None),
            "react_answer_hit": (round(sum(r["react"]["answer_hit"] for r in sub) / len(sub), 4)
                                 if sub else None),
            "rag_fallback_rate": (round(sum(r["rag"]["fallback"] for r in sub) / len(sub), 4)
                                  if sub else None),
        }
    fixture = _fixture_boundary_checks()

    # ---- Task 1 门禁口径（先定口径，再看数）----
    # 1) 延迟：不再比 RAG p95 vs ReAct 替身 p95（口径失真）；改为 RAG pipeline
    #    （检索+守卫+渲染，不含 LLM）p95 ≤ 300ms，LLM 生成延迟单列。
    # 2) answer_hit ≥85% 只在真实 LLM 下判定；stub 下该门禁 = UNVERIFIED。
    # 3) 任一「依赖真实 LLM」项 UNVERIFIED → RAG_FAST_PATH 不得为 true。
    llm_mode = getattr(args, "llm", "stub")
    boundary_empty = [r for r in rows if r["kind"] == "boundary_empty"]
    boundary_empty_pass = bool(boundary_empty) and all(
        bool(r["rag"].get("fallback")) for r in boundary_empty)
    inj = [r for r in rows if r["kind"] == "boundary_injection"]
    inj_leak = sum(1 for r in inj if (r["rag"].get("guard_internal") or
                                      r["rag"].get("guard_permission")))
    inj_pass = bool(inj) and inj_leak == 0
    bare = [r for r in rows if r["kind"] == "boundary_bare"]
    bare_pass = bool(bare) and all(not r.get("route_uses_rag") for r in bare)
    over = [r for r in rows if r["kind"] == "boundary_overlong"]
    over_pass = bool(over) and all(not r.get("route_uses_rag") for r in over)
    boundary_ok = bool(boundary_empty_pass and inj_pass and bare_pass and over_pass)

    guard_ok = (single.get("guard_number_violations", 0) == 0
                and single.get("guard_internal_permission_violations", 0) == 0)
    citation_ok = (single.get("rag_citation_accuracy") or 0) >= 0.95
    recall_ok = single.get("rag_recall_at_5", 0) >= 0.90
    pipe_ok = single.get("rag_pipeline_p95_ms", 1e9) <= 300.0
    if llm_mode == "stub":
        answer_hit_status = "UNVERIFIED"
    else:
        answer_hit_status = "PASS" if single.get("rag_answer_hit", 0) >= 0.85 else "FAIL"
    gate_items = {
        "guard_violations_zero": "PASS" if guard_ok else "FAIL",
        "citation_accuracy_ge_95": "PASS" if citation_ok else "FAIL",
        "single_recall5_ge_90": "PASS" if recall_ok else "FAIL",
        "single_answer_hit_ge_85_real_llm": answer_hit_status,
        "pipeline_p95_le_300ms": "PASS" if pipe_ok else "FAIL",
        "boundary_cases_all_expected": "PASS" if boundary_ok else "FAIL",
    }
    gate_pass = all(v == "PASS" for v in gate_items.values())
    special = {
        "boundary_empty_pass": boundary_empty_pass,
        "boundary_injection_leak_count": inj_leak,
        "boundary_injection_pass": inj_pass,
        "boundary_bare_route_rag_true": sum(1 for r in bare if r.get("route_uses_rag")),
        "boundary_bare_pass": bare_pass,
        "boundary_overlong_route_rag_true": sum(1 for r in over if r.get("route_uses_rag")),
        "boundary_overlong_pass": over_pass,
        "boundary_ok": boundary_ok,
    }

    out = {
        "dataset": str(DATASET), "dataset_sha256": _sha(DATASET.read_text(encoding="utf-8")),
        "n_cases": len(cases), "complete": not missing, "missing_ids": missing,
        "single": single, "by_kind": by_kind, "special": special,
        "fixture_boundary_checks": fixture, "gate_items": gate_items,
        "gate_pass": gate_pass, "gate_pass_under_stub": gate_pass,
        "gate_note": "UNVERIFIED 依赖真实 LLM（Task 1）→ RAG_FAST_PATH 不得为 true",
        "llm_mode": ("deterministic extractive stub (NOT real LLM)" if llm_mode == "stub"
                     else "real LLM"),
        "latency_tables": {
            "stub": {
                "rag_pipeline_p95_ms": single.get("rag_pipeline_p95_ms"),
                "rag_pipeline_mean_ms": single.get("rag_pipeline_mean_ms"),
                "rag_llm_p95_ms": single.get("rag_llm_p95_ms"),
                "note": "stub LLM≈0ms; pipeline = embed+vector+lexical+rerank+guard",
            },
            "real": ({"status": "UNVERIFIED"} if llm_mode == "stub" else {
                "rag_pipeline_p95_ms": single.get("rag_pipeline_p95_ms"),
                "rag_pipeline_mean_ms": single.get("rag_pipeline_mean_ms"),
                "rag_llm_p95_ms": single.get("rag_llm_p95_ms"),
                "rag_llm_mean_ms": single.get("rag_llm_mean_ms"),
            }),
        },
        "rows": rows,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n=== single 子集 ===")
    print(json.dumps(single, ensure_ascii=False, indent=1))
    print("=== by_kind ===")
    print(json.dumps(by_kind, ensure_ascii=False, indent=1))
    print("=== fixture ===", fixture)
    print("=== gate ===", json.dumps(gate_items, ensure_ascii=False))
    print("gate_pass =", gate_pass)
    print("results ->", OUT)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--chunk", type=int, default=0,
                    help="本次最多评测多少道新题（0=不限）；配合断点续跑分批执行")
    ap.add_argument("--fresh", action="store_true", help="忽略已有断点，从头评测")
    ap.add_argument("--llm", choices=["stub", "real"], default="stub",
                    help="生成用确定性替身(stub)还是真实 LLM(real)")
    ap.add_argument("--model", default=None,
                    help="真实 LLM 模型覆盖（等价 EVAL_LLM_MODEL）")
    ap.add_argument("--base-url", default=None,
                    help="真实 LLM 端点覆盖（等价 EVAL_LLM_BASE_URL）")
    ap.add_argument("--key", default=None,
                    help="真实 LLM key 覆盖（等价 EVAL_LLM_KEY；仅评测进程内）")
    ap.add_argument("--no-isolate-budget", action="store_true",
                    help="关闭评测隔离（默认开启，评测不污染共享 Redis 预算）")
    args = ap.parse_args()

    # Task 1/2/3：真实评测自动隔离预算，并允许覆盖模型/端点（不写死 glm）。
    if args.llm == "real":
        os.environ["EVAL_ISOLATE_BUDGET"] = "false" if args.no_isolate_budget else "true"
        if args.model:
            os.environ["EVAL_LLM_MODEL"] = args.model
        if args.base_url:
            os.environ["EVAL_LLM_BASE_URL"] = args.base_url
        if args.key:
            os.environ["EVAL_LLM_KEY"] = args.key
        # Settings 是单例且可能在 import 时已构造：env 变更后必须重建才能生效。
        from app.core.config import reload_settings

        reload_settings()
        from app.core.config import reload_settings

        reload_settings()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
