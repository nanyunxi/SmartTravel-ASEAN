"""按分层策略回填多语名：**景点名用官方口径，其余用机翻**。

分层依据（用户 2026-12-19 确认的策略）
-------------------------------------
| 数据 | 方案 | 理由 |
|---|---|---|
| 景点名（`name_vi` / `name_th`） | **官方/惯用译名** | 用户靠名字认路、搜索、问路，必须与当地人说法一致 |
| 景点描述、事实文本 | 机翻 | 读得懂即可，已由 `translate_fact` 覆盖 |
| 智能体回复正文 | 机翻（模板 + 事实译文） | 见 `app/agent/tools/__init__.py:167`，回复按 `name_vi → name_en → name_zh` 回退 |

为什么景点名必须官方
--------------------
越南语对中国地名用**汉越音**（âm Hán Việt），是固定对应，不是自由翻译。
机翻三种错法实测都有：
- 用拼音：遇龙河 → `Sông Yulong`（真实是 `Sông Ngọc Long`）
- 用错读音：遇龙河 → `Sông Ngộ Long`
- 意译：象山 → `Núi Voi`（这是"象山"意译，但官方景点名是 `Núi Vòi Voi`）

优先级（高 → 低）
-----------------
1. `official_names.OFFICIAL_NAMES`（本表，有据可查）
2. DB 已有值（`official_db` / `official_glossary` 来源）
3. 机翻产出（`scenic-i18n/names.json`）——**仅当官方表没有该景点时**

写入时更新 `name_i18n_source` / `name_th_source`，让下游能区分官方与机翻。

用法：
    python scripts/backfill_official_names.py --dry-run
    python scripts/backfill_official_names.py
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

from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.db import get_engine  # noqa: E402
from app.facts.official_names import OFFICIAL_NAMES, lookup  # noqa: E402
from app.models import Poi  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCENIC_I18N = os.path.join(ROOT, "web", "src", "data", "scenic-i18n")


def _load(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _machine_map() -> dict[str, dict]:
    """中文名 -> {vi, th}（机翻兜底，仅用于官方表未收录的景点）。"""
    zh_by_id: dict[str, str] = {}
    for path in glob.glob(os.path.join(ROOT, "web", ".i18n-work", "names-input-*.json")):
        for row in _load(path):
            if row.get("id") and row.get("name"):
                zh_by_id[row["id"]] = row["name"].strip()
    out: dict[str, dict] = {}
    names_path = os.path.join(SCENIC_I18N, "names.json")
    if os.path.exists(names_path):
        for sid, tr in (_load(names_path).get("items") or {}).items():
            zh = zh_by_id.get(sid)
            if zh and isinstance(tr, dict):
                out[zh] = {"vi": (tr.get("vi") or "").strip(),
                           "th": (tr.get("th") or "").strip()}
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--official-only", action="store_true",
                    help="只写官方表，不用机翻兜底")
    args = ap.parse_args()

    machine = {} if args.official_only else _machine_map()
    s = Session(get_engine())
    try:
        rows = s.query(Poi).filter(Poi.status == "active").all()
        off_hit = mach_hit = 0
        details: list[str] = []
        for p in rows:
            zh = (p.name_zh or "").strip()
            off = lookup(zh)
            if off:
                changed = False
                if off.get("vi") and p.name_vi != off["vi"]:
                    p.name_vi = off["vi"]
                    p.name_i18n_source = "official_reference"
                    changed = True
                if off.get("th") and getattr(p, "name_th", None) != off["th"]:
                    p.name_th = off["th"]
                    p.name_th_source = "official_reference"
                    changed = True
                if changed:
                    off_hit += 1
                    details.append(f"  [官方] {zh} -> vi={off.get('vi')} th={off.get('th')}")
                continue
            # 官方表未收录：用机翻兜底（只填空白，不覆盖官方值）
            if args.official_only:
                continue
            m = machine.get(zh)
            if not m:
                continue
            changed = False
            if m.get("vi") and not (p.name_vi or "").strip():
                p.name_vi = m["vi"]
                p.name_i18n_source = "machine_i18n"
                changed = True
            if m.get("th") and not (getattr(p, "name_th", None) or "").strip():
                p.name_th = m["th"]
                p.name_th_source = "machine_i18n"
                changed = True
            if changed:
                mach_hit += 1

        if args.dry_run:
            s.rollback()
        else:
            s.commit()
        tag = "[dry-run] " if args.dry_run else ""
        print(f"{tag}官方译名写入 {off_hit} 条，机翻兜底 {mach_hit} 条")
        print(f"官方表覆盖：{len(OFFICIAL_NAMES)} 个景点")
        for d in details[:12]:
            print(d)
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
