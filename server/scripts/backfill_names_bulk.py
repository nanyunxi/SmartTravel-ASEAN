"""补齐剩余 205 条 POI 的多语名（官方表 → 音译 → 跳过）。

优先级（严格，宁缺毋滥）
------------------------
1. **官方译名表**（`official_names.py`）——有据可查的惯用说法，最高优先；
2. **音译规则**（`name_translit.py`）——专名拼音 + 类型词翻译，
   适用于官方表未收录的景区/餐厅；
3. **不猜**——两条都不适用时保持空值，绝不编造。

为什么音译可接受
----------------
之前实测机翻景点名会错（`遇龙河` → `Sông Yulong`，真实是 `Sông Ngọc Long`），
但那是**语义翻译**的问题。音译不同：专名走拼音（`Yulong`），类型词走词典
（`River`），这是 GB/T 30240 的标准做法，跨语种一致且可逆。

标记
----
- `name_i18n_source='official_reference'`：官方表
- `name_i18n_source='transliterated'`：音译规则
- 两者都不命中：保持 NULL，下游按 `name_zh` 回退

用法：
    python scripts/backfill_names_bulk.py --dry-run
    python scripts/backfill_names_bulk.py
"""
from __future__ import annotations

import argparse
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
from app.facts.name_translit import translate_food, translate_scenic  # noqa: E402
from app.facts.official_names import lookup  # noqa: E402
from app.models import Poi  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--show", type=int, default=10, help="打印前 N 条样例")
    args = ap.parse_args()

    s = Session(get_engine())
    try:
        rows = [p for p in s.query(Poi).filter(Poi.status == "active").all()
                if not (p.name_en or "").strip()]
        print(f"待补译名：{len(rows)} 条")

        stat = {"official": 0, "translit": 0, "skip": 0}
        samples: list[str] = []
        for p in rows:
            zh = (p.name_zh or "").strip()
            got: dict[str, str] | None = None
            src = ""

            off = lookup(zh)
            if off:
                got = {"en": off.get("en", ""), "vi": off.get("vi", ""),
                       "th": off.get("th", "")}
                src = "official_reference"
                stat["official"] += 1
            else:
                fn = translate_food if p.category == "food" else translate_scenic
                got = fn(zh)
                if got:
                    src = "transliterated"
                    stat["translit"] += 1
                else:
                    stat["skip"] += 1
                    continue

            if got.get("en") and not (p.name_en or "").strip():
                p.name_en = got["en"]
            if got.get("vi") and not (p.name_vi or "").strip():
                p.name_vi = got["vi"]
            if got.get("th") and not (getattr(p, "name_th", None) or "").strip():
                p.name_th = got["th"]
                p.name_th_source = src
            p.name_i18n_source = src

            if len(samples) < args.show:
                samples.append(f"  [{src:19}] {zh[:24]:26} -> {got.get('en')}")

        if args.dry_run:
            s.rollback()
        else:
            s.commit()
        tag = "[dry-run] " if args.dry_run else ""
        print(f"{tag}官方表 {stat['official']}，音译 {stat['translit']}，跳过 {stat['skip']}")
        for x in samples:
            print(x)
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
