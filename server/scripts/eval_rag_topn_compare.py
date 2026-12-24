"""Task 2：top_n 50 vs 30 vs 20 的 recall@5 与延迟对照（52 单点题）。

使用真实 PG + fastembed；为避免缓存影响对照，脚本内临时关闭 embedding/result 缓存，
跑完恢复。结果写入 `server/data/eval/rag_topn_compare.json`。

用法：
    python scripts/eval_rag_topn_compare.py
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import get_engine  # noqa: E402
from app.facts import vector  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data" / "eval" / "rag_eval_v1.jsonl"
OUT = ROOT / "data" / "eval" / "rag_topn_compare.json"


def _pct(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    ys = sorted(xs)
    k = max(0, min(len(ys) - 1, int(round((p / 100.0) * (len(ys) - 1)))))
    return ys[k]


def main() -> int:
    cases = [json.loads(x) for x in DATASET.read_text(encoding="utf-8").splitlines() if x.strip()]
    single = [c for c in cases if c["kind"] == "single"]
    s = get_settings()
    old_embed, old_result = s.rag_embed_cache_enabled, s.rag_result_cache_enabled
    s.rag_embed_cache_enabled = False
    s.rag_result_cache_enabled = False
    db = Session(get_engine())
    # warm up model
    vector.hybrid_search(db, "遇龙河", top_n=5, limit=1, locale="zh-CN")
    out = {}
    try:
        for top_n in (50, 30, 20):
            hits_n = 0
            lats = []
            for c in single:
                t0 = time.perf_counter()
                hits = vector.hybrid_search(db, c["query"], top_n=top_n, limit=5,
                                            locale=c["locale"], valid_only=True,
                                            max_age_months=s.rag_max_age_months)
                lats.append((time.perf_counter() - t0) * 1000.0)
                ids = {int(h["id"]) for h in hits}
                if ids & set(c.get("expect_fact_ids") or []):
                    hits_n += 1
            out[str(top_n)] = {
                "n": len(single), "recall_at_5": round(hits_n / len(single), 4),
                "hits": hits_n,
                "mean_ms": round(statistics.mean(lats), 2),
                "p50_ms": round(statistics.median(lats), 2),
                "p95_ms": round(_pct(lats, 95), 2),
            }
            print(top_n, out[str(top_n)], flush=True)
    finally:
        s.rag_embed_cache_enabled, s.rag_result_cache_enabled = old_embed, old_result
        db.close()
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("written", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
