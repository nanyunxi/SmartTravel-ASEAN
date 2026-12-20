"""用真实事实为 eval_cases 建评测集种子（幂等，标注需人工复核）。

对应提示词 §4 P2：30–50 条、四语、含跨语言与口语改写、反例优先。
诚实边界：
- 每条查询都来自已在库 fact_records 的真实 question/quote，不编造事实；
- 四语 query 取自项目已有 .i18n-work/out 的真实机翻（数字守卫通过），非我自创译文；
- `notes` 标 `machine_seed need_review`——这是种子，不是人工标注终稿，上线前需人工判定。
- 只写 eval_cases 表（数据），不改业务逻辑。
"""
from __future__ import annotations

import json
import os
import re

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sys as _sys
from pathlib import Path as _Path

from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.db import get_engine  # noqa: E402
from app.models import EvalCase, FactRecord  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
I18N_FACTS = os.path.join(ROOT, "web", ".i18n-work", "out", "facts.json")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*(?::\d{1,2})?")
LOCALES = [("zh-CN", None), ("en", "en"), ("vi-VN", "vi"), ("th-TH", "th")]


def _numbers(text: str) -> list[str]:
    out = []
    for raw in _NUMBER_RE.findall(text or ""):
        c = raw.replace(",", "")
        try:
            v = float(c)
            out.append(str(int(v)) if v.is_integer() else c)
        except ValueError:
            out.append(c)
    return sorted(out)


def _load_tr() -> dict[str, dict]:
    with open(I18N_FACTS, "r", encoding="utf-8") as f:
        data = json.load(f)
    out = {}
    for group in data.values():
        if isinstance(group, dict):
            out.update(group)
    return out


def main() -> None:
    tr = _load_tr()
    s = Session(get_engine())
    try:
        existing = {c.case_no for c in s.query(EvalCase).all()}
        facts = (s.query(FactRecord)
                 .filter(FactRecord.status == "active",
                         FactRecord.source_quote.isnot(None))
                 .order_by(FactRecord.id).all())

        # 反例优先：先 taboo（原检索不到的），再 transfer，最后 ticket/hours
        priority = {"taboo": 0, "transfer": 1, "ticket": 2, "hours": 3}
        facts.sort(key=lambda r: (priority.get(r.category, 9), r.id))

        picked: list[tuple[FactRecord, str, str | None, str, str]] = []
        # 每语 10 条：中文用 question，外四语用真实译文 quote 作为查询
        for locale, key in LOCALES:
            n = 0
            for r in facts:
                if n >= 10:
                    break
                if locale == "zh-CN":
                    query = (r.question or "").strip()
                    kind = "colloquial" if r.category in ("taboo", "transfer") else " paraphrase".strip()
                else:
                    t = tr.get((r.source_quote or "").strip(), {})
                    query = (t.get(key) or "").strip()
                    if not query:
                        continue
                    if _numbers(query) != _numbers(r.source_quote):
                        continue
                    kind = "cross_lingual"
                if not query:
                    continue
                picked.append((r, locale, query, kind, "machine_seed need_review"))
                n += 1

        created = 0
        for case_no, (r, locale, query, kind, note) in enumerate(picked, start=1):
            if case_no in existing:
                continue
            numbers = _numbers(r.answer_text or r.source_quote or "")
            notes = json.dumps({
                "locale": locale,
                "query": query,
                "expected_answer_numbers": numbers,
                "difficulty": kind,
                "seed": note,
                "source_fact_key": r.fact_key,
            }, ensure_ascii=False)
            s.add(EvalCase(
                case_no=case_no,
                category=r.category,
                kind=kind,
                prompt_zh=(r.question or "")[:2000],
                required_fact_ids=[r.id],
                notes=notes[:2000],
                dataset_version="v1-seed",
            ))
            created += 1
        if created:
            s.commit()
        print(f"eval_cases 种子写入 {created} 条；总目标 {len(picked)}；现有 {len(existing)}")
        from collections import Counter
        print("语种分布:", dict(Counter(p[1] for p in picked)))
        print("类别分布:", dict(Counter(p[0].category for p in picked)))
    finally:
        s.close()


if __name__ == "__main__":
    main()
