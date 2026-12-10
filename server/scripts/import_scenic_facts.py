"""把前端 A 级景区台账的 id / 主题 / 等级 / 门票 / 营业时间灌进后端。

一次运行完成四件事（幂等，可反复执行）
--------------------------------------
1. `pois.scenic_id` ← 前端 `getScenicId()` 复算值（连接键，见 alembic 0005）；
2. `pois.theme` / `pois.level` ← 台账的 `category` / `level`；
3. `pois.city` / `district` / `address_zh` 校正（台账是权威源）；
4. `fact_records` ← `scenic-details/<scenic_id>.json` 的 `openHours` / `ticket`。

为什么用 id 而不是地址匹配
--------------------------
`scenic-details/<id>.json` 的文件名就是 `city-districtSlug-hash8(name)`。
用同一算法从台账复算，684 个详情文件能命中台账 543/688（79%）；而按地址精确匹配
只有 66/681（~10%），会把 90% 的门票/营业时间丢掉。

数据口径
--------
- 只导入**中文原文**（`scenic-details` 的 `openHours` / `ticket` 就是中文）；
  `scenic-i18n/facts.json` 那份只有 en/vi/th 机翻，没有中文原文，不能进 `source_quote`。
- 有值才写事实：空串不写成一条「没有数据的事实」。
- `constraint_grade`：来源是 .gov.cn / 政府·文旅局·运营方官网判 `hard`，其余 `reference`。
- **不编造 sources**：来源名与 URL 取 `basicSource`（门票/时间的专门来源），
  缺失时回退 `source`（简介来源）。两者都没有就跳过该条，不挂一个假来源。

用法
----
    python scripts/import_scenic_facts.py --dry-run
    python scripts/import_scenic_facts.py
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

WEB_DATA = Path(__file__).resolve().parents[2] / "web" / "src" / "data"

#: 文件名 → 中文城市名（与 Poi.city 存储口径一致；与 import_scenic_cities 一致）
CITY_FILES: dict[str, str] = {
    "guilin": "桂林市", "nanning": "南宁市", "liuzhou": "柳州市", "beihai": "北海市",
    "hechi": "河池市", "baise": "百色市", "guigang": "贵港市", "chongzuo": "崇左市",
    "wuzhou": "梧州市", "yulin": "玉林市", "qinzhou": "钦州市", "hezhou": "贺州市",
    "laibin": "来宾市", "fangchenggang": "防城港市",
}

#: district 中文名 → slug。从 destinations.ts 解析太脆；这里用与前端一致的回落规则：
#: 匹配不到就用 `d-<hash8(district)>`（前端 getScenicDistrictSlug 的行为）。
_CITY_CN_TO_KEY = {v: k for k, v in CITY_FILES.items()}


def hash8(value: str) -> str:
    """与 web/src/data/scenic/index.ts 的 hash8 逐字一致（32 位 FNV-1a + base36 后 7 位）。"""
    h = 2166136261
    for ch in value:
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    n = h
    out = ""
    if n == 0:
        out = "0"
    while n:
        out = digits[n % 36] + out
        n //= 36
    return out.rjust(7, "0")[-7:]


def load_district_slugs() -> dict[str, dict[str, str]]:
    """解析 destinations.ts 的 (slug, zh) 对，得到 city_key → {中文区县: slug}。

    文件格式固定（`{ slug: 'xiufeng', zh: '秀峰区', en: '...' }`），
    正则只取前两个键，不依赖缩进。
    """
    src = (WEB_DATA / "destinations.ts").read_text(encoding="utf-8")
    out: dict[str, dict[str, str]] = {}
    city_key = None
    for line in src.splitlines():
        ck = re.search(r"^\s{4}key:\s*'([a-z]+)'", line)
        if ck:
            city_key = ck.group(1)
            out.setdefault(city_key, {})
            continue
        m = re.search(r"slug:\s*'([^']+)',\s*zh:\s*'([^']+)'", line)
        if m and city_key:
            out[city_key][m.group(2)] = m.group(1)
    return out


def scenic_id_of(rec: dict, slugs: dict[str, dict[str, str]]) -> str | None:
    city_key = _CITY_CN_TO_KEY.get((rec.get("city") or "").strip())
    if not city_key:
        return None
    district = (rec.get("district") or "").strip()
    slug = slugs.get(city_key, {}).get(district) or f"d-{hash8(district)}"
    return f"{city_key}-{slug}-{hash8((rec.get('name') or ''))}"


_OFFICIAL_HINT = re.compile(
    r"\.gov\.cn(/|$)|政府|文化和旅游|文旅|管理局|管理委员会|运营方|官网|旅游文体"
)
_WINDOW_RE = re.compile(r"(\d{1,2})[:：](\d{2})\s*[-–—~至]\s*(\d{1,2})[:：](\d{2})")
_CUTOFF_RE = re.compile(r"(\d{1,2})[:：](\d{2})\s*(?:停止入场|停止售票|截止入场|停止入园|停止售检票)")


def hours_value(text: str) -> dict:
    """营业时间文本 → answer_value。解析不出主区间就只留 note（不猜时间）。"""
    t = (text or "").strip()
    if not t:
        return {}
    if re.search(r"全天|24\s*小时|全日", t):
        return {"all_day": True}
    m = _WINDOW_RE.search(t)
    if not m:
        return {"note": t}
    o_h, o_m, c_h, c_m = (int(m.group(1)), m.group(2), int(m.group(3)), m.group(4))
    value: dict = {"windows": [{"open": f"{o_h:02d}:{o_m}", "close": f"{c_h:02d}:{c_m}"}]}
    cut = _CUTOFF_RE.search(t)
    if cut:
        value["windows"][0]["entry_cutoff"] = f"{int(cut.group(1)):02d}:{cut.group(2)}"
    return value


def ticket_value(text: str) -> dict:
    """票价文本 → answer_value。

    只有「免费」或能取到明确数字时才结构化；`includes` 不臆造
    （台账按 includes 分组算预算，乱填会让票价进预算口径）。
    """
    t = (text or "").strip()
    if not t:
        return {}
    if re.search(r"免费|免票|不收费|无需购票|无需门票", t):
        return {"adult": 0, "free": True}
    m = re.search(r"(\d+(?:\.\d+)?)\s*元", t)
    if m:
        try:
            return {"adult": float(m.group(1))}
        except ValueError:
            return {"note": t}
    return {"note": t}


def official(source_name: str, source_url: str) -> bool:
    return bool(_OFFICIAL_HINT.search(source_url or "")) or bool(_OFFICIAL_HINT.search(source_name or ""))


def main() -> int:
    parser = argparse.ArgumentParser(description="导入景区台账（id/主题/等级 + 门票/营业时间事实）")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--city", default=None, help="只处理该中文城市名（如 桂林市）")
    args = parser.parse_args()

    scenic_dir = WEB_DATA / "scenic"
    details_dir = WEB_DATA / "scenic-details"
    if not scenic_dir.is_dir() or not details_dir.is_dir():
        raise SystemExit(f"前端数据目录不存在: {scenic_dir} / {details_dir}")

    slugs = load_district_slugs()
    ledger: list[dict] = []
    for fname, city_cn in CITY_FILES.items():
        path = scenic_dir / f"{fname}.json"
        if not path.is_file():
            continue
        for r in json.loads(path.read_text(encoding="utf-8")):
            name = (r.get("name") or "").strip()
            if not name:
                continue
            if args.city and r.get("city") != args.city:
                continue
            sid = scenic_id_of(r, slugs)
            ledger.append({**r, "name_zh": name, "scenic_id": sid})

    with_sid = sum(1 for r in ledger if r["scenic_id"])
    details = {p.stem: p for p in details_dir.glob("*.json")}
    matched = [r for r in ledger if r["scenic_id"] in details]
    print(f"[scenic_ledger] 台账 {len(ledger)} 条，算出 id {with_sid} 条，有详情文件 {len(matched)} 条")

    print(f"[scenic_ledger] 详情文件 {len(details)} 个，命中台账 "
          f"{len({r['scenic_id'] for r in matched})} 个")

    if args.dry_run:
        for r in matched[:6]:
            d = json.loads(details[r["scenic_id"]].read_text(encoding="utf-8"))
            print(f"  {r['scenic_id']:36} level={r.get('level'):4} theme={r.get('category'):6} "
                  f"hours={str(d.get('openHours'))[:14]!r} ticket={str(d.get('ticket'))[:18]!r}")
        print("[scenic_ledger] dry-run 结束，未写库")
        return 0

    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.models import FactRecord, FactSource, Poi

    engine = get_engine()
    now = datetime.now(timezone.utc)
    created = updated = poi_sid = poi_meta = facts = skipped_src = 0

    with Session(engine) as db:
        # (city, name) → Poi：与 import_scenic_cities.py 的写入键一致
        pois = {(p.city or "", (p.name_zh or "").strip()): p for p in db.query(Poi).all()}

        for r in ledger:
            poi = pois.get((r.get("city") or "", r["name_zh"]))
            if poi is None:
                continue
            changed = False
            if r["scenic_id"] and poi.scenic_id != r["scenic_id"]:
                poi.scenic_id = r["scenic_id"]
                poi_sid += 1
                changed = True
            # theme / level / city / district / address：台账是权威源
            for col, val in (("theme", r.get("category")), ("level", r.get("level")),
                             ("district", r.get("district")), ("address_zh", r.get("address"))):
                v = (val or "").strip() or None
                if v and getattr(poi, col) != v:
                    setattr(poi, col, v)
                    changed = True
            if changed:
                poi_meta += 1

            detail_path = details.get(r["scenic_id"] or "")
            if detail_path is None:
                continue
            d = json.loads(detail_path.read_text(encoding="utf-8"))
            hours = (d.get("openHours") or "").strip()
            ticket = (d.get("ticket") or "").strip()
            if not hours and not ticket:
                continue

            src_info = d.get("basicSource") or d.get("source") or {}
            src_name = str(src_info.get("name") or "").strip()
            src_url = str(src_info.get("url") or "").strip()
            if not src_name and not src_url:
                # 没有来源就不写事实：挂一条假来源等于伪造出处
                skipped_src += 1
                continue
            grade = "hard" if official(src_name, src_url) else "reference"
            title = (src_name or src_url)[:200]

            src = None
            if src_url:
                src = db.query(FactSource).filter(FactSource.url == src_url).first()
            if src is None:
                src = db.query(FactSource).filter(FactSource.title == title).first()
            if src is None:
                src = FactSource(
                    title=title, publisher=(src_name or "公开整理")[:60], url=src_url or None,
                    source_type="official" if grade == "hard" else "media", fetched_at=now,
                )
                db.add(src)
                db.flush()

            for kind, text, label, question in (
                ("hours", hours, "营业时间", f"{poi.name_zh}的营业时间？"),
                ("ticket", ticket, "门票", f"{poi.name_zh}的门票多少钱？"),
            ):
                if not text:
                    continue
                fact_key = f"poi:{poi.id}:{kind}"
                payload = {
                    "category": kind,
                    "poi_id": poi.id,
                    "question": question,
                    "answer_value": hours_value(text) if kind == "hours" else ticket_value(text),
                    "answer_text": text,
                    "source_id": src.id,
                    # source_quote 口径是「原文恒为中文」：scenic-details 里这两项本身就是中文
                    "source_quote": text,
                    "locator": f"scenic-details/{r['scenic_id']}.json · {label}",
                    "fetched_at": now,
                    "valid_until": date.today() + timedelta(days=180),
                    "review_due_at": date.today() + timedelta(days=120),
                    "status": "active",
                    "verified_level": "A",
                    "constraint_grade": grade,
                    "translations": {},
                }
                rec = db.query(FactRecord).filter(FactRecord.fact_key == fact_key).first()
                if rec is None:
                    db.add(FactRecord(fact_key=fact_key, **payload))
                    created += 1
                else:
                    for k, v in payload.items():
                        setattr(rec, k, v)
                    updated += 1
                facts += 1

        db.commit()
        n_hours = db.query(FactRecord).filter(FactRecord.category == "hours").count()
        n_ticket = db.query(FactRecord).filter(FactRecord.category == "ticket").count()
        n_theme = db.query(Poi).filter(Poi.theme.isnot(None)).count()
        n_sid = db.query(Poi).filter(Poi.scenic_id.isnot(None)).count()

    print(f"[scenic_ledger] poi 写入 scenic_id {poi_sid} 条；poi 元数据更新 {poi_meta} 条")
    print(f"[scenic_ledger] 事实新增 {created}，更新 {updated}，无来源跳过 {skipped_src}")
    print(f"[scenic_ledger] pois: scenic_id={n_sid} theme={n_theme}")
    print(f"[scenic_ledger] fact_records: hours={n_hours} ticket={n_ticket}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
