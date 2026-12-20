"""两阶段求解器（§8）：A 分日聚类 → B 每日 OR-Tools Routing → C 全局复核。

硬规则（§2.3）：本模块是纯确定性计算，禁止调用 LLM；所有时间/价格/顺序
由本模块或数据库产生。3 秒硬超时，超时返回当前最优解 optimal=False。
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any

from app.solver.params import PARAMS, to_hhmm, to_min

try:
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2
    HAS_ORTOOLS = True
except ImportError:  # 本机无 ortools 时仍可做语法检查与估计路径
    HAS_ORTOOLS = False


@dataclass
class PoiInput:
    id: int
    name_zh: str
    name_vi: str = ""
    name_en: str = ""
    name_th: str = ""
    address_zh: str = ""
    lat: float = 0.0
    lng: float = 0.0
    stay_minutes: int = 60
    walk_intensity: int = 2
    ticket_cny: float = 0.0
    ticket_known: bool = False
    category: str = "scenic"
    #: 所属城市（多城排程用）。空串表示未知（旧数据/单城场景）。
    city: str = ""
    #: 台账主题（自然山水 / 历史人文 / 主题乐园 / 溶洞 / 瀑布 …）。
    #: 2026-12-19 新增：`poi_type_repeated` 规则需要它判断"连看两个溶洞"这类审美重复。
    theme: str = ""
    #: 需提前预约/抢票（如遇龙河竹筏）。2026-12-19 新增：
    #: `advance_booking_missing` 规则据此提示用户"排进去了但要先抢票"。
    advance_booking: bool = False
    # 保守交集后的时间窗（分钟数）；entry_cutoff 为停止入场
    open_min: int = to_min("08:00")
    close_min: int = to_min("18:00")
    entry_cutoff_min: int = to_min("17:30")
    locked: bool = False
    priority: float = 1.0


@dataclass
class SolveRequest:
    days: int
    start_date: str
    start_time: str
    rhythm: str = "relaxed"
    budget_cny: float | None = None
    origin_name: str = ""
    origin_lat: float = 0.0
    origin_lng: float = 0.0
    #: 出发地所在城市（中文名）。跨城排程时用它判断"起点→首站"是否跨城。
    origin_city: str = ""
    party_adults: int = 1
    party_elders: int = 0
    party_children: int = 0
    locked_ids: list[int] = field(default_factory=list)
    # 可选路径矩阵：{"{from_id}->{to_id}": {"minutes","mode","estimated","distance_m"}}，
    # from_id=0 表示当日起点（origin）。命中且 estimated=False 的腿为实测/缓存实测值。
    matrix: dict[str, dict] | None = None
    # 冲突方案放宽标记（§8.5）：放宽预算 / 放宽体力（改打车，等价于提高步行上限）
    relax_budget: bool = False
    relax_walk: bool = False
    #: 城市间铁路接驳表：{"桂林市->南宁市": 130}（分钟）。
    #: 跨城行程必须用它，不能用城市内公交速度估算（桂林→南宁直线 300km，
    #: 按 300 m/min 会算出 1598 分钟，行程直接不可行）。
    rail_minutes: dict[str, int] | None = None
    #: 单日 POI 上限覆盖（PARAMS.poi_cap 按 rhythm 的默认值之外）。
    #: 用途：局部重排加途径点时，用户显式要求把点塞进已满的一天——
    #: 上限 +2 后仍放不下才报 NO_FIT（"当天景点较多"比"放不下"更诚实可用）。
    poi_cap_override: int | None = None
    #: 城市中心坐标表 {城市名: [lat, lng]}。求解器是纯计算模块（进程池里无 DB、
    #: 不 import agent 层），闭环/过渡日需要"当日终点锚点"的城市坐标，
    #: 因此由 `build_payload` 随 payload 传进来。缺失时退化为"不闭环"（旧行为）。
    city_centers: dict[str, list[float]] | None = None
    #: 是否让每日行程闭环（从当日起点出发、到当日终点结束，含返程接驳）。
    #: 默认 True：公开行程报告的通行做法是"不走回头路 + 当天回到落脚点"。
    close_loop: bool = True
    #: 用户声明的目的地顺序（`slots.destination` 原序）。分天时**按此顺序**排城市，
    #: 而不是按候选数量——用户说"先去桂林再去柳州"，动线就该是桂林→柳州。
    destination_order: list[str] | None = None


@dataclass
class SolveOutcome:
    feasible: bool
    reason: str = ""
    plan: dict = field(default_factory=dict)
    stats: dict = field(default_factory=lambda: {"feasible": False, "optimal": False, "solve_ms": 0, "dropped": [], "relaxations": []})


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


#: 跨城但无直达铁路数据时的惩罚时长（分钟）。
#: 4 小时：足够让求解器不愿主动串排两个无直达的城市，但不至于让整条行程判不可行
#: （用户仍可能看到"需中转"的提示，而不是一个 26 小时的荒谬数字）。
CROSS_CITY_NO_RAIL_MIN = 240

#: 铁路接驳时长缓存（城市对 → 分钟）。由 `SolveRequest.rail_minutes` 填充，
#: 数据源是 `fact_records` 的 `transfer` 类事实（`scripts/import_transfers.py`）。
_RAIL_CACHE: dict[tuple[str, str], int] = {}


def set_rail_minutes(mapping: dict[tuple[str, str], int]) -> None:
    """设置铁路接驳表（求解器进程内调用，避免每次 travel_minutes 都查 DB）。"""
    _RAIL_CACHE.clear()
    _RAIL_CACHE.update(mapping)


def rail_transfer_minutes(from_city: str, to_city: str) -> int | None:
    """城市间铁路接驳分钟数。双向查（A→B 与 B→A 等价）。无数据返回 None。"""
    if not from_city or not to_city or from_city == to_city:
        return None
    for key in ((from_city, to_city), (to_city, from_city)):
        if key in _RAIL_CACHE:
            return _RAIL_CACHE[key]
    return None


def travel_minutes(p: SolveRequest, a: PoiInput | None, b: PoiInput) -> tuple[int, str, bool]:
    """(分钟, 模式, 是否估算)。矩阵命中且非估算时用实测值；否则按距离估算（§13 降级）。

    跨城处理（多城支持的关键）：
    a 与 b 属于不同城市时，**不能**用城市内公交速度估算——桂林到南宁直线 300+ km，
    按 300 m/min 公交速度会算出 1598 分钟（26 小时），行程直接不可行。
    跨城统一走 `rail_transfer_minutes()`（来自 `fact_records` 的 transfer 类事实）。
    """
    if p.matrix:
        a_id = 0 if a is None else a.id
        leg = p.matrix.get(f"{a_id}->{b.id}")
        if leg and not leg.get("estimated"):
            mode = leg.get("mode") or "transit"
            return int(leg["minutes"]), mode, False

    # 跨城：用铁路接驳时长（不是城市内公交）
    # 注意 a 为 None 表示"当日起点"，此时起点城市由 req.origin_city 给出。
    a_city = (a.city if a is not None else (getattr(p, "origin_city", "") or ""))
    if a_city and b.city and a_city != b.city:
        rail = rail_transfer_minutes(a_city, b.city)
        if rail is not None:
            return rail, "rail", False
        # 没有直达接驳数据：明确返回一个高但有限的惩罚值，让求解器避免跨城串排，
        # 而不是算出 26 小时这种明显失真的数字。
        return CROSS_CITY_NO_RAIL_MIN, "rail", True

    la_lat, la_lng = (p.origin_lat, p.origin_lng) if a is None else (a.lat, a.lng)
    dist = haversine_m(la_lat, la_lng, b.lat, b.lng)
    # 近距步行，远距公交（同城场景的保守近似）
    if dist <= 1500:
        minutes = max(1, round(dist * PARAMS.estimate_detour_factor / PARAMS.walk_speed_m_per_min))
        return minutes, "walking", True
    minutes = max(5, round(dist * PARAMS.estimate_detour_factor / PARAMS.transit_speed_m_per_min))
    return minutes, "transit", True


def _round_up30(m: int) -> int:
    return ((m + 29) // 30) * 30


# ---------- 闭环锚点（公开行程报告的"不走回头路 + 当天回到落脚点"） ----------

@dataclass(frozen=True)
class DayAnchor:
    """某一天的起止锚点（闭环的两端）。

    为什么需要它：原实现每天都从 `origin` 出发、在**最后一个景点**结束，
    于是行程是"一条射线"而不是"一条闭环"——用户看完最后一个景点后，
    还要自己想办法回到住处/车站，报告里看不到这段返程，也不符合
    「从哪开始就到哪结束」的直觉（实测反馈）。

    现在的口径：
    - **起点锚点** = 当日出发地（第 1 天用用户确认的 origin；后续天用前一天的终点）；
    - **终点锚点** = 当日落脚点（单城=该城中心；跨城过渡日=下一个城市中心）；
    - 起止相同 → 闭环；不同 → 过渡日（如"桂林玩到阳朔，直接搭车去柳州"）。
    """

    start_name: str = ""
    start_lat: float = 0.0
    start_lng: float = 0.0
    start_city: str = ""
    end_name: str = ""
    end_lat: float = 0.0
    end_lng: float = 0.0
    end_city: str = ""

    @property
    def is_loop(self) -> bool:
        """起止锚点是否同一个（闭环）。"""
        return (abs(self.start_lat - self.end_lat) < 1e-6
                and abs(self.start_lng - self.end_lng) < 1e-6)

    @property
    def is_transition(self) -> bool:
        """跨城过渡日：起止城市不同（当天换落脚城市）。"""
        return bool(self.start_city and self.end_city and self.start_city != self.end_city)


def _city_center(req: SolveRequest, city: str) -> tuple[float, float] | None:
    """取城市中心坐标；未提供该城坐标时返回 None（不猜）。"""
    table = getattr(req, "city_centers", None) or {}
    hit = table.get(city)
    if not hit or len(hit) < 2:
        return None
    try:
        return float(hit[0]), float(hit[1])
    except (TypeError, ValueError):
        return None


def day_anchors(req: SolveRequest, daily: list[list[PoiInput]]) -> list[DayAnchor]:
    """为每一天计算起止锚点（闭环/过渡日的两端）。

    规则（对齐公开行程报告的写法）：
    1. 第 1 天起点 = 用户确认的出发地；之后每天起点 = 前一天的终点（当晚落脚处）；
    2. 当日有景点时，终点城市 = 当日最后一个景点所在城市（当天玩到哪就落脚在哪）；
    3. 当日无景点（空天）时，终点 = 起点（不制造无谓位移）；
    4. 若该城有中心坐标，终点用**城市中心**而不是最后一个景点——
       这样返程接驳才是"回城区/住处"的真实距离，而不是回到另一个景点。
    """
    anchors: list[DayAnchor] = []
    prev_end_name = req.origin_name
    prev_end_lat, prev_end_lng = req.origin_lat, req.origin_lng
    prev_end_city = getattr(req, "origin_city", "") or ""

    for d_index, bucket in enumerate(daily):
        start_name, start_lat, start_lng, start_city = (
            prev_end_name, prev_end_lat, prev_end_lng, prev_end_city)
        if not bucket:
            # 空天：原地不动（不制造位移），闭环
            anchors.append(DayAnchor(start_name, start_lat, start_lng, start_city,
                                     start_name, start_lat, start_lng, start_city))
            continue
        last = bucket[-1]
        end_city = getattr(last, "city", "") or start_city
        # 过渡日判定：**明天**要去别的城市 → 今天结束后就该动身过去，
        # 这样"今天桂林玩到阳朔，直接搭车去柳州"才成立（而不是第二天凭空出现在柳州）。
        next_city = ""
        for nxt in daily[d_index + 1:]:
            if nxt:
                next_city = getattr(nxt[-1], "city", "") or getattr(nxt[0], "city", "") or ""
                break
        transfer_city = next_city if (next_city and next_city != end_city) else ""
        target_city = transfer_city or end_city
        center = _city_center(req, target_city) if target_city else None
        if center is not None:
            end_lat, end_lng = center
            end_name = f"{target_city}（当日落脚点）" if target_city else last.name_zh
        else:
            # 无该城坐标：退回最后一个景点（至少是真实的点，不编坐标）
            end_lat, end_lng = last.lat, last.lng
            end_name = last.name_zh
        anchor = DayAnchor(start_name, start_lat, start_lng, start_city,
                           end_name, end_lat, end_lng, target_city)
        anchors.append(anchor)
        prev_end_name, prev_end_lat, prev_end_lng, prev_end_city = (
            anchor.end_name, anchor.end_lat, anchor.end_lng, anchor.end_city)
    return anchors


def _anchor_leg(req: SolveRequest, *, lat: float, lng: float, city: str,
                to_lat: float, to_lng: float, to_city: str) -> tuple[int, str, bool]:
    """锚点之间的接驳时长（起点→首站、末站→终点）。

    复用 `travel_minutes` 的口径（跨城走铁路、同城走距离估算），
    用一个临时 PoiInput 承载锚点坐标，避免另写一套距离逻辑。
    """
    if not lat and not lng:
        return 0, "transit", True
    fake = PoiInput(id=-1, name_zh="锚点", lat=lat, lng=lng, city=city)
    target = PoiInput(id=-2, name_zh="锚点", lat=to_lat, lng=to_lng, city=to_city)
    minutes, mode, estimated = travel_minutes(req, fake, target)
    return minutes, mode, estimated


def _food_arrive_in_meal_window(arrive: int, p: PoiInput) -> int | None:
    """把餐饮点的到达时刻对齐到用餐窗（午 11:30-13:30 / 晚 17:30-19:30）。

    为什么必须对齐：原来只保证"每天有 1 个 food"，不保证它落在饭点——
    餐厅可能被排在 15:00，而 12:00-13:00 用户还在景区里赶路（实测反馈）。
    规则：到达不早于窗开就等到窗开（提前到店休息是合理语义），但**最多等
    MEAL_MAX_WAIT 分钟**——15:43 到店硬等到 17:30 不是"提前"，是浪费一下午；
    这种放法不如丢弃餐厅、改用显式用餐占位。
    「到达 + 停留」放不进任何餐窗时返回 None（由调用方丢弃该点）。
    """
    latest_leave = min(p.entry_cutoff_min, p.close_min)
    for w_open, w_close in PARAMS.meal_windows:
        # PARAMS.meal_windows 是 "HH:MM" 字符串——必须先转分钟，否则与 int
        # 比较直接 TypeError（实测餐饮点一进当日子集就炸，生成中断）。
        w_open_min, w_close_min = to_min(w_open), to_min(w_close)
        a = max(arrive, w_open_min, p.open_min)
        if a - arrive > MEAL_MAX_WAIT_MIN:
            continue
        if a + p.stay_minutes <= min(latest_leave, w_close_min):
            return a
    return None


#: 用餐窗口与键的对应（顺序与 PARAMS.meal_windows 一致）
_MEAL_KEYS = ("lunch", "dinner")

#: 餐饮点最多允许提前到店等待的分钟数；超过就丢弃该点、改用显式用餐占位。
MEAL_MAX_WAIT_MIN = 45


def _meal_key_at(arrive: int) -> str | None:
    """到达时刻落在哪个用餐窗内（用于标记该餐已被真实餐饮点覆盖）。"""
    for key, (w_open, w_close) in zip(_MEAL_KEYS, PARAMS.meal_windows):
        if to_min(w_open) <= arrive <= to_min(w_close):
            return key
    return None


def _meal_before(cur: int, covered: set[str]) -> tuple[str, int, int] | None:
    """出发去下一站**之前**是否需要先吃饭。

    只在「已经接近饭点」（餐窗开始前 30 分钟内）才提前占位。旧实现用
    「本段结束会跨过饭点」判断，导致一天从 09:00 开始时先把午饭排在 11:30、
    09:00–11:30 整段空着（实测 Day2 上午两小时半没有安排）。
    09:00 出发的正确做法是先玩、玩到 11:30 再吃，由 `_meal_after` 负责。
    """
    for key, (w_open, w_close) in zip(_MEAL_KEYS, PARAMS.meal_windows):
        if key in covered:
            continue
        wo, wc = to_min(w_open), to_min(w_close)
        if cur < wo - 30:
            continue
        at = max(cur, wo)
        minutes = min(int(PARAMS.meal_minutes.get(key, 60)), wc - at)
        if minutes < 30:
            continue
        return key, at, minutes
    return None


def _meal_after(leave: int, covered: set[str]) -> tuple[str, int, int] | None:
    """上一站**结束后**刚好到了饭点：把用餐时间补在下一段之前。

    例：09:00–11:30 玩完第一个景点，午饭就应该紧接着 11:30 开始，
    而不是把午饭插在景点前面、让上午空着。
    """
    for key, (w_open, w_close) in zip(_MEAL_KEYS, PARAMS.meal_windows):
        if key in covered:
            continue
        wo, wc = to_min(w_open), to_min(w_close)
        if leave < wo:
            continue
        at = max(leave, wo)
        minutes = min(int(PARAMS.meal_minutes.get(key, 60)), wc - at)
        if minutes < 30:
            continue
        return key, at, minutes
    return None


def _meal_overhead_minutes(start_min: int) -> int:
    """当日需要为用餐预留的总时长（供 OR-Tools 时间维容量扣减）。"""
    total = 0
    for key, (w_open, w_close) in zip(_MEAL_KEYS, PARAMS.meal_windows):
        if to_min(w_close) > start_min and to_min(w_open) < to_min(PARAMS.day_end):
            total += int(PARAMS.meal_minutes.get(key, 60))
    return total


def _meal_stop(seq: int, key: str, arrive: int, minutes: int, gap: int,
               prev_name: str) -> dict:
    """显式用餐占位（不是 POI，不产生门票，不参与预算）。"""
    names = {
        "lunch": ("午餐（自行安排）", "Lunch (self-arranged)", "Bữa trưa (tự túc)",
                  "มื้อกลางวัน (จัดเอง)"),
        "dinner": ("晚餐（自行安排）", "Dinner (self-arranged)", "Bữa tối (tự túc)",
                   "มื้อเย็น (จัดเอง)"),
    }[key]
    zh, en, vi, th = names
    return {
        "seq": seq, "poi_id": -1 if key == "lunch" else -2,
        "name_zh": zh, "name_vi": vi, "name_en": en, "name_th": th,
        "address_zh": "", "category": "meal", "meal_key": key,
        "arrive": to_hhmm(arrive), "leave": to_hhmm(arrive + minutes),
        "stay_minutes": minutes, "walk_minutes": 0,
        # gap 是「上一站离开 → 开始用餐」的空档（等待/就近找店），计 0 公里。
        # 记为 rest 而不是 walking，避免被算进步行上限或交通花费。
        "travel": {"mode": "rest", "minutes": gap, "distance_m": 0,
                   "from": "meal", "from_zh": prev_name, "to_zh": zh,
                   "estimated": False, "buffer_minutes": 0},
        "ticket_cny": 0.0, "ticket_note": None, "ticket_known": False,
        "citations": [], "warnings": [], "locked": False,
    }

#: 站内游览步行分钟（**不含**景点之间的接驳步行，接驳由 travel_minutes 单独计）。
#: 语义是「在这个景点里大概要走多久」，不是「这个景点有多累」。
#:
#: 为什么下调（多城批量导入后暴露）：原值 20/40/70 是按「一天只排 2-3 个阳朔点位」
#: 的早期场景定的。导入 494 条 A 级景区后，relaxed 节奏一天排 5 个点，
#: 按 40 分钟/点算就是 200 分钟，**必然超过 relaxed 的 120 分钟上限**，
#: 校验器直接判 WALK_CAP_EXCEEDED，行程全部 status=failed。
#: 实测：桂林 2 天，5 站/天，站内步行 225→315 分钟（调整后仍超限）。
#: 调成 10/25/45 后，5 个中等强度点位约 125 分钟，与「一天 5 个点」的现实相符。
_WALK_BY_INTENSITY = {1: 10, 2: 25, 3: 45}


def _walk_of(p: PoiInput) -> int:
    return 10 if p.category == "food" else _WALK_BY_INTENSITY.get(p.walk_intensity, 40)


def _leg_cost(mode: str, distance_m: float, heads: int, estimated: bool) -> float:
    """交通花费口径（与前端一致）：步行 0；transit 估算 10/人、实测 15/人；driving 按公里。"""
    if mode == "walking":
        return 0.0
    if mode == "transit":
        return (10.0 if estimated else 15.0) * heads
    return math.ceil((distance_m or 0.0) / 1000.0 * 2.5)


# ---------- 阶段 A：分日（地理聚类 + 每日容量） ----------

def split_days(req: SolveRequest, pois: list[PoiInput]) -> list[list[PoiInput]]:
    """把候选点位分配到各天。

    多城修正（多城批量导入后暴露的真实缺陷）
    ----------------------------------------
    原实现按「离出发地距离」排序后顺序填桶。单城时没问题，
    但多城时（如 destination=["桂林市","南宁市"]）**离出发地近的城市的点位会占满所有天**，
    另一个城市的点位一个都用不上（实测：3 天全排桂林，南宁 0 个）。

    修正：多城时按城市分组，天数按城市平均分配（余数给前面的城市），
    每个城市只在自己的天数里排自己的点位。这样跨城行程才有意义。

    单城（或候选里只有一个城市）时走原逻辑，行为不变。
    """
    cap = req.poi_cap_override or PARAMS.poi_cap.get(req.rhythm, 5)

    # ---- 多城分支：按城市分天数 ----
    city_groups: dict[str, list[PoiInput]] = {}
    for p in pois:
        city_groups.setdefault(getattr(p, "city", None) or "", []).append(p)
    # 只有真的出现 2 个及以上城市时才按城市分天（否则走原逻辑保持兼容）
    real_cities = [c for c in city_groups if c]
    if len(real_cities) >= 2 and req.days >= 2:
        # 天数分配：先给每个城市 1 天，剩下的按候选数量从多到少补。
        #
        # 城市顺序（2026-12-17 动线改造）：**优先按用户声明的 destination 顺序**。
        # 原实现按候选数量从多到少排，于是"桂林→阳朔→柳州"只是巧合——
        # 用户说"先去桂林再去柳州"，若柳州候选更多就会排成"柳州→桂林"，
        # 动线直接反过来。用户声明的顺序就是他想要的先后。
        declared: list[str] = []
        for city in (getattr(req, "destination_order", None) or []):
            if city in city_groups and city not in declared:
                declared.append(city)
        rest_cities = [c for c in sorted(real_cities, key=lambda c: -len(city_groups[c]))
                       if c not in declared]
        order = declared + rest_cities
        alloc: dict[str, int] = {c: 1 for c in order}
        remaining = req.days - len(order)
        i = 0
        while remaining > 0:
            alloc[order[i % len(order)]] += 1
            remaining -= 1
            i += 1

        city_buckets_all: list[list[PoiInput]] = []
        for city in order:
            group = city_groups[city]
            # 城内先把 food 与 scenic 分开：food 要保证每天各 1 个，不能被 scenic 挤掉
            city_foods = [p for p in group if p.category == "food"]
            city_rest = [p for p in group if p.category != "food"]
            if city_rest:
                anchor = city_rest[0]
                city_rest = sorted(city_rest, key=lambda p: haversine_m(anchor.lat, anchor.lng, p.lat, p.lng))
            need = alloc[city]
            # 每个城市内按天均分 scenic，再给 food 留 1 个位置。
            # 关键：per_day 必须按「cap - 1」算 scenic，否则 scenic 会把桶填满，
            # food 永远塞不进去（实测多城 0/3 天有餐）。
            scenic_cap = max(1, cap - 1) if city_foods else cap
            per_day = max(1, min(scenic_cap, (len(city_rest) + need - 1) // need)) if city_rest else 0
            city_buckets: list[list[PoiInput]] = []
            for d in range(need):
                city_buckets.append(city_rest[d * per_day:(d + 1) * per_day])
            for cb in city_buckets:
                if not city_foods:
                    break
                if any(p.category == "food" for p in cb):
                    continue
                if len(cb) < cap:
                    cb.append(city_foods.pop(0))
            city_buckets_all.extend(city_buckets)
        # 兜底：天数不足时补空桶，超出时截断
        while len(city_buckets_all) < req.days:
            city_buckets_all.append([])
        return city_buckets_all[:req.days]

    # ---- 单城：原逻辑 + 餐饮保障 ----
    locked = [p for p in pois if p.locked]
    rest = sorted((p for p in pois if not p.locked), key=lambda p: haversine_m(req.origin_lat, req.origin_lng, p.lat, p.lng))
    buckets: list[list[PoiInput]] = []
    # 锁定项先安置：就近放入已有桶，否则新桶
    for p in locked:
        placed = False
        for bucket in buckets:
            if len(bucket) < cap:
                bucket.append(p)
                placed = True
                break
        if not placed:
            buckets.append([p])
    while len(buckets) < req.days:
        buckets.append([])

    # 餐饮保障：每天先放 1 个最近的 food（若有）。
    # 不先放的话，按距离排序的 scenic 会把 cap 占满，food 永远挤不进去，
    # 校验器的 MEAL_UNCOVERED 就消不掉（实测：导入 101 家餐厅后仍 0 天有餐）。
    foods = [p for p in rest if p.category == "food"]
    non_food = [p for p in rest if p.category != "food"]
    for bucket in buckets:
        if not foods:
            break
        if any(p.category == "food" for p in bucket):
            continue
        if len(bucket) < cap:
            bucket.append(foods.pop(0))

    for p in non_food:
        placed = False
        for bucket in buckets:
            if len(bucket) < cap:
                bucket.append(p)
                placed = True
                break
        if not placed:
            break  # 超容量：交给 drop_penalty 或报不可行
    # 多出来的 food 不硬塞（每天最多 1 个），交给 disjunction 丢弃
    return buckets[:req.days]


# ---------- 阶段 B：单日 OR-Tools Routing（§8.4 伪码） ----------

def _route_one_day(req: SolveRequest, subset: list[PoiInput], day_index: int, walk_cap: int,
                   anchor: DayAnchor | None = None) -> tuple[list[PoiInput] | None, list[int], bool]:
    """返回 (有序子集或 None, dropped_ids, hit_timeout)。无解时 None。

    ``anchor`` 给出当日起止锚点（闭环/过渡日两端）。为空时退化为旧行为：
    起点=origin、终点成本 0（"一条射线"）。给了 anchor 之后，末站→终点锚点
    的返程接驳会真实计入时间维，线路因此形成闭环。
    """
    dropped: list[int] = []
    # 窗口预检：出发时间晚于「停止入场 - 停留」时，该点在本日没有任何可行到达
    # 时刻，下面的 SetRange 会拿到空区间——OR-Tools 直接抛 CP Solver fail，
    # 整个生成就地中断（实测：出发时间 18:00 + 景区 16:30 停止入场）。
    # 处理：普通点剔除进 dropped；**锁定点当日不可行** → 返回 None → 上层
    # 按 day_infeasible 走 NO_FIT 冲突方案，如实告知「锁定点排不进这一天」，
    # 让用户选择放宽时间或解锁，而不是一场空的中断。
    start_min = to_min(req.start_time)
    # 当日可用跨度：扣掉午/晚餐预留，避免求解器把饭点也算成可排景点的时间
    # （最终时刻由 _build_plan 显式插入用餐块，两边口径必须一致）。
    day_span = max(60, to_min(PARAMS.day_end) - start_min - _meal_overhead_minutes(start_min))
    kept: list[PoiInput] = []
    for p in subset:
        arrive_upper = p.entry_cutoff_min - p.stay_minutes
        if arrive_upper < p.open_min:
            arrive_upper = p.entry_cutoff_min
        if arrive_upper < start_min or p.open_min >= start_min + day_span:
            if p.locked:
                return None, dropped, False
            dropped.append(p.id)
            continue
        kept.append(p)
    subset = kept
    n = len(subset) + 2

    def travel_cb(from_i: int, to_i: int) -> int:
        def poi_at(idx: int) -> PoiInput | None:
            return None if idx in (0, n - 1) else subset[idx - 1]
        a, b = poi_at(from_i), poi_at(to_i)
        # 起点弧（from_i = 0）：当日起点锚点 → 首站。
        # 原实现固定用 req.origin_*，于是**第 2 天起仍从最初的出发地出发**——
        # 昨晚明明住到了另一个城市，第二天却"瞬移"回原点（实测反馈"动线不合理"）。
        # 现在第 2 天起从"前一天落脚点"出发，行程才连贯。
        if a is None and b is not None:
            if anchor is not None and (anchor.start_lat or anchor.start_lng):
                minutes, _mode, _est = _anchor_leg(
                    req, lat=anchor.start_lat, lng=anchor.start_lng,
                    city=anchor.start_city or "",
                    to_lat=b.lat, to_lng=b.lng, to_city=getattr(b, "city", "") or "")
                return minutes + PARAMS.leg_buffer_min
            minutes, _mode, _est = travel_minutes(req, None, b)
            return minutes + PARAMS.leg_buffer_min
        # 终点弧（to_i = n-1）：末站 → 当日终点锚点的**返程接驳**。
        # 原实现直接返回 0，等于"行程在最后一个景点凭空结束"——用户看完还要自己
        # 回住处，报告里既没有这段路、也没给时间（实测反馈"线路不闭环"）。
        # 现在按锚点真实计算：单城时回到城区中心，过渡日时接驳到下一城。
        if b is None:
            if anchor is not None and a is not None:
                minutes, _mode, _est = _anchor_leg(
                    req, lat=a.lat, lng=a.lng, city=getattr(a, "city", "") or "",
                    to_lat=anchor.end_lat, to_lng=anchor.end_lng, to_city=anchor.end_city)
                return minutes + PARAMS.leg_buffer_min
            return 0
        minutes, _mode, _est = travel_minutes(req, a, b)
        # 交通缓冲计入时间维：路网时长是"车在动"，到站后找车位/等车/找入口还要时间。
        return minutes + PARAMS.leg_buffer_min

    def walk_cb(from_i: int, to_i: int) -> int:
        """单日步行总量约束的回调：**接驳步行 + 到达站点的站内步行**。

        为什么要把站内步行加进来（多城批量导入后暴露的真实缺陷）：
        原先这里只统计 `mode == "walking"` 的接驳段。但校验器
        （`validator/checker.py`）的日步行 = 站内步行（每站 walk_minutes）+ 步行接驳。
        两者口径不一致 → 求解器认为步行 0 分钟、约束形同虚设，
        而校验器算出 185~315 分钟、直接判 WALK_CAP_EXCEEDED，
        行程全部 status=failed（实测桂林 2 天，5 站/天）。

        现在把「到达 b 这一站的站内步行」计入本段，与校验器口径对齐。
        """
        def poi_at(idx: int) -> PoiInput | None:
            return None if idx in (0, n - 1) else subset[idx - 1]
        a, b = poi_at(from_i), poi_at(to_i)
        # FIX-20：同 travel_cb，终点弧的 b 为 None，没有步行成本。
        if b is None:
            return 0
        minutes, mode, _est = travel_minutes(req, a, b)
        leg_walk = minutes if mode == "walking" else 0
        # 站内步行计入本段（与校验器 day_walk 的口径一致）
        return leg_walk + _walk_of(b)

    hit_timeout = False
    if not HAS_ORTOOLS:
        # 无 ortools 时的确定性兜底：按时间窗贪心近邻（保持可运行，输出标注 optimal=False）
        order: list[PoiInput] = []
        cur_min = start_min
        remaining = sorted(subset, key=lambda p: p.open_min)
        total_walk = 0
        food_used = 0
        prev: PoiInput | None = None
        for p in remaining:
            # 每天最多 1 个餐饮点（与 OR-Tools 路径同口径）
            if p.category == "food" and food_used >= 1:
                dropped.append(p.id)
                continue
            if prev is None and anchor is not None and (anchor.start_lat or anchor.start_lng):
                # 与 travel_cb 同口径：首站从当日起点锚点出发（第 2 天起为前一日落脚点）
                t, m, _e = _anchor_leg(
                    req, lat=anchor.start_lat, lng=anchor.start_lng,
                    city=anchor.start_city or "",
                    to_lat=p.lat, to_lng=p.lng, to_city=getattr(p, "city", "") or "")
            else:
                t, m, _e = travel_minutes(req, prev, p)
            # 与 travel_cb 同口径：接驳时长 + 段间缓冲
            arrive = cur_min + t + PARAMS.leg_buffer_min
            if p.category == "food":
                # 餐饮点对齐餐窗：放不进午/晚窗的餐厅不如不排（排了也只是"12 点还在景区"）
                aligned = _food_arrive_in_meal_window(arrive, p)
                if aligned is None:
                    dropped.append(p.id)
                    continue
                arrive = aligned
            leave = _round_up30(arrive + p.stay_minutes)
            if leave > min(p.entry_cutoff_min, p.close_min) or arrive < p.open_min:
                dropped.append(p.id)
                continue
            # 不排到深夜：21:00 之后结束的站点不如不放（校验器也不覆盖夜间时段）
            if leave > to_min(PARAMS.day_end):
                dropped.append(p.id)
                continue
            # 与 walk_cb 同口径：接驳步行 + 站内步行都要计入日上限
            step_walk = (t if m == "walking" else 0) + _walk_of(p)
            if total_walk + step_walk > walk_cap:
                dropped.append(p.id)
                continue
            order.append(p)
            cur_min = leave
            total_walk += step_walk
            if p.category == "food":
                food_used += 1
            prev = p
        if len(order) > 0:
            return order, dropped, True
        return None, dropped, True

    mgr = pywrapcp.RoutingIndexManager(n, 1, [0], [n - 1])
    routing = pywrapcp.RoutingModel(mgr)

    transit_cb_index = routing.RegisterTransitCallback(travel_cb)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_cb_index)

    # 时间维：slack 600s，容量 = 当日跨度；POI 时间窗按 entry_cutoff 收口（§8.2）
    routing.AddDimension(transit_cb_index, 600, day_span, True, "Time")
    time_dim = routing.GetDimensionOrDie("Time")
    for i, poi in enumerate(subset, start=1):
        index = mgr.NodeToIndex(i)
        # 时间维约束的是**到达时刻**（CumulVar），但校验器判的是**离开时刻**
        # （arrive + stay ≤ entry_cutoff，见 validator/checker.py 的 WINDOW_VIOLATION）。
        # 原先只把到达约束到 entry_cutoff，于是「13:00 前必须入场」的点可以 12:43 到、
        # 14:00 走，离开时刻已经超过停止入场时段 → 校验器判违规（实测 poi_107 会展东博）。
        # 修正：到达上限收紧为 cutoff - stay，让「到达+停留」整体落在 cutoff 之内。
        arrive_upper = poi.entry_cutoff_min - poi.stay_minutes
        # 极端情况（stay 比整个开放时段还长）：退化为只约束到达，避免不可行
        if arrive_upper < poi.open_min:
            arrive_upper = poi.entry_cutoff_min
        time_dim.CumulVar(index).SetRange(
            poi.open_min - start_min, arrive_upper - start_min
        )
        if poi.category == "food":
            # 餐窗锚定：餐饮点的到达时刻必须落在午/晚餐窗内（与 _build_plan 的
            # _food_arrive_in_meal_window 同口径）。没有这条约束，餐厅会被排到
            # 任意时刻，出现"12:00-13:00 还在景区、没给用户吃饭时间"。
            # 注意必须先验证与当前域有交集：餐饮店营业时间若与餐窗完全不重叠，
            # SetValues 一个空交集会把域掏空、当日直接不可行——这种情况退回不约束。
            allowed: list[int] = []
            for w_open, w_close in PARAMS.meal_windows:
                # 同 _food_arrive_in_meal_window：字符串必须先转分钟
                w_open_min, w_close_min = to_min(w_open), to_min(w_close)
                lo = max(poi.open_min, w_open_min, start_min)
                hi = min(arrive_upper, w_close_min)
                if lo <= hi:
                    allowed.extend(range(lo - start_min, hi - start_min + 1))
            if allowed:
                time_dim.CumulVar(index).SetValues(allowed)

    walk_index = routing.RegisterTransitCallback(walk_cb)
    routing.AddDimensionWithVehicleCapacity(walk_index, 0, [walk_cap], True, "Walk")

    for i in range(1, n - 1):
        poi = subset[i - 1]
        if poi.id in req.locked_ids:
            continue  # 锁定项不进 disjunction（§8.2 强制访问）
        # 餐饮点提高丢弃惩罚：一天没有餐 = 校验器 MEAL_UNCOVERED = 行程停在 unverified。
        # 高惩罚让求解器宁可少排一个景区也要保住这一天的餐厅
        # （实测：默认惩罚下多城有 1/3 天丢餐）。
        penalty = int(1000 + poi.priority * 100)
        if poi.category == "food":
            penalty *= 10
        routing.AddDisjunction([mgr.NodeToIndex(i)], penalty)

    # 每天最多 1 个餐饮点：避免求解器把一天排成"一路吃"。
    # 做法：给每个 food 节点一个 0/1 的"是否访问"变量，求和 ≤ 1。
    food_nodes = [mgr.NodeToIndex(i) for i, p in enumerate(subset, start=1) if p.category == "food"]
    if len(food_nodes) > 1:
        solver = routing.solver()
        visited = [routing.ActiveVar(node) for node in food_nodes]
        solver.Add(solver.Sum(visited) <= 1)

    search = pywrapcp.DefaultRoutingSearchParameters()
    search.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    search.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    search.time_limit.FromSeconds(PARAMS.solve_timeout_s)

    solution = routing.SolveWithParameters(search)
    if solution is None:
        return None, dropped, hit_timeout

    # 提取路径
    index = routing.Start(0)
    ordered: list[PoiInput] = []
    while not routing.IsEnd(index):
        node = mgr.IndexToNode(index)
        if 0 < node < n - 1:
            ordered.append(subset[node - 1])
        index = solution.Value(routing.NextVar(index))
    return ordered, dropped, hit_timeout


# ---------- 阶段 C：全局复核（§8.2 唯一性 + 预算 + 锁定一致性） ----------

def _global_check(req: SolveRequest, daily: list[list[PoiInput]], dropped: list[int]) -> str:
    # 先 dedup 再校验（§8.2：跨天只出现一次，后处理去重）
    seen: set[int] = set()
    for bucket in daily:
        uniq: list[PoiInput] = []
        for p in bucket:
            if p.id not in seen:
                seen.add(p.id)
                uniq.append(p)
        bucket[:] = uniq
    missing_locked = [pid for pid in req.locked_ids if pid not in seen]
    if missing_locked:
        return f"locked_pois_missing:{missing_locked}"
    if req.budget_cny is not None and not req.relax_budget:
        total = sum(p.ticket_cny for bucket in daily for p in bucket)
        if total > req.budget_cny:
            return "budget_exceeded"
    return ""


def _build_plan(req: SolveRequest, daily: list[list[PoiInput]], start_day_iso: str,
                anchors: list[DayAnchor] | None = None) -> dict:
    from datetime import date as _date, timedelta as _timedelta
    base = _date.fromisoformat(start_day_iso)
    heads = req.party_adults + req.party_elders + req.party_children
    days_out: list[dict] = []
    total_cost = 0.0
    #: 因时间窗在顺序推算时不满足而被跳过的点位（供 solve() 并入 stats["dropped"]）
    _build_plan_dropped: list[int] = []
    for d_index, bucket in enumerate(daily, start=1):
        # 必去点排当天最前：顺序推算从起点出发，锁定点靠前几乎必然满足时间窗；
        # 混在后面的锁定点会因累计时间违反窗口被下面的检查**静默丢掉**——
        # 而 _global_check 检查的是丢掉之前的桶，挡不住（实测：芦笛景区
        # 被丢 → 校验器 LOCK_MISSING → 整份行程 failed）。
        # 代价是当天步行/车程可能略次优——换来「用户明确说必去就一定在」。
        stops_input = [p for p in bucket if p.locked] + [p for p in bucket if not p.locked]
        stops: list[dict] = []
        cur = to_min(req.start_time)
        walk_total = 0
        prev: PoiInput | None = None
        day_cost = 0.0
        covered_meals: set[str] = set()
        buffer = PARAMS.leg_buffer_min
        # 当日起点锚点（第 1 天=用户出发地；第 2 天起=前一天落脚点）。
        # 没有锚点时退回 origin，行为与改造前一致。
        anchor = anchors[d_index - 1] if anchors and d_index - 1 < len(anchors) else None
        if anchor is not None and (anchor.start_lat or anchor.start_lng):
            day_start_name, day_start_lat, day_start_lng = (
                anchor.start_name, anchor.start_lat, anchor.start_lng)
            day_start_city = anchor.start_city
        else:
            day_start_name, day_start_lat, day_start_lng = (
                req.origin_name, req.origin_lat, req.origin_lng)
            day_start_city = getattr(req, "origin_city", "") or ""
        for p in stops_input:
            if prev is None:
                # 首站：从当日起点锚点出发（第 2 天起为前一天落脚点，不再瞬移回原点）
                t, mode, estimated = _anchor_leg(
                    req, lat=day_start_lat, lng=day_start_lng, city=day_start_city,
                    to_lat=p.lat, to_lng=p.lng, to_city=getattr(p, "city", "") or "")
            else:
                t, mode, estimated = travel_minutes(req, prev, p)
            la_lat, la_lng = ((day_start_lat, day_start_lng) if prev is None
                              else (prev.lat, prev.lng))
            distance_m = haversine_m(la_lat, la_lng, p.lat, p.lng)
            # 用餐预留：这一段行程会跨进午/晚餐窗时，先把这顿饭的时间留出来。
            # 只有真实餐饮点（category=food）才算覆盖，避免出现「餐厅 + 用餐块」两顿饭。
            # 先算可行性、通过后再落实用餐块：否则后续站点被时间窗丢弃时，
            # 会留下一个孤零零的「晚餐占位」挂在当天最后（实测 Day2 15:41 出现晚餐）。
            due = None if p.category == "food" else _meal_before(cur, covered_meals)
            cursor = cur if due is None else due[1] + due[2]
            arrive = cursor + t + buffer
            wait = 0
            if p.category == "food":
                # 餐窗对齐（与求解器约束同口径）：宁可早到店休息，也不把午饭排到 15:00。
                # 放不进任何餐窗就丢弃该点（不计入 stops），与时间窗违规同一条路径。
                aligned = _food_arrive_in_meal_window(arrive, p)
                if aligned is None:
                    _build_plan_dropped.append(p.id)
                    continue
                # 对齐带来的等待必须单独记时，否则校验器的链路重算会对不上
                wait = max(0, aligned - arrive)
                arrive = aligned
            leave = _round_up30(arrive + p.stay_minutes)
            # 时间窗兜底：本函数按顺序重新推算时刻（不读求解器的 CumulVar），
            # 因此必须自己再判一次时间窗。
            #
            # **到达早于开放 → 等待到开放，而不是丢弃**（2026-12-19 修复）：
            # 求解器（OR-Tools 时间窗）允许"早到等开门"，这是现实里最常见的情形
            # （08:30 出发、08:52 到景区、09:00 开门）。原先这里把 `arrive < open_min`
            # 直接判违规丢站，导致**整个白天全被丢光**（实测：6 站全丢、行程 0 站、
            # 表现为 add_poi 永远 NO_FIT）。
            # 等待时间记入 `wait`，校验器的链路重算会把它算进去。
            if arrive < p.open_min:
                wait += p.open_min - arrive
                arrive = p.open_min
                leave = _round_up30(arrive + p.stay_minutes)
            if leave > min(p.entry_cutoff_min, p.close_min):
                # 真的排不进（离开时刻超过停止入场）→ 丢弃并如实记录
                _build_plan_dropped.append(p.id)
                continue
            # 不排到深夜：21:00 之后结束的站点不如不放（第二天还有行程）
            if leave > to_min(PARAMS.day_end):
                _build_plan_dropped.append(p.id)
                continue
            # 可行性确认后再落实用餐块与本站点，避免孤儿用餐占位
            if due is not None:
                key, at, minutes = due
                stops.append(_meal_stop(
                    len(stops) + 1, key, at, minutes, at - cur,
                    prev.name_zh if prev is not None else day_start_name,
                ))
                covered_meals.add(key)
            seq = len(stops) + 1
            walk_total += t if mode == "walking" else 0
            walk_total += _walk_of(p)
            day_cost += p.ticket_cny + _leg_cost(mode, distance_m, heads, estimated)
            stops.append({
                "seq": seq, "poi_id": p.id, "name_zh": p.name_zh, "name_vi": p.name_vi,
                "name_en": p.name_en, "name_th": p.name_th, "address_zh": p.address_zh,
                # 城市：跨城冲突判定（services/itinerary.py::cross_city_options）与
                # 前端「今天在哪个城市」都要用。此前只在 PoiInput 上有、没写进 plan。
                "city": getattr(p, "city", "") or "",
                # 主题与预约标记：供 `poi_type_repeated` / `advance_booking_missing` 规则使用
                "theme": getattr(p, "theme", "") or "",
                "advance_booking": bool(getattr(p, "advance_booking", False)),
                "category": p.category, "arrive": to_hhmm(arrive), "leave": to_hhmm(leave),
                "stay_minutes": p.stay_minutes, "walk_minutes": _walk_of(p),
                "travel": {"mode": mode, "minutes": t, "distance_m": int(distance_m),
                           "from": "origin" if prev is None else f"poi_{prev.id}",
                           "from_zh": day_start_name if prev is None else prev.name_zh,
                           "to_zh": p.name_zh, "estimated": estimated,
                           "buffer_minutes": buffer, "wait_minutes": wait},
                "ticket_cny": p.ticket_cny, "ticket_note": None, "ticket_known": p.ticket_known,
                "citations": [], "warnings": [], "locked": p.locked,
            })
            if p.category == "food":
                key = _meal_key_at(arrive)
                if key is not None:
                    covered_meals.add(key)
            # 本站结束后正好到饭点 → 把用餐补在下一段之前（不是插在本站之前）
            if p.category != "food":
                post = _meal_after(leave, covered_meals)
                if post is not None:
                    key, at, minutes = post
                    stops.append(_meal_stop(len(stops) + 1, key, at, minutes,
                                            at - leave, p.name_zh))
                    covered_meals.add(key)
                    cur = at + minutes
                    continue
            cur = leave
            prev = p

        # ---- 返程段：末站 → 当日终点锚点（闭环的可见证据）----
        # 这一段就是"从哪开始就到哪结束"的收尾：单城回到落脚城区，
        # 过渡日直接接驳到下一城（如"阳朔玩完搭车去柳州"）。
        # 没有它，报告里最后一项永远停在某个景点，用户不知道还要怎么回去。
        return_leg: dict | None = None
        if anchor is not None and stops and (anchor.end_lat or anchor.end_lng):
            last_stop_poi = prev
            if last_stop_poi is not None:
                r_min, r_mode, r_est = _anchor_leg(
                    req, lat=last_stop_poi.lat, lng=last_stop_poi.lng,
                    city=getattr(last_stop_poi, "city", "") or "",
                    to_lat=anchor.end_lat, to_lng=anchor.end_lng, to_city=anchor.end_city)
                r_dist = haversine_m(last_stop_poi.lat, last_stop_poi.lng,
                                     anchor.end_lat, anchor.end_lng)
                r_arrive = cur + r_min + buffer
                cur = r_arrive
                walk_total += r_min if r_mode == "walking" else 0
                day_cost += _leg_cost(r_mode, r_dist, heads, r_est)
                return_leg = {
                    "mode": r_mode, "minutes": r_min, "distance_m": int(r_dist),
                    "from_zh": last_stop_poi.name_zh, "to_zh": anchor.end_name,
                    "arrive": to_hhmm(r_arrive), "estimated": r_est,
                    "buffer_minutes": buffer,
                }
        total_cost += day_cost
        days_out.append({
            "day_index": d_index, "date": (base + _timedelta(days=d_index - 1)).isoformat(),
            "start_time": req.start_time, "end_time": to_hhmm(cur), "walk_minutes": walk_total,
            "cost_cny": day_cost, "stops": stops,
            # 闭环信息（前端/解释文本据此渲染"当日动线"与"返程"）
            "day_start": day_start_name,
            "day_end": anchor.end_name if anchor is not None else "",
            "loop": bool(anchor is not None and anchor.is_loop),
            "transition": bool(anchor is not None and anchor.is_transition),
            "return_leg": return_leg,
        })
    return {"days": days_out, "_dropped": _build_plan_dropped}


def solve(req: SolveRequest, pois: list[PoiInput]) -> SolveOutcome:
    started = time.monotonic()
    # 跨城接驳表：从 req.rail_minutes 载入进程内缓存（求解器在进程池里无 DB 访问，
    # 所以数据必须随 payload 传进来）。key 形如 "桂林市->南宁市"。
    if req.rail_minutes:
        parsed: dict[tuple[str, str], int] = {}
        for k, v in req.rail_minutes.items():
            if "->" not in k:
                continue
            a_city, b_city = k.split("->", 1)
            try:
                parsed[(a_city, b_city)] = int(v)
            except (TypeError, ValueError):
                continue
        set_rail_minutes(parsed)
    else:
        set_rail_minutes({})
    # FIX-20：显式标注。原先 mypy 把 "dropped"/"relaxations" 的值推断成 object，
    # 导致后面 stats["dropped"].append(...) / stats["relaxations"].append(...) 报
    # 3 个 attr-defined 错误——那是标注缺失，不是 SQLAlchemy 噪声。
    stats: dict[str, Any] = {"feasible": False, "optimal": False, "solve_ms": 0,
                             "dropped": [], "relaxations": []}

    if not req.locked_ids and not pois:
        return SolveOutcome(False, "no_candidate_pois", {}, stats)

    # 餐饮参与排程（修复 MEAL_UNCOVERED 永远消不掉的根因）
    # ------------------------------------------------------------------
    # 原实现无条件排除 food：`[p for p in pois if p.category != "food" or p.locked]`。
    # 那是早期「数据库里没有任何餐饮 POI」时的占位逻辑。现在已导入 101 家
    # 评分 ≥4.5 的餐厅（scripts/import_food_pois.py），若继续排除，
    # 校验器的 MEAL_UNCOVERED 永远触发，行程状态永远停在 unverified。
    #
    # 现在的口径：food 与 scenic 一起进候选，但**每天最多 1 个餐饮点**
    # （`_route_one_day` 里限制），避免求解器把行程排成"一路吃"。
    candidates = list(pois)
    day_cap = req.poi_cap_override or PARAMS.poi_cap.get(req.rhythm, 5)
    if len(candidates) > req.days * day_cap:
        stats["relaxations"].append("candidates_trimmed_by_capacity")
    if req.relax_budget:
        stats["relaxations"].append("budget")
    if req.relax_walk:
        stats["relaxations"].append("stamina")

    walk_cap = PARAMS.walk_cap.get(req.rhythm, 120)
    if req.relax_walk:
        walk_cap = 100_000  # 放宽体力：等价于改打车，步行上限不再约束

    buckets = split_days(req, candidates)
    daily: list[list[PoiInput]] = []
    dropped: list[int] = []
    # 闭环锚点：先按分日结果算出每天的起止锚点，再逐日排程。
    # 必须"先分桶再算锚点"——锚点依赖每天最后一个景点所在城市（当天玩到哪落脚在哪）。
    anchors = day_anchors(req, buckets) if req.close_loop else []
    for d_index, subset in enumerate(buckets, start=1):
        if not subset:
            daily.append([])
            continue
        anchor = anchors[d_index - 1] if d_index - 1 < len(anchors) else None
        ordered, day_dropped, _timeout = _route_one_day(req, subset, d_index, walk_cap, anchor)
        dropped.extend(day_dropped)
        if ordered is None:
            return SolveOutcome(False, f"day_{d_index}_infeasible", {}, {**stats, "solve_ms": int((time.monotonic() - started) * 1000), "dropped": dropped})
        daily.append(ordered)

    reason = _global_check(req, daily, dropped)
    if reason:
        return SolveOutcome(False, reason, {}, {**stats, "solve_ms": int((time.monotonic() - started) * 1000), "dropped": dropped})

    # 顺序可能被求解器调整（末站未必是原分桶的最后一个），按**实际顺序**重算锚点。
    final_anchors = day_anchors(req, daily) if req.close_loop else []
    plan = _build_plan(req, daily, req.start_date, anchors=final_anchors)
    # 顺序推算阶段因时间窗被跳过的点位，并入 dropped（对外可见，不静默丢弃）
    plan_dropped = plan.pop("_dropped", []) or []
    if plan_dropped:
        dropped.extend(plan_dropped)
    stats.update({"feasible": True, "optimal": not dropped, "solve_ms": int((time.monotonic() - started) * 1000), "dropped": dropped})
    return SolveOutcome(True, "", plan, stats)
