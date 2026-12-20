"""应用《POI 数据标注交付包 2026-12-18》到本地库（幂等，可重跑）。

依据：标注交付包 00_README + 02_规范与字典/POI数据规范_v1.md §10「与现有库表的映射」。

设计取舍（重要，勿随意改）
--------------------------
1. **`pois.category` 不动**：标注给出 13 类（museum/park/temple/...），但求解器与推荐
   链路（solver/model.py、services/recommend.py、facts/ledger.py）大量按
   `category == "food"` / `"scenic"` 分支。直接改枚举会让 92 个 park、38 个 museum
   掉出候选池或改变排程行为。标注类别存入新列 `category_annotated`，两套并存。
2. **拆分对象以 `status='review'` 落库**：18 个 `__sight` / `__lodge` 是新对象，
   直接 active 会被求解器当成普通景点排进行程（lodge 尤其错）。保留数据、不进候选池，
   等产品确认候选池口径后再转 active。
3. **坐标覆盖**：标注 CSV 的 lat/lng 已含 T1.5 人工复核修正（11 条 verified），
   直接覆盖台账原值，并写 `coord_source` / `locate_status` 留痕。
4. **open_windows 双写**：既有消费者（`ledger.window_from_poi`）只认
   `open_min/close_min/entry_cutoff_min`，标注给的是 `windows[]/close_next_day/note`。
   两者都写，避免破坏现有链路。`unknown` 不覆盖既有值。
5. **匹配方式**：`amap_id` 精确优先（8 条种子 B0* 直接命中），其余按 `name_zh` 精确匹配。
   匹配不到的不硬挂，计入报告。

用法：
    python scripts/apply_poi_annotation.py --dry-run
    python scripts/apply_poi_annotation.py
"""
from __future__ import annotations

import argparse
import csv
import json
import os
from datetime import date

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

PKG = os.path.join(
    r"C:\Users\Nanxi_New\Documents\deepseek-harness\default-workspace",
    "标注交付包_2026-12-18", "标注交付包",
)
MAIN_CSV = os.path.join(PKG, "01_主数据", "POI五字段标注_全量_v1.csv")

#: 已知交付包的「主数据 CSV 相对路径」。`--pkg` 按名字选，避免每次改常量。
KNOWN_PACKAGES = {
    "2026-12-18": ("标注交付包_2026-12-18/标注交付包",
                   "01_主数据/POI五字段标注_全量_v1.csv"),
    "2026-12-19-food": ("交付包_2026-12-19/Food",
                        "05_主数据快照_POI五字段标注_全量_v1.csv"),
}
WORKSPACE = r"C:\Users\Nanxi_New\Documents\deepseek-harness\default-workspace"
ALL_DAY = 1440

#: 标注包全量行（poi_id -> row），供 split_from 反查父对象用。main() 启动时填充。
_ANNOT_BY_ID: dict[str, dict] = {}

#: 新增列：(列名, 类型定义)
NEW_COLUMNS = [
    ("tags", "TEXT"),
    ("indoor", "VARCHAR(8) NOT NULL DEFAULT 'unknown'"),
    ("stay_min", "INTEGER"),
    ("stay_max", "INTEGER"),
    ("closed_days", "VARCHAR(24)"),
    ("closed_days_note", "TEXT"),
    ("category_annotated", "VARCHAR(16)"),
    ("coord_source", "VARCHAR(32)"),
    ("locate_status", "VARCHAR(16)"),
    ("locate_note", "TEXT"),
    ("split_from", "VARCHAR(64)"),
    ("split_from_ledger_id", "VARCHAR(64)"),
    ("split_role", "VARCHAR(8)"),
    ("split_note", "TEXT"),
    ("source_url", "TEXT"),
    ("source_type", "VARCHAR(16)"),
    ("confidence", "VARCHAR(8)"),
    ("annotator", "VARCHAR(32)"),
    ("annotated_at", "DATE"),
    ("qa_status", "VARCHAR(16)"),
    ("qa_note", "TEXT"),
]


def migrate(conn) -> None:
    for name, ddl in NEW_COLUMNS:
        conn.execute(text(f'ALTER TABLE pois ADD COLUMN IF NOT EXISTS "{name}" {ddl}'))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_poi_split_from ON pois (split_from) "
        "WHERE split_from IS NOT NULL"))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS ix_poi_locate_status ON pois (locate_status)"))
    conn.commit()


def _hm(s: str) -> int | None:
    try:
        h, m = s.split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def conv_open_windows(raw: str) -> dict | None:
    """标注 open_hours -> 兼容现有消费方的 open_windows。unknown 返回 None。"""
    raw = (raw or "").strip()
    if not raw or raw == "unknown":
        return None
    try:
        d = json.loads(raw)
    except json.JSONDecodeError:
        return None
    ws = d.get("windows") or []
    if not ws:
        return None
    first = ws[0] or {}
    o, c = _hm(first.get("open", "")), _hm(first.get("close", ""))
    if o is None or c is None:
        return None
    if c <= o:  # 跨夜 / 24:00 / 23:59 边界
        c = ALL_DAY
    out = dict(d)
    out.update({
        "open_min": o,
        "close_min": c,
        "entry_cutoff_min": c,
        "source": "annotation_v1",
    })
    return out


def _num(v: str) -> int | None:
    v = (v or "").strip()
    if not v or v.upper() == "NA":
        return None
    try:
        return int(float(v))
    except ValueError:
        return None


def _d(v: str) -> date | None:
    v = (v or "").strip()
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        return None


def _payload(r: dict) -> dict:
    """标注行 -> Poi 字段（不含 open_windows / lat / lng）。"""
    return {
        "tags": (r.get("tags") or "").strip() or None,
        "indoor": (r.get("indoor") or "unknown").strip() or "unknown",
        "stay_min": _num(r.get("stay_min")),
        "stay_max": _num(r.get("stay_max")),
        "closed_days": (r.get("closed_days") or "").strip() or None,
        "closed_days_note": (r.get("closed_days_note") or "").strip() or None,
        "category_annotated": (r.get("category") or "").strip() or None,
        "coord_source": (r.get("coord_source") or "").strip() or None,
        "locate_status": (r.get("locate_status") or "").strip() or None,
        "locate_note": (r.get("locate_note") or "").strip() or None,
        "split_from": (r.get("split_from") or "").strip() or None,
        "split_role": (r.get("split_role") or "").strip() or None,
        "split_note": (r.get("split_note") or "").strip() or None,
        "source_url": (r.get("source_url") or "").strip() or None,
        "source_type": (r.get("source_type") or "").strip() or None,
        "confidence": (r.get("confidence") or "").strip() or None,
        "annotator": (r.get("annotator") or "").strip() or None,
        "annotated_at": _d(r.get("annotated_at")),
        "qa_status": (r.get("qa_status") or "").strip() or None,
        "qa_note": (r.get("qa_note") or "").strip() or None,
    }


def _norm_name(name: str) -> str:
    """名称归一化：全角括号/破折号/空白差异不算不同对象。

    实测有 3 条只差全角括号（`南国乡村(广西南宁)` vs `南国乡村（广西南宁）`），
    直接精确匹配会漏掉；但归一化只做标点层面的替换，不做模糊/包含匹配，
    避免把不同对象挂错。
    """
    s = (name or "").strip()
    for a, b in (("(", "（"), (")", "）"), ("—", "—"), ("－", "-"), (" ", ""),
                 ("　", ""), ("·", "·")):
        s = s.replace(a, b)
    return s


def _resolve_ledger_id(s: Session, ledger_id: str) -> int | None:
    """把标注包的 `gxled_*` 台账 id 解析成库内 pois.id。

    为什么需要：标注包用 `gxled_xxxx` 作对象标识，但库里原对象的 `amap_id`
    是 `B0FFG...`（高德 id），两者不同源。若把 `split_from` 直接存成 `gxled_*`，
    拆分对象就指不回父对象（实测 36 条全部断链）。这里按「标注 CSV 的 name_zh
    → 库内 name_zh」反查真实主键，解析不到返回 None（不猜）。
    """
    row = _ANNOT_BY_ID.get(ledger_id)
    if row is None:
        return None
    name = (row.get("name_zh") or "").strip()
    if not name:
        return None
    hit = s.query(Poi).filter(Poi.name_zh == name).first()
    if hit is None:
        hit = s.query(Poi).filter(Poi.name_zh == _norm_name(name)).first()
    return hit.id if hit is not None else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--pkg", default="2026-12-18",
                    help="交付包标识：" + " / ".join(KNOWN_PACKAGES))
    args = ap.parse_args()

    if args.pkg not in KNOWN_PACKAGES:
        print(f"[错误] 未知包 {args.pkg}，可选：{list(KNOWN_PACKAGES)}")
        return 1
    sub, csv_rel = KNOWN_PACKAGES[args.pkg]
    main_csv = os.path.join(WORKSPACE, sub.replace("/", os.sep),
                            csv_rel.replace("/", os.sep))
    if not os.path.exists(main_csv):
        print(f"[错误] 找不到 {main_csv}")
        return 1
    print(f"数据源：{main_csv}")

    with open(main_csv, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    _ANNOT_BY_ID.update({(r.get("poi_id") or "").strip(): r for r in rows})

    base = [r for r in rows if not (r["poi_id"] or "").endswith(("__sight", "__lodge"))]
    splits = [r for r in rows if (r["poi_id"] or "").endswith(("__sight", "__lodge"))]

    engine = get_engine()
    with engine.begin() as conn:
        migrate(conn)

    s = Session(engine)
    updated = created = repointed = 0
    matched_by_amap = matched_by_name = matched_by_norm = 0
    unmatched: list[str] = []
    try:
        by_amap = {p.amap_id: p for p in s.query(Poi).all() if p.amap_id}
        by_name = {p.name_zh: p for p in s.query(Poi).all()}
        by_norm = {_norm_name(p.name_zh): p for p in s.query(Poi).all()}

        for r in base:
            poi = by_amap.get((r["poi_id"] or "").strip())
            if poi is not None:
                matched_by_amap += 1
            else:
                poi = by_name.get((r["name_zh"] or "").strip())
                if poi is not None:
                    matched_by_name += 1
                else:
                    poi = by_norm.get(_norm_name(r["name_zh"]))
                    if poi is not None:
                        matched_by_norm += 1
            if poi is None:
                unmatched.append(r["name_zh"])
                continue

            for k, v in _payload(r).items():
                setattr(poi, k, v)

            # 坐标：标注 CSV 已含人工复核修正值
            lat, lng = (r.get("lat") or "").strip(), (r.get("lng") or "").strip()
            if lat and lng:
                try:
                    poi.lat, poi.lng = float(lat), float(lng)
                except ValueError:
                    pass

            # 开放时间：unknown 不覆盖已有值
            ow = conv_open_windows(r.get("open_hours"))
            if ow is not None:
                poi.open_windows = ow

            # 停留区间中值回写 stay_minutes，兼容旧调用
            smin, smax = _num(r.get("stay_min")), _num(r.get("stay_max"))
            if smin is not None and smax is not None:
                poi.stay_minutes = max(15, min(360, (smin + smax) // 2))

            updated += 1

        # 拆分对象：status=review，不进候选池
        existing_amap = {p.amap_id for p in s.query(Poi).all() if p.amap_id}
        for r in splits:
            sid = (r["poi_id"] or "").strip()
            payload = _payload(r)
            # split_from 必须指向库内真实主键，否则前端/校验按 id 查父对象会断链。
            # 台账原值另存 split_from_ledger_id 供溯源。
            ledger_id = (r.get("split_from") or "").strip()
            payload["split_from_ledger_id"] = ledger_id or None
            parent_pk = _resolve_ledger_id(s, ledger_id) if ledger_id else None
            payload["split_from"] = str(parent_pk) if parent_pk is not None else None

            if sid in existing_amap:
                # 已存在则补齐指针（幂等修复历史断链）
                old = s.query(Poi).filter(Poi.amap_id == sid).first()
                if old is not None and payload["split_from"]:
                    old.split_from = payload["split_from"]
                    old.split_from_ledger_id = payload["split_from_ledger_id"]
                    repointed += 1
                continue
            ow = conv_open_windows(r.get("open_hours"))
            smin, smax = _num(r.get("stay_min")), _num(r.get("stay_max"))
            s.add(Poi(
                amap_id=sid,
                name_zh=(r.get("name_zh") or "").strip(),
                category="lodge" if (r.get("split_role") == "lodge") else "scenic",
                lat=float((r.get("lat") or "0").strip() or 0),
                lng=float((r.get("lng") or "0").strip() or 0),
                city=(r.get("city") or "").strip() or None,
                status="review",
                open_windows=ow,
                stay_minutes=(max(15, min(360, (smin + smax) // 2))
                              if smin is not None and smax is not None else 60),
                **payload,
            ))
            created += 1

        if args.dry_run:
            s.rollback()
        else:
            s.commit()

        print(f"{'[dry-run] ' if args.dry_run else ''}基础对象更新 : {updated}")
        print(f"  其中 amap_id 命中 : {matched_by_amap}，name_zh 命中 : {matched_by_name}，"
              f"归一化命中 : {matched_by_norm}")
        print(f"  拆分对象新建     : {created}（status=review，不进候选池）")
        print(f"  拆分指针修复     : {repointed}")
        if unmatched:
            print(f"  未匹配 {len(unmatched)} 条：{unmatched}")
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
