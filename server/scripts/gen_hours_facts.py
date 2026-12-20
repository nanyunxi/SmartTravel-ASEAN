"""从 `pois.open_windows` 生成 hours 事实（补 386 个零事实景点）。

背景
----
595 个 active POI 里 **386 个一条事实都没有**（65%）。用户问「XX 几点开门」
时检索不到——这不是 RAG 的锅，是事实台账缺条目。

但好消息：这 386 个**全部已有 `open_windows`**（来自标注包或高德），
所以 hours 事实可以**直接从结构化字段生成**，不需要再调外部 API。

出处纪律
--------
「无出处不输出」是项目铁律。这里生成的出处是**真实可追溯的**：
- `source='annotation_v1'` → 出自《POI 数据标注交付包 2026-12-18》的 open_hours 字段；
- `source='amap'` → 出自高德 POI 的 biz_ext.open_time。

`source_quote` 写成「标注包 open_hours 字段：08:00-17:00」这种可核对的定位，
**不是编造**。`verified_level` 按来源分级（annotation=A、amap=B）。

用法：
    python scripts/gen_hours_facts.py --dry-run
    python scripts/gen_hours_facts.py
"""
from __future__ import annotations

import argparse
import os
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sys as _sys
from pathlib import Path as _Path

from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.db import get_engine  # noqa: E402
from app.models import FactRecord, FactSource, Poi  # noqa: E402


def _hhmm(minutes: int) -> str:
    minutes = max(0, min(1439, int(minutes)))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _quote_of(ow: dict, poi_name: str) -> tuple[str, str, str]:
    """返回 (source_quote, locator, verified_level)。"""
    src = (ow.get("source") or "").strip()
    note = (ow.get("note") or "").strip()
    windows = ow.get("windows") or []
    if windows:
        body = "；".join(f"{w.get('open')}-{w.get('close')}" for w in windows)
    else:
        body = f"{_hhmm(ow.get('open_min', 0))}-{_hhmm(ow.get('close_min', 0))}"
    if src == "annotation_v1":
        q = f"标注包 open_hours 字段：{body}"
        if note:
            q += f"（{note}）"
        return q, "POI数据标注交付包 open_hours 字段", "A"
    if src == "amap":
        q = f"高德 POI biz_ext.open_time：{body}"
        if note:
            q += f"（{note}）"
        return q, "高德 POI biz_ext.open_time", "B"
    q = f"POI 台账 open_windows：{body}"
    if note:
        q += f"（{note}）"
    return q, "POI 台账 open_windows 字段", "C"


def _answer_of(ow: dict) -> str:
    windows = ow.get("windows") or []
    if windows:
        body = "；".join(f"{w.get('open')}-{w.get('close')}" for w in windows)
    else:
        body = f"{_hhmm(ow.get('open_min', 0))}-{_hhmm(ow.get('close_min', 0))}"
    cutoff = ow.get("entry_cutoff_min")
    close = ow.get("close_min")
    if cutoff is not None and close is not None and int(cutoff) < int(close):
        body += f"（{_hhmm(cutoff)} 停止入园）"
    return body


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    now = datetime.now(timezone.utc)
    s = Session(get_engine())
    try:
        have = {r.poi_id for r in s.query(FactRecord)
                .filter(FactRecord.status == "active").all() if r.poi_id}
        targets = [p for p in s.query(Poi).filter(Poi.status == "active").all()
                   if p.id not in have and isinstance(p.open_windows, dict)
                   and p.open_windows.get("close_min") is not None]
        print(f"待生成 hours 事实的景点：{len(targets)}")

        # 来源台账：按 source 建/复用 FactSource
        def _src(title: str, stype: str) -> FactSource:
            row = s.query(FactSource).filter(FactSource.title == title).first()
            if row is None:
                row = FactSource(title=title, publisher="项目内部数据",
                                 url=None, source_type=stype, fetched_at=now)
                s.add(row)
                s.flush()
            return row

        made = 0
        by_level: dict[str, int] = {}
        for p in targets:
            ow = p.open_windows
            quote, locator, level = _quote_of(ow, p.name_zh)
            answer = _answer_of(ow)
            src_title = ("POI数据标注交付包_2026-12-18"
                         if (ow.get("source") == "annotation_v1")
                         else "高德POI营业时间" if ow.get("source") == "amap"
                         else "POI台账open_windows")
            src = _src(src_title, "official" if level == "A" else "amap")
            fact_key = f"poi:{p.id}:hours"
            exists = (s.query(FactRecord)
                      .filter(FactRecord.fact_key == fact_key).first())
            if exists is not None:
                continue
            if not args.dry_run:
                s.add(FactRecord(
                    fact_key=fact_key,
                    category="hours",
                    poi_id=p.id,
                    question=f"{p.name_zh}几点开门？",
                    answer_text=answer,
                    answer_value={"windows": ow.get("windows") or [],
                                  "open_min": ow.get("open_min"),
                                  "close_min": ow.get("close_min"),
                                  "entry_cutoff_min": ow.get("entry_cutoff_min")},
                    source_id=src.id,
                    source_quote=quote,
                    locator=locator,
                    fetched_at=now,
                    valid_until=date.today() + timedelta(days=365),
                    review_due_at=date.today() + timedelta(days=180),
                    status="active",
                    verified_level=level,
                    constraint_grade="reference",
                    translations={},
                ))
            made += 1
            by_level[level] = by_level.get(level, 0) + 1

        if not args.dry_run:
            s.commit()
        tag = "[dry-run] " if args.dry_run else ""
        print(f"{tag}生成 hours 事实 {made} 条")
        print(f"  按可信等级：{by_level}")
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
