"""影子（shadow）离线汇总脚本（Task 5）。

用途
----
在不进入线上链路的前提下，复用评测题集（`data/eval/rag_eval_v1.jsonl`）强制
`RAG_SHADOW_RATIO=1.0` 跑一遍 `rag_shadow_diff`，并汇总输出：

- route 分布（本脚本固定 shadow）；
- guard_issues 分布（rag_generation 的 issues）；
- fallback 率、answer_source 分布；
- 引用命中（与 eval_rag_vs_react 同口径：citations 命中 expect_fact_ids）；
- pipeline_ms / llm_ms 分位数；
- intent_type / confidence 分布。

非生产开启方式（runbook）
--------------------------
    # 线上影子（默认 0 = 关闭；仅允许非生产环境临时开启）
    RAG_SHADOW_RATIO=0.1   # 抽 10% 流量，只落 rag_shadow_diff 日志，不改变返回
    RAG_SHADOW_RATIO=0     # 用完即关

    # 本地离线汇总（不依赖流量）
    & .venv\\Scripts\\python.exe scripts/eval_rag_shadow_summary.py --limit 30

线上影子样本：当前 `RAG_SHADOW_RATIO=0`，无线上 `rag_shadow_diff` 样本（如实说明，
本脚本用评测题集离线补位）。
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
# 强制影子比例：本脚本内再以 ratio=1.0 直传 shadow_compare，双保险
os.environ.setdefault("RAG_SHADOW_RATIO", "1.0")

from sqlalchemy.orm import Session  # noqa: E402

from app.core.db import get_engine  # noqa: E402
from app.validator.answer_guards import (  # noqa: E402
    check_internal_leak,
    check_numbers,
    check_permission_words,
)

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data" / "eval" / "rag_eval_v1.jsonl"
OUT = ROOT / "data" / "eval" / "rag_shadow_summary.json"


def _pct(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    idx = min(len(s) - 1, max(0, int(math.ceil(p / 100.0 * len(s))) - 1))
    return round(s[idx], 1)


def _fact_id_from_chunk(chunk_id: str) -> int | None:
    # 与 eval_rag_vs_react.py 同口径：chunk_id 形如 fact_<fact_id>_<...>
    m = re.match(r"^fact_(\d+)_", str(chunk_id or ""))
    return int(m.group(1)) if m else None


async def run_one(case: dict, db: Session, *, llm: str = "stub") -> dict[str, Any] | None:
    from app.agent.rag_generation import generate_rag_answer
    from app.agent.rag_shadow import shadow_compare
    from app.core import clock

    captured: dict[str, Any] = {}

    async def rag_fn(db_, q_, **kw):
        from scripts.eval_rag_vs_react import RagStub

        stub = RagStub(db_, kw.get("user_lang", case["locale"])) if llm == "stub" else None
        res = await generate_rag_answer(
            db_, q_, user_lang=kw.get("user_lang", case["locale"]), user_id=None,
            access_level=kw.get("access_level", "public"), user_preferences="无",
            today=clock.today().isoformat(),
            complete_fn=stub,
        )
        captured["res"] = res
        return res

    t0 = time.perf_counter()
    diff = await shadow_compare(
        db, case["query"], case["locale"], react_answer="",
        access_level="public", ratio=1.0, rag_fn=rag_fn,
    )
    dt = (time.perf_counter() - t0) * 1000.0
    res = captured.get("res")
    if res is None:
        return None

    exp = [int(x) for x in (case.get("expect_fact_ids") or []) if x is not None]
    cite_hit = bool(exp) and any(
        _fact_id_from_chunk(c.get("chunk_id", "")) in set(exp)
        for c in (res.citations or [])
    )
    return {
        "id": case["id"], "kind": case["kind"], "locale": case["locale"],
        "route": "shadow",
        "fallback": bool(res.fallback),
        "answer_source": res.answer_source,
        "intent_type": res.intent_type,
        "confidence": res.confidence,
        "citation_hit": cite_hit,
        "guard_issues": list(res.issues or []),
        "guard_number": check_numbers(res.answer, res.answer),
        "guard_internal": check_internal_leak(res.answer),
        "guard_permission": check_permission_words(res.answer, "public"),
        "pipeline_ms": float((res.timings or {}).get("pipeline_ms", 0.0)),
        "llm_ms": float((res.timings or {}).get("llm_ms", 0.0)),
        "total_ms": round(dt, 1),
        "diff_citation_hit": bool(diff.get("citation_hit")) if diff else None,
        "diff_conclusion_match": diff.get("conclusion_match") if diff else None,
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    fallbacks = sum(1 for r in rows if r["fallback"])
    cite_hits = [r for r in rows if r["citation_hit"]]
    cite_total = [r for r in rows if not r["fallback"]]
    guard_counter: Counter = Counter()
    for r in rows:
        for g in r["guard_issues"]:
            guard_counter[g.split(":")[0]] += 1
    return {
        "n": n,
        "route_dist": dict(Counter(r["route"] for r in rows)),
        "fallback_rate": round(fallbacks / n, 4) if n else 0.0,
        "answer_source_dist": dict(Counter(r["answer_source"] for r in rows)),
        "citation_accuracy": (round(len(cite_hits) / len(cite_total), 4)
                              if cite_total else None),
        "intent_dist": dict(Counter(r["intent_type"] for r in rows)),
        "confidence_mean": round(sum(r["confidence"] for r in rows) / n, 3) if n else 0.0,
        "guard_issues_dist": dict(guard_counter),
        "guard_violations": sum(
            1 for r in rows if r["guard_number"] or r["guard_internal"] or r["guard_permission"]),
        "pipeline_ms_p50": _pct([r["pipeline_ms"] for r in rows], 50),
        "pipeline_ms_p95": _pct([r["pipeline_ms"] for r in rows], 95),
        "llm_ms_p50": _pct([r["llm_ms"] for r in rows], 50),
        "llm_ms_p95": _pct([r["llm_ms"] for r in rows], 95),
    }


async def main_async(limit: int, kind: str | None, llm: str) -> int:
    cases = [json.loads(line) for line in
             DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    if kind:
        cases = [c for c in cases if c["kind"] == kind]
    if limit:
        cases = cases[:limit]
    db = Session(get_engine())
    rows: list[dict[str, Any]] = []
    for i, c in enumerate(cases, 1):
        try:
            row = await run_one(c, db, llm=llm)
        except Exception as ex:
            row = None
            print(f"[{i}/{len(cases)}] {c['id']} ERROR {str(ex)[:120]}")
        if row:
            rows.append(row)
            if i % 10 == 0 or i == len(cases):
                print(f"[{i}/{len(cases)}] done fallback={row['fallback']} "
                      f"src={row['answer_source']}")
    summary = summarize(rows)
    OUT.write_text(json.dumps({"summary": summary, "rows": rows},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n=== 影子汇总 ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\n明细: {OUT}")
    return 0


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 题（0=全部）")
    ap.add_argument("--kind", default=None, help="只跑指定 kind（如 single）")
    ap.add_argument("--llm", default="stub", choices=["stub", "real"],
                    help="stub=确定性替身（默认，离线零成本）；real=真实 LLM")
    args = ap.parse_args()
    return asyncio.run(main_async(args.limit, args.kind, args.llm))


if __name__ == "__main__":
    raise SystemExit(main())
