"""RAG 检索评测：用 eval_cases 度量词法 vs 向量的命中率。

对照口径（与提示词 §7 一致）：
- **词法**：现有 `app.facts.search.search_facts`（jieba 分词 + 子串）；
- **向量**：`rag_embeddings` 的 cosine 近邻。

判定：Top-K 结果里是否包含 `required_fact_ids` 中任一 id。
分语种统计——这正是提示词 §7 说「越南语假阳性、泰语 0 分」的地方，
用数据确认修复效果，而不是凭感觉说「好了」。

用法：
    python scripts/eval_rag_retrieval.py --topk 5
"""
from __future__ import annotations

import argparse
import json
import os

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sys as _sys
from pathlib import Path as _Path

from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.db import get_engine  # noqa: E402
from app.facts.search import search_facts  # noqa: E402
from app.models import EvalCase  # noqa: E402

DEFAULT_MODEL = "intfloat/multilingual-e5-large"


def _as_query(model_name: str, text: str, locale: str | None = None) -> str:
    """e5 前缀策略：中文不加（同语种原生对齐更好），非中文加 `query: `。

    实测依据：中文查询不加前缀 cosine 0.938 命中期望事实；加 `query: ` 掉到
    0.865 且命中错误条目。而越南语/泰语必须加，否则返回无关景区。
    """
    if "e5" not in (model_name or "").lower():
        return text
    is_zh = (locale or "").startswith("zh")
    if locale is None:
        is_zh = any("\u4e00" <= ch <= "\u9fff" for ch in text)
    return text if is_zh else f"query: {text}"


def _embedder(model: str):
    from fastembed import TextEmbedding
    return TextEmbedding(model_name=model)


def _vec_lit(v) -> str:
    return "[" + ",".join(f"{float(x):.7f}" for x in v) + "]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--topk", type=int, default=5)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--version", default="v2",
                    help="只跑指定 dataset_version（默认 v2 模板集；"
                         "真实口语集用 eval_realistic.py）")
    args = ap.parse_args()

    s = Session(get_engine())
    # 必须按 dataset_version 过滤：库里同时有 v2（模板集）、v3-real（真实口语）、
    # v1-itin / v1-golden（行程标注）。混在一起跑会得到无意义的混合口径
    # ——实测曾把 39 条模板集的 100% 稀释成 85 条混合的 78%。
    cases = (s.query(EvalCase)
             .filter(EvalCase.dataset_version == args.version)
             .order_by(EvalCase.case_no).all())
    if not cases:
        print("eval_cases 为空，先跑 seed_rag_eval_cases.py")
        return 1


    stats: dict[str, dict[str, int]] = {}
    misses: list[tuple[str, str, str]] = []

    for c in cases:
        meta = json.loads(c.notes or "{}")
        locale = meta.get("locale") or "zh-CN"
        query = meta.get("query") or c.prompt_zh
        want = set(c.required_fact_ids or [])
        if not want or not query:
            continue

        st = stats.setdefault(locale, {"total": 0, "lex": 0, "vec": 0})
        st["total"] += 1

        # 词法
        try:
            lex_rows = search_facts(s, keyword=query, limit=args.topk)
            lex_ids = {r.get("id") if isinstance(r, dict) else getattr(r, "id", None) for r in lex_rows}
        except Exception:
            lex_ids = set()
        if want & lex_ids:
            st["lex"] += 1

        # 向量（走真实链路 hybrid_search：召回 → 硬过滤 → rank_facts 精排）
        try:
            from app.facts import vector as _vec
            hits = _vec.hybrid_search(s, query, top_n=200, limit=args.topk, locale=locale)
            vec_ids = {h["id"] for h in hits}
        except Exception as ex:
            print(f"  [warn] hybrid_search 失败：{str(ex)[:80]}")
            vec_ids = set()
        if want & vec_ids:
            st["vec"] += 1
        else:
            misses.append((locale, query[:40], str(sorted(want))))

    print(f"\n=== RAG 检索评测（Top-{args.topk}，{sum(v['total'] for v in stats.values())} 条）===")
    print(f"{'语种':<10} {'条数':>5} {'词法命中':>10} {'向量命中':>10} {'提升':>8}")
    tot = {"total": 0, "lex": 0, "vec": 0}
    for loc in ("zh-CN", "en", "vi-VN", "th-TH"):
        if loc not in stats:
            continue
        d = stats[loc]
        for k in tot:
            tot[k] += d[k]
        lp = d["lex"] / d["total"] * 100
        vp = d["vec"] / d["total"] * 100
        print(f"{loc:<10} {d['total']:>5} {lp:>9.0f}% {vp:>9.0f}% {vp-lp:>+7.0f}pp")
    if tot["total"]:
        lp = tot["lex"] / tot["total"] * 100
        vp = tot["vec"] / tot["total"] * 100
        print(f"{'合计':<10} {tot['total']:>5} {lp:>9.0f}% {vp:>9.0f}% {vp-lp:>+7.0f}pp")

    if misses:
        print(f"\n向量仍未命中 {len(misses)} 条（样例前 5）：")
        for m in misses[:5]:
            print(f"  [{m[0]}] {m[1]} … 期望 {m[2]}")
    s.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
