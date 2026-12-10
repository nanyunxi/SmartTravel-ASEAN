"""导入广西 14 城 A 级景区（web/src/data/scenic/*.json → pois 表）。

数据来源
--------
`web/src/data/scenic/*.json`：广西文旅厅「旅游景点景区查询」A 级景区库，
688 条，全部带 `source_url` 与 `confidence=A`。**不编造任何字段**：
JSON 里没有的（经纬度/营业时间/票价）留空，由 `geocode_pois.py` 用高德补。

两阶段导入（用户确认的口径：全导入但分状态）
--------------------------------------------
- 第一阶段（本脚本）：全部写入，`status='review'`，**不进候选池**。
  这样半成品数据不会污染排程（`load_candidates` 只取 active）。
- 第二阶段（`geocode_pois.py`）：补到坐标+营业时间后转 `status='active'`。

幂等：按 `(name_zh, city)` 去重，重复执行只更新不新增。

用法
----
    python scripts/import_scenic_cities.py --dry-run
    python scripts/import_scenic_cities.py
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: 文件名 → 中文城市名（与 Poi.city 存储口径一致）
CITY_FILES: dict[str, str] = {
    "guilin": "桂林市", "nanning": "南宁市", "liuzhou": "柳州市", "beihai": "北海市",
    "hechi": "河池市", "baise": "百色市", "guigang": "贵港市", "chongzuo": "崇左市",
    "wuzhou": "梧州市", "yulin": "玉林市", "qinzhou": "钦州市", "hezhou": "贺州市",
    "laibin": "来宾市", "fangchenggang": "防城港市",
}

#: 景区类别映射：JSON 的中文类别 → Poi.category（只允许 scenic/market/food 进候选池）
CATEGORY_MAP = {
    "自然山水": "scenic", "历史人文": "scenic", "乡村": "scenic",
    "红色": "scenic", "主题乐园": "scenic", "工业": "scenic", "其他": "scenic",
}

DEFAULT_SCENIC_DIR = (
    Path(__file__).resolve().parents[2] / "web" / "src" / "data" / "scenic"
)


def load_all(scenic_dir: Path) -> list[dict]:
    rows: list[dict] = []
    for fname, city in CITY_FILES.items():
        path = scenic_dir / f"{fname}.json"
        if not path.is_file():
            print(f"[warn] 缺少 {path.name}，跳过 {city}", file=sys.stderr)
            continue
        arr = json.loads(path.read_text(encoding="utf-8"))
        for it in arr:
            name = (it.get("name") or "").strip()
            if not name:
                continue
            rows.append({
                "name_zh": name,
                "city": city,
                "district": (it.get("district") or "").strip() or None,
                "address_zh": (it.get("address") or "").strip() or None,
                "category": CATEGORY_MAP.get((it.get("category") or "").strip(), "scenic"),
                "level": (it.get("level") or "").strip(),
                "source_url": (it.get("source_url") or "").strip(),
                "confidence": (it.get("confidence") or "").strip(),
            })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="导入广西 14 城 A 级景区")
    parser.add_argument("--scenic-dir", default=str(DEFAULT_SCENIC_DIR))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    scenic_dir = Path(args.scenic_dir)
    if not scenic_dir.is_dir():
        raise SystemExit(f"景区数据目录不存在: {scenic_dir}")

    rows = load_all(scenic_dir)
    print(f"[import_scenic] 读到 {len(rows)} 条景区")

    # 纯数据校验（dry-run 也能发现问题）
    errors: list[str] = []
    seen: set[tuple[str, str]] = set()
    dup = 0
    for i, r in enumerate(rows, start=1):
        if not r["source_url"]:
            errors.append(f"第 {i} 条缺 source_url: {r['name_zh']}")
        if r["confidence"] != "A":
            errors.append(f"第 {i} 条 confidence 不是 A: {r['name_zh']} ({r['confidence']})")
        key = (r["name_zh"], r["city"])
        if key in seen:
            dup += 1
        seen.add(key)
    if errors:
        print(f"[import_scenic] 校验失败 {len(errors)} 条：", file=sys.stderr)
        for e in errors[:10]:
            print("  -", e, file=sys.stderr)
        return 1

    by_city: dict[str, int] = {}
    for r in rows:
        by_city[r["city"]] = by_city.get(r["city"], 0) + 1
    print("[import_scenic] 按城市:", dict(sorted(by_city.items(), key=lambda kv: -kv[1])))
    if dup:
        print(f"[import_scenic] 同城同名重复 {dup} 条（按名去重后只保留一条）")

    if args.dry_run:
        print("[import_scenic] dry-run 结束，未写库")
        return 0

    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.models import Poi

    engine = get_engine()
    created = updated = 0
    with Session(engine) as db:
        for r in rows:
            poi = db.query(Poi).filter(
                Poi.name_zh == r["name_zh"], Poi.city == r["city"]
            ).first()
            # 两阶段导入：先 review，geocode 补全后转 active
            payload = {
                "district": r["district"],
                "address_zh": r["address_zh"],
                "category": r["category"],
                "status": "review",
            }
            if poi is None:
                # lat/lng 是 NOT NULL：先用城市中心占位（0,0 会被地理校验拒绝），
                # geocode 成功后覆盖为真实坐标。占位值取广西几何中心，明确非真实点位。
                db.add(Poi(
                    name_zh=r["name_zh"], city=r["city"], lat=23.8, lng=108.3,
                    stay_minutes=60, walk_intensity=2, lang_service=False,
                    **payload,
                ))
                created += 1
            else:
                # 已有记录：只更新来源类字段，不覆盖已 geocode 的坐标与状态
                for k, v in payload.items():
                    if k == "status" and poi.status == "active":
                        continue
                    setattr(poi, k, v)
                updated += 1
        db.commit()

        total = db.query(Poi).count()
        review = db.query(Poi).filter(Poi.status == "review").count()
        active = db.query(Poi).filter(Poi.status == "active").count()

    print(f"[import_scenic] 新增 {created}，更新 {updated}")
    print(f"[import_scenic] pois 总计 {total}（active={active}，review={review}）")
    print("[import_scenic] review 状态的记录不进候选池；补全坐标后由 geocode_pois.py 转 active")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
