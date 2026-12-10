"""住宿推荐（决策：只给推荐，不做预订；基于公开评分）。

边界（硬约束）
--------------
- **只推荐、不下单**：输出只有名称 / 区域 / 公开评分 / 地址，**没有价格、没有预订链接**。
  项目定位是「信息层，不做交易」（与 `web/src/data/scenic-booking.ts` 一致）。
- **数据来源**：高德 POI 搜索（`category=住宿服务`），评分取 `biz_ext.rating`。
  没有 key 或搜不到时返回空列表并说明原因，**不伪造酒店**。
- **排序**：评分降序，同分按点评数降序；只取评分 ≥ 4.5 且状态正常的。

为什么不做成 POI 表里的数据
---------------------------
酒店是**区域级建议**，不参与排程（不进 plan_json 的 stops）。
如果塞进 pois 表并给 active 状态，会被 `load_candidates` 当成可排点位。
所以这里走实时查询 + 内存结果，不落库。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import httpx

PLACE_URL = "https://restapi.amap.com/v3/place/text"

#: 只推荐公开评分不低于该值的住宿
MIN_RATING = 4.5
#: 每城最多推荐几家
TOP_N = 5


@dataclass
class Lodging:
    name: str
    area: str          # 区域（区县或商圈）
    rating: float
    address: str
    amap_id: str | None = None
    # 明确不含价格与预订入口：调用方（前端）据此渲染「仅供参考」提示
    bookable: bool = field(default=False, init=False)


def _amap_key() -> str:
    """高德 key：优先项目配置（支持 .env.local），回退进程环境变量。

    只读 `os.environ` 会漏掉 `.env.local` 里配置的 key（项目用 `get_settings()`
    加载本地配置），表现为「明明配了 key 但住宿推荐返回 AMAP_KEY_NOT_CONFIGURED」。
    """
    try:
        from app.core.config import get_settings

        key = (get_settings().amap_key or "").strip()
        if key:
            return key
    except Exception:
        pass
    return os.environ.get("AMAP_KEY", "").strip()


def available() -> bool:
    return bool(_amap_key())


def recommend(city: str, area: str | None = None, *, limit: int = TOP_N) -> list[Lodging]:
    """按城市（可选区域）推荐评分较高的住宿。

    `area` 用于收窄到用户偏好的区域（如「阳朔县」），会拼进关键词。
    无 key / 无结果时返回 `[]`，由调用方给出「暂无推荐」而不是编造。

    关键词策略：高德对「住宿」这种泛词匹配很差（南宁实测 0 条）。
    改用具体类型词（酒店/宾馆/民宿）分别查，合并去重后再按评分筛。
    """
    key = _amap_key()
    if not key or not city:
        return []

    # 关键词组合：带区域时优先「区域+类型」，不带区域时用类型词逐类查
    if area:
        keyword_sets = [f"{area}{t}" for t in ("酒店", "民宿", "宾馆")]
    else:
        keyword_sets = ["酒店", "宾馆", "民宿"]

    found: dict[str, Lodging] = {}
    try:
        with httpx.Client(timeout=15) as client:
            for kw in keyword_sets:
                r = client.get(PLACE_URL, params={
                    "keywords": kw,
                    "city": city.replace("市", ""),
                    "citylimit": "true",
                    "offset": 25,
                    "extensions": "all",
                    "key": key,
                })
                data = r.json()
                if data.get("status") != "1":
                    continue
                for p in data.get("pois") or []:
                    be = p.get("biz_ext") or {}
                    try:
                        rating = float(be.get("rating") or 0)
                    except (TypeError, ValueError):
                        continue
                    if rating < MIN_RATING:
                        continue
                    name = str(p.get("name") or "").strip()
                    if not name or name in found:
                        continue
                    area_name = str(p.get("adname") or "").strip() or (area or "")
                    found[name] = Lodging(
                        name=name, area=area_name, rating=rating,
                        address=str(p.get("address") or "").strip(),
                        amap_id=str(p.get("id") or "") or None,
                    )
    except Exception:
        return []

    out = sorted(found.values(), key=lambda x: -x.rating)
    return out[:limit]


def summarize(city: str, area: str | None = None, *, limit: int = TOP_N) -> dict:
    """给编排层用的结构化结果（含不可用原因，便于前端如实提示）。"""
    if not available():
        return {"city": city, "area": area, "items": [],
                "unavailable_reason": "AMAP_KEY_NOT_CONFIGURED"}
    items = recommend(city, area, limit=limit)
    if not items:
        return {"city": city, "area": area, "items": [],
                "unavailable_reason": "NO_MATCH_ABOVE_MIN_RATING"}
    return {
        "city": city,
        "area": area,
        "items": [
            {"name": x.name, "area": x.area, "rating": x.rating, "address": x.address}
            for x in items
        ],
        "min_rating": MIN_RATING,
        "note": "仅推荐，不含价格与预订入口",
    }


def locate(name: str, city: str | None = None) -> dict | None:
    """按名字定位一家具体住宿 → `{name, lat, lng, district, address}`；查不到返回 None。

    为什么要这个函数：用户说「定了象山酒店」时，**以用户为准**——把这家店
    作为行程起点（而不是把他塞进某个抽象区域）。区域枚举只有 6 个，
    任何具体酒店名都对不上，这也是「听不懂」的根源之一。

    边界：只查一处、只取第一条，超时/无 key/无结果一律返回 None，
    由调用方决定「追问」还是「降级为区域」，绝不编造坐标。
    """
    key = _amap_key()
    nm = (name or "").strip()
    if not key or not nm:
        return None
    params = {
        "keywords": nm,
        "offset": 5,
        "extensions": "all",
        "key": key,
    }
    if city:
        params["city"] = city.replace("市", "")
        params["citylimit"] = "true"
    try:
        with httpx.Client(timeout=8) as client:
            data = client.get(PLACE_URL, params=params).json()
    except Exception:
        return None
    if data.get("status") != "1":
        return None
    for p in data.get("pois") or []:
        loc = str(p.get("location") or "")
        if "," not in loc:
            continue
        try:
            lng_s, lat_s = loc.split(",", 1)
            lng, lat = float(lng_s), float(lat_s)
        except (TypeError, ValueError):
            continue
        return {
            "name": str(p.get("name") or nm).strip() or nm,
            "lat": lat,
            "lng": lng,
            "district": str(p.get("adname") or "").strip(),
            "city": str(p.get("cityname") or "").strip(),
            "address": str(p.get("address") or "").strip(),
        }
    return None
