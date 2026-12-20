"""补 `pois.name_th`（泰语名）并去掉代码里的硬编码空串。

问题（交付包发现 #7）
--------------------
`pois` 表**根本没有 `name_th` 列**，但四处代码写死空串：

- `solver/model.py:28` 数据类默认 `name_th: str = ""`
- `solver/model.py:385` 直接写 `"name_th": ""`
- `solver/model.py:891` 读 `p.name_th`（走这条分支会 AttributeError）
- `services/itinerary.py:154` 输出 `"name_th": ""`

后果：泰语用户拿到的站点名永远是空，只能回退到中文/英文。

数据来源
--------
`web/src/data/scenic-i18n/names.json` 的 `items[*].th`（688 条机翻，标
`machineTranslated: true`）。与 en/vi 同源、同质量等级——**需母语者校对**。

用法：
    python scripts/backfill_name_th.py --dry-run
    python scripts/backfill_name_th.py
"""
from __future__ import annotations

import argparse
import glob
import json
import os

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sys as _sys
from pathlib import Path as _Path

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.db import get_engine  # noqa: E402
from app.models import Poi  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCENIC_I18N = os.path.join(ROOT, "web", "src", "data", "scenic-i18n")


def _load(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_th_map() -> dict[str, str]:
    """中文名 -> 泰语名。id→中文名 映射来自 names-input-*.json。"""
    zh_by_id: dict[str, str] = {}
    for path in glob.glob(os.path.join(ROOT, "web", ".i18n-work", "names-input-*.json")):
        for row in _load(path):
            if row.get("id") and row.get("name"):
                zh_by_id[row["id"]] = row["name"].strip()

    out: dict[str, str] = {}
    names_path = os.path.join(SCENIC_I18N, "names.json")
    if not os.path.exists(names_path):
        return out
    for sid, tr in (_load(names_path).get("items") or {}).items():
        zh = zh_by_id.get(sid)
        if not zh or not isinstance(tr, dict):
            continue
        th = (tr.get("th") or "").strip()
        if th:
            out[zh] = th
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE pois ADD COLUMN IF NOT EXISTS name_th TEXT"))
        conn.execute(text(
            "ALTER TABLE pois ADD COLUMN IF NOT EXISTS name_th_source VARCHAR(24)"))
    print("列 name_th / name_th_source 就绪")

    th_map = build_th_map()
    print(f"泰语名表：{len(th_map)} 条")

    s = Session(engine)
    try:
        rows = s.query(Poi).filter(Poi.status == "active").all()
        filled = 0
        for p in rows:
            th = th_map.get((p.name_zh or "").strip())
            if not th:
                continue
            if getattr(p, "name_th", None):
                continue
            p.name_th = th
            p.name_th_source = "machine_i18n"
            filled += 1
        if args.dry_run:
            s.rollback()
        else:
            s.commit()
        print(f"{'[dry-run] ' if args.dry_run else ''}写入 name_th {filled} 条")
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
