"""导出确定性拼装（deterministic_rag）样本与人工评分表（12-24 Task 3）。

对评测集 single 题（四语 × ticket/hours/taboo/transfer）强制走「LLM 超时」路径，
让 `generate_rag_answer` 产出 `answer_source=deterministic_rag` 的答案，导出：

- data/eval/deterministic_samples.csv：题号/问题/语言/类别/POI/answer/citations/
  answer_source/触发原因/自动检查；
- data/eval/deterministic_scoring_sheet.csv：含人工评分空白列（1–5），供盲评打分。

不调用真实 LLM、不改评测集；仅本地离线跑检索+拼装。
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:59486/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

DATASET = ROOT / "data" / "eval" / "rag_eval_v1.jsonl"
OUT_SAMPLES = ROOT / "data" / "eval" / "deterministic_samples.csv"
OUT_SHEET = ROOT / "data" / "eval" / "deterministic_scoring_sheet.csv"

COLUMNS = [
    "id", "question", "language", "category", "poi", "answer", "citations",
    "answer_source", "trigger", "auto_number_guard_ok", "auto_citation_ok",
    "auto_has_source_tag", "auto_has_updated", "answer_len",
]
SHEET_EXTRA = [
    "score_fact_completeness_1_5", "score_no_fabrication_1_5",
    "score_naturalness_1_5", "score_citation_clarity_1_5",
    "score_structure_clarity_1_5", "reviewer", "notes",
]


async def _collect(limit: int) -> list[dict]:
    from sqlalchemy.orm import Session

    from app.agent.rag_generation import generate_rag_answer
    from app.core.db import get_engine
    from app.validator.answer_guards import check_numbers

    cases = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines()
             if line.strip()]
    singles = [c for c in cases if c.get("kind") == "single"]
    if limit > 0:
        singles = singles[:limit]
    db = Session(get_engine())

    async def _timeout(*_a, **_k):
        raise RuntimeError("SIMULATED_TIMEOUT (deterministic sample collection)")

    rows: list[dict] = []
    for idx, c in enumerate(singles, 1):
        try:
            res = await generate_rag_answer(
                db, c["query"], user_lang=c.get("locale") or "zh-CN",
                user_id=None, access_level="public", user_preferences="无",
                complete_fn=_timeout)
        except Exception as ex:  # 记录失败不中断
            print(f"[skip] {c['id']} err={str(ex)[:80]}", file=sys.stderr)
            continue
        if res.answer_source != "deterministic_rag":
            print(f"[skip] {c['id']} source={res.answer_source} intent={res.intent_type}",
                  file=sys.stderr)
            continue
        cmap = {}
        try:
            from app.facts import vector
            hits = vector.hybrid_search(db, c["query"], top_n=20, limit=5,
                                        locale=c.get("locale") or "zh-CN", valid_only=True)
            from app.agent.rag_generation import chunks_from_hits
            cmap = {ch["chunk_id"]: ch for ch in chunks_from_hits(
                db, hits, locale=c.get("locale") or "zh-CN")}
        except Exception:
            cmap = {}
        cited = [x.get("chunk_id") for x in res.citations]
        ctx = "\n".join(
            str((cmap.get(cid) or {}).get("updated_at") or "") + " "
            + str((cmap.get(cid) or {}).get("doc_title") or "") + " "
            + str((cmap.get(cid) or {}).get("content") or "") for cid in cited)
        nums_ok = True
        try:
            nums_ok = (check_numbers(res.answer, ctx) == []) if ctx else False
        except Exception:
            nums_ok = False
        cite_ok = bool(res.citations) and all(
            (cid in cmap) for cid in cited)
        rows.append({
            "id": c["id"], "question": c["query"],
            "language": c.get("locale") or "zh-CN",
            "category": c.get("category") or "",
            "poi": c.get("poi_name_zh") or "",
            "answer": res.answer,
            "citations": json.dumps(res.citations, ensure_ascii=False),
            "answer_source": res.answer_source,
            "trigger": "llm_timeout_simulated",
            "auto_number_guard_ok": str(nums_ok).lower(),
            "auto_citation_ok": str(cite_ok).lower(),
            "auto_has_source_tag": str("[来源:" in res.answer).lower(),
            "auto_has_updated": str(any(k in res.answer for k in (
                "信息更新于", "Information updated", "Thông tin cập nhật", "ข้อมูลอัปเดต"))).lower(),
            "answer_len": len(res.answer or ""),
        })
        if idx % 10 == 0:
            print(f"collected {idx}/{len(singles)}", file=sys.stderr)
    db.close()
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只取前 N 条 single 题")
    args = ap.parse_args()
    rows = asyncio.run(_collect(args.limit))
    if not rows:
        print("no deterministic samples collected", file=sys.stderr)
        return 1
    with OUT_SAMPLES.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    with OUT_SHEET.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS + SHEET_EXTRA)
        w.writeheader()
        for r in rows:
            base = dict(r)
            for k in SHEET_EXTRA:
                base[k] = ""
            w.writerow(base)
    ok = sum(1 for r in rows if r["auto_number_guard_ok"] == "true")
    cite = sum(1 for r in rows if r["auto_citation_ok"] == "true")
    print(f"samples={len(rows)} -> {OUT_SAMPLES.name}; sheet -> {OUT_SHEET.name}; "
          f"auto_number_guard_ok={ok}/{len(rows)}; auto_citation_ok={cite}/{len(rows)}")
    from collections import Counter

    print("by_locale:", dict(Counter(r["language"] for r in rows)))
    print("by_category:", dict(Counter(r["category"] for r in rows)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
