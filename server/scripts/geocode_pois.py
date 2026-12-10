"""用高德 POI 搜索补全 pois 的坐标 / 营业时间 / 评分，成功者转 active。

为什么用 POI 搜索而不是地理编码
--------------------------------
`v3/geocode/geo` 只返回坐标，没有营业时间和评分；
`v3/place/text`（extensions=all）一次返回：
  - `location`（经纬度）
  - `biz_ext.open_time`（营业时间，如 "08:00-18:00" / "24小时营业"）
  - `biz_ext.rating`（公开评分，如 "4.7"）
所以用 POI 搜索，一条请求拿全三样。

两阶段导入的第二阶段
--------------------
`import_scenic_cities.py` 把 688 条写成 `status='review'`；
本脚本补全成功后转 `status='active'`，它们才进候选池。
补不全的保持 `review`，**不伪造坐标**（占位坐标会被排程排到错误位置）。

配额与限流
----------
高德 Web 服务个人 key 日配额 5000 次。688 条 + 重试在一天内可完成。
每次请求间隔 `--sleep` 秒（默认 0.12），避免触发 QPS 限制。

用法
----
    $env:AMAP_KEY = "..."
    python scripts/geocode_pois.py --dry-run          # 只统计待补数量
    python scripts/geocode_pois.py --limit 50         # 先跑 50 条验证
    python scripts/geocode_pois.py                    # 全量
    python scripts/geocode_pois.py --city 桂林市       # 只补某个城市
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

PLACE_URL = "https://restapi.amap.com/v3/place/text"

#: 高德营业时间 → (open_min, close_min)。支持 "08:00-18:00" / "24小时营业" / "09:00-17:30"
_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})\s*[-–~至]\s*(\d{1,2}):(\d{2})")


def parse_open_time(raw: str | None) -> tuple[int, int] | None:
    """把高德的营业时间字符串解析成 (open_min, close_min)。

    返回 None 表示无法解析——调用方保持 review，不猜。

    处理的格式（高德实际返回的几种）：
    - `08:00-18:00`           普通
    - `24小时营业`             全天
    - `11:00-23:00 10:00-14:00 17:00-22:00`  多时段（取并集：最早开、最晚关）
    - `10:00-02:00`           跨午夜（餐厅/夜市/酒吧大量如此）

    跨午夜的处理：close < open 时视为次日，close 记为 `24*60 + close`。
    调用方需要知道"这个窗口跨天"时，可用 `window_spans_midnight()` 判断。
    """
    if not raw:
        return None
    text = str(raw).strip()
    if "24" in text and ("小时" in text or "hours" in text.lower()):
        return 0, 23 * 60 + 59

    spans: list[tuple[int, int]] = []
    for m in _TIME_RE.finditer(text):
        h1, m1, h2, m2 = (int(x) for x in m.groups())
        if not (0 <= h1 <= 23 and 0 <= m1 <= 59 and 0 <= m2 <= 59):
            continue
        open_min = h1 * 60 + m1
        # close 允许 24（表示当天结束）
        if h2 == 24:
            close_min = 24 * 60 - 1
        elif 0 <= h2 <= 23:
            close_min = h2 * 60 + m2
        else:
            continue
        if close_min == open_min:
            continue
        if close_min < open_min:
            # 跨午夜：次日关门。用 24*60 + close 表示，调用方据此判断跨天。
            close_min = 24 * 60 + close_min
        spans.append((open_min, close_min))

    if not spans:
        return None
    # 多时段取并集：最早开门、最晚关门（保守：宁可窗口宽，不误判为不可排）
    return min(s[0] for s in spans), max(s[1] for s in spans)


def window_spans_midnight(win: tuple[int, int]) -> bool:
    """窗口是否跨午夜（close 超过 24:00）。"""
    return win[1] >= 24 * 60


#: 按景区类型估算步行强度（1=轻松 2=适中 3=费力）。
#: 高德不提供步行强度，全部用模型默认值 2 会让每个点按 40 分钟计，
#: 一天排 5 个点就是 200 分钟，**必然超过 relaxed 的 120 分钟上限**，
#: 校验器直接判 WALK_CAP_EXCEEDED（实测：桂林 5 站 225 分钟 vs 上限 120）。
#:
#: 注意 `_walk_of` 的语义是**站内游览步行**（不含接驳），所以量级要按
#: 「这个景点里大概要走多久」估，不是「这个景点有多累」。
#: 判不出来保持 2（适中），不夸大也不低估。
WALK_HINTS: tuple[tuple[tuple[str, ...], int], ...] = (
    # 山水/游船/溶洞/湖泊：以乘车、游船、洞内小径为主，站内步行很少
    (("漓江", "遇龙河", "漂流", "游船", "竹筏", "溶洞", "岩", "湖", "湿地", "温泉"), 1),
    # 古镇/街区/公园/场馆：走走停停，适中
    (("古镇", "古街", "西街", "公园", "广场", "街区", "步行街", "博物馆", "纪念馆",
      "馆", "园", "村", "寨"), 2),
    # 山/峰/岭/梯田/森林：爬升明显
    (("山", "峰", "岭", "梯田", "森林", "峡谷", "徒步"), 3),
)


def guess_walk_intensity(name: str) -> int:
    """按景区名猜步行强度。猜不出返回 2（适中），不夸大也不低估。"""
    for words, level in WALK_HINTS:
        if any(w in name for w in words):
            return level
    return 2


def search_place(client: httpx.Client, key: str, name: str, city: str) -> dict | None:
    """按名称 + 城市搜一条 POI。返回高德原始 pois[0]，无结果返回 None。"""
    try:
        r = client.get(PLACE_URL, params={
            "keywords": name, "city": city.replace("市", ""), "offset": 1,
            "extensions": "all", "key": key,
        })
        d = r.json()
    except Exception:
        return None
    if d.get("status") != "1":
        return None
    pois = d.get("pois") or []
    return pois[0] if pois else None


def _clean_name(name: str, city: str) -> str:
    """去掉「广西壮族自治区」「XX市」前缀，提高高德匹配率。"""
    s = name
    for prefix in ("广西壮族自治区", "广西"):
        if s.startswith(prefix):
            s = s[len(prefix):]
    if s.startswith(city):
        s = s[len(city):]
    # 再去掉区县前缀（如「秀峰区」）会过度削减，保留原名兜底
    return s.strip() or name


#: 景区通用后缀（长后缀优先），用于构造更短的搜索关键词变体
_SUFFIXES = ("风景旅游区", "生态旅游区", "文化旅游区", "旅游度假区", "旅游区", "风景区", "景区", "度假区", "公园")


def _variants(name: str, city: str, district: str | None) -> list[str]:
    """搜索关键词变体，按优先级排列（每条 POI 最多消耗 len(variants) 次请求）。

    官方全名（「广西壮族自治区南宁市青秀区南宁青秀山风景旅游区」）在高德
    关键词搜索里命中率低——高德库里叫「青秀山」或「青秀山风景区」。
    变体越搜越短，命中即停。
    """
    v1 = _clean_name(name, city)
    out = [v1]
    if district:
        v2 = v1.replace(district, "", 1).strip()
        if v2 and v2 != v1:
            out.append(v2)
    v = out[-1]
    for suf in _SUFFIXES:
        if v.endswith(suf) and len(v) - len(suf) >= 2:
            v = v[: -len(suf)]
            break
    if v != out[-1] and len(v) >= 2:
        out.append(v)
    # 去重保序
    seen: set[str] = set()
    return [x for x in out if not (x in seen or seen.add(x))]


def main() -> int:
    parser = argparse.ArgumentParser(description="高德补全 POI 坐标/营业时间/评分")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="最多处理多少条（0=全部）")
    parser.add_argument("--city", default="", help="只处理该城市（如 桂林市）")
    parser.add_argument("--status", default="review",
                        help="处理哪个状态的 POI（默认 review；active=补全已入库的台账行）")
    parser.add_argument("--sleep", type=float, default=0.12, help="每次请求间隔秒")
    parser.add_argument("--key", default="", help="高德 key（默认读 AMAP_KEY）")
    args = parser.parse_args()

    key = args.key or os.environ.get("AMAP_KEY", "").strip()
    if not key:
        raise SystemExit("缺少高德 key：设置 AMAP_KEY 或用 --key 传入")

    from sqlalchemy.orm import Session

    from app.core.db import get_engine
    from app.models import Poi

    engine = get_engine()
    db = Session(engine)
    try:
        q = db.query(Poi).filter(Poi.status == args.status)
        if args.city:
            q = q.filter(Poi.city == args.city)
        todo = q.order_by(Poi.city, Poi.id).all()
        print(f"[geocode] 待补全 {len(todo)} 条" + (f"（城市={args.city}）" if args.city else ""))
        if args.limit:
            todo = todo[: args.limit]
            print(f"[geocode] 本次处理 {len(todo)} 条（--limit {args.limit}）")

        if args.dry_run:
            for p in todo[:10]:
                print(f"  {p.city} / {p.name_zh}")
            print("[geocode] dry-run 结束，未写库")
            return 0

        ok = no_coord = no_window = failed = dup = 0
        # 已被占用的 amap_id：多条景区名可能匹配到同一个高德 POI
        # （如「鹅泉景区」与「靖西鹅泉」都搜到 B0308006PK）。amap_id 有唯一约束，
        # 第二条若直接写会抛 UniqueViolation。这里显式跳过并计数，不静默覆盖。
        used_amap: set[str] = {
            a for (a,) in db.query(Poi.amap_id).filter(Poi.amap_id.isnot(None)).all()
        }
        with httpx.Client(timeout=20) as client:
            for i, p in enumerate(todo, start=1):
                # 多级关键词变体：官方长全名命中率低，越短越好命中，命中即停
                raw = None
                for v in _variants(p.name_zh, p.city or "", p.district):
                    raw = search_place(client, key, v, p.city or "")
                    time.sleep(args.sleep)
                    if raw is not None:
                        break
                if raw is None:
                    failed += 1
                    continue

                loc = str(raw.get("location") or "")
                if "," not in loc:
                    no_coord += 1
                    continue
                try:
                    lng_s, lat_s = loc.split(",", 1)
                    lat, lng = float(lat_s), float(lng_s)
                except ValueError:
                    no_coord += 1
                    continue
                if not (3.0 <= lat <= 54.0 and 73.0 <= lng <= 136.0):
                    no_coord += 1
                    continue

                amap_id = str(raw.get("id") or "") or None
                if amap_id and amap_id in used_amap and amap_id != p.amap_id:
                    # 同一高德 POI 已被另一条景区占用：保留坐标（同一地点），
                    # 但不重复写 amap_id，避免唯一约束冲突。
                    amap_id = None
                    dup += 1

                be = raw.get("biz_ext") or {}
                win = parse_open_time(be.get("open_time"))
                rating_raw = be.get("rating")
                try:
                    rating = float(rating_raw) if rating_raw not in (None, "", []) else None
                except (TypeError, ValueError):
                    rating = None

                # 台账行（active）已有官方坐标（WGS84 已纠偏 GCJ-02），不覆盖；
                # 只有无坐标的行才落高德坐标。
                has_coord = p.lat is not None and p.lng is not None
                if not has_coord:
                    p.lat, p.lng = lat, lng
                if amap_id:
                    p.amap_id = amap_id
                    used_amap.add(amap_id)
                if not p.address_zh:
                    p.address_zh = str(raw.get("address") or "") or None
                if rating is not None and 0 < rating <= 5:
                    p.rating = rating

                if win is None:
                    # 有坐标但没营业时间：不能从这里拿时间窗。
                    # review 行保持 review（不进候选）；active 台账行保持 active，
                    # 运行时走 reference 缺省窗（08:30–17:30）兜底。
                    no_window += 1
                else:
                    p.open_windows = {
                        "open_min": win[0], "close_min": win[1],
                        "entry_cutoff_min": max(win[0], win[1] - 60),
                        "source": "amap",
                    }
                    # 按景区类型估步行强度，避免全部按 40 分钟计导致步行超限
                    p.walk_intensity = guess_walk_intensity(p.name_zh)
                    if p.status == "review":
                        p.status = "active"
                    ok += 1

                if i % 50 == 0:
                    db.commit()
                    print(f"  进度 {i}/{len(todo)}：active +{ok}，无时间窗 {no_window}，"
                          f"失败 {failed}，重复 amap_id {dup}")

        db.commit()
        total_active = db.query(Poi).filter(Poi.status == "active").count()
        total_review = db.query(Poi).filter(Poi.status == "review").count()
        print(f"\n[geocode] 完成：转 active {ok} 条")
        print(f"[geocode] 有坐标但无营业时间（保持 review）{no_window} 条")
        print(f"[geocode] 无坐标 {no_coord} 条，搜索失败 {failed} 条，重复 amap_id {dup} 条")
        print(f"[geocode] 库内：active={total_active}，review={total_review}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
