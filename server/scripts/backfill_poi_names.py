"""把多语名回写 `pois.name_en` / `pois.name_vi`（此前只存在于导出层）。

问题
----
`export_rag_dataset.py` 导出时从 `scenic-i18n/names.json` 临时补 en/vi，
但**数据库里 `name_en` 只有 8 条、`name_vi` 全是空**。后果：

- 任何直接读库的路径（`rank_facts`、前端展示、`qa_tools`）都拿不到译名；
- 只有走导出脚本的 RAG 语料才有译名 → 两条链路数据不一致；
- 越南语检索失败的直接原因（索引里没有 `Phố Tây` 这类锚点）。

做法
----
复用 `poi_i18n_names.build_name_map()`（DB 官方名 > glossary 官方译名 > 机翻），
按 `name_zh` 精确匹配写回。**只填空值**，不覆盖已有官方译名。

写回时同时记录来源到 `pois.name_i18n_source`（新增列），便于后续区分
「官方译名」与「待校对机翻」——这对母语者校对工作很关键。

用法：
    python scripts/backfill_poi_names.py --dry-run
    python scripts/backfill_poi_names.py
"""
from __future__ import annotations

import argparse
import os

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sys as _sys
from pathlib import Path as _Path

from poi_i18n_names import build_name_map  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.db import get_engine  # noqa: E402
from app.models import Poi  # noqa: E402


def _ensure_column(conn) -> None:
    conn.execute(text(
        "ALTER TABLE pois ADD COLUMN IF NOT EXISTS name_i18n_source VARCHAR(24)"))
    conn.commit()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--overwrite", action="store_true",
                    help="覆盖已有值（默认只填空）")
    args = ap.parse_args()

    engine = get_engine()
    with engine.begin() as conn:
        _ensure_column(conn)

    name_map = build_name_map()
    print(f"译名表条目：{len(name_map)}")

    s = Session(engine)
    try:
        rows = s.query(Poi).filter(Poi.status == "active").all()
        filled_en = filled_vi = skipped = 0
        by_source: dict[str, int] = {}
        for p in rows:
            zh = (p.name_zh or "").strip()
            hit = name_map.get(zh)
            if not hit:
                skipped += 1
                continue
            src = hit.get("source") or "unknown"
            changed = False
            en = (hit.get("en") or "").strip()
            vi = (hit.get("vi") or "").strip()
            if en and (args.overwrite or not (p.name_en or "").strip()):
                if p.name_en != en:
                    p.name_en = en
                    filled_en += 1
                    changed = True
            if vi and (args.overwrite or not (p.name_vi or "").strip()):
                if p.name_vi != vi:
                    p.name_vi = vi
                    filled_vi += 1
                    changed = True
            if changed:
                p.name_i18n_source = src
                by_source[src] = by_source.get(src, 0) + 1

        if args.dry_run:
            s.rollback()
        else:
            s.commit()
        tag = "[dry-run] " if args.dry_run else ""
        print(f"{tag}写入 name_en {filled_en} 条，name_vi {filled_vi} 条")
        print(f"  未匹配译名 {skipped} 条（多为 food POI）")
        print(f"  来源分布：{by_source}")
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
