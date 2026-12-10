"""餐饮排程与真实路网的回归（本轮修复的 4 个缺陷）。

1. 餐饮 POI 不进候选：`solve()` 无条件排除 food，导致 MEAL_UNCOVERED 永远消不掉。
2. 餐饮被 scenic 挤出分桶：per_day 按 cap 切 scenic，food 塞不进去（多城 0/3 天有餐）。
3. 餐窗口径过严：行程 15:00 结束却要求覆盖 17:30-19:30 晚餐窗。
4. 真实路网未接入：所有腿都是估算 → unverified_segments 非空 → 状态永远 unverified。
   接入后又暴露矩阵 O(n²) 问题（170 候选 ≈ 1.4 万条腿 × 0.52s）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import importlib.util  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from app.integrations import amap  # noqa: E402
from app.schemas.slots import SlotsIn  # noqa: E402
from app.solver.model import PoiInput, SolveRequest, split_days  # noqa: E402

ORIGIN = {"name": "桂林北站", "name_zh": "桂林北站", "lat": 25.329, "lng": 110.302, "poi_id": None}


def _req(**over) -> SolveRequest:
    base = dict(
        days=2, start_date="2026-12-12", start_time="09:00", rhythm="relaxed",
        budget_cny=None, origin_name="桂林北站", origin_lat=25.329, origin_lng=110.302,
        origin_city="桂林市", party_adults=2, party_elders=0, party_children=0,
        locked_ids=[], matrix={}, relax_budget=False, relax_walk=False,
    )
    base.update(over)
    return SolveRequest(**base)


def _poi(pid: int, city: str, *, category: str = "scenic", **over) -> PoiInput:
    base = dict(id=pid, name_zh=f"{city}-{pid}", lat=25.30 + pid * 0.001,
                lng=110.30 + pid * 0.001, city=city, category=category,
                open_min=540, close_min=1080, entry_cutoff_min=1020,
                stay_minutes=60, walk_intensity=2)
    base.update(over)
    return PoiInput(**base)


# ---------------- 1. 餐饮进候选 ----------------


def test_solver_no_longer_excludes_food() -> None:
    """`solve()` 不应无条件排除 food（那是"库里没有餐饮"时的占位逻辑）。

    检查的是**可执行代码**，不是注释——注释里会引用旧写法做说明。
    """
    import inspect

    from app.solver import model as m

    src = inspect.getsource(m.solve)
    # 去掉注释行后再判断，避免匹配到说明文字
    code_lines = [
        ln for ln in src.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    code = "\n".join(code_lines)
    assert 'p.category != "food" or p.locked' not in code, (
        "不应再有「排除所有非锁定 food」的可执行逻辑"
    )
    assert "candidates = list(pois)" in code, "候选应直接包含全部 POI（含餐饮）"


def test_split_days_puts_one_food_per_day_single_city() -> None:
    """单城：每天各分到 1 个餐饮点，不被 scenic 挤掉。"""
    req = _req(days=2)
    pois = [_poi(i, "桂林市") for i in range(1, 13)]
    pois += [_poi(100 + i, "桂林市", category="food") for i in range(1, 5)]
    buckets = split_days(req, pois)
    for i, b in enumerate(buckets, 1):
        foods = [p for p in b if p.category == "food"]
        assert len(foods) == 1, f"第 {i} 天应有 1 个餐饮点，实际 {len(foods)}"


def test_split_days_puts_one_food_per_day_multi_city() -> None:
    """多城：每个城市分到的每一天也要各有 1 个餐饮点。"""
    req = _req(days=3)
    pois = [_poi(i, "桂林市") for i in range(1, 9)]
    pois += [_poi(10 + i, "南宁市") for i in range(1, 9)]
    pois += [_poi(100 + i, "桂林市", category="food") for i in range(1, 4)]
    pois += [_poi(200 + i, "南宁市", category="food") for i in range(1, 4)]
    buckets = split_days(req, pois)
    assert len(buckets) == 3
    for i, b in enumerate(buckets, 1):
        if not b:
            continue
        foods = [p for p in b if p.category == "food"]
        assert len(foods) == 1, f"第 {i} 天应有 1 个餐饮点，实际 {len(foods)}"


def test_split_days_reserves_slot_for_food() -> None:
    """有 food 时，每天的 scenic 数量要让出 1 个位置（否则 food 塞不进去）。"""
    req = _req(days=1, rhythm="relaxed")  # cap = 5
    pois = [_poi(i, "桂林市") for i in range(1, 21)]
    pois += [_poi(100, "桂林市", category="food")]
    buckets = split_days(req, pois)
    day = buckets[0]
    assert len(day) <= 5
    assert any(p.category == "food" for p in day)


# ---------------- 2. 餐窗口径 ----------------


def test_meal_uncovered_only_when_window_in_scope() -> None:
    """行程没延伸到晚餐时段时，不应报 meal:17:30-19:30 未覆盖。"""
    from app.validator.checker import validate

    # 一天 09:00-15:00 结束，有午餐饮但没晚餐——晚餐窗根本不在规划范围内
    plan = {
        "days": [{
            "day_index": 1, "date": "2026-12-12", "start_time": "09:00", "end_time": "15:00",
            "walk_minutes": 50, "cost_cny": 100,
            "stops": [{
                "seq": 1, "poi_id": 1, "name_zh": "午餐店", "category": "food",
                "arrive": "12:00", "leave": "13:00", "stay_minutes": 60,
                "walk_minutes": 10, "travel": {"mode": "driving", "minutes": 10,
                                               "distance_m": 1000, "estimated": False},
                "ticket_cny": 0, "ticket_known": True, "citations": [], "warnings": [],
                "locked": False,
            }],
        }],
    }
    slots = {
        "days": 1, "party": {"adults": 2, "elders": 0, "children": 0},
        "rhythm": "relaxed", "budget_cny": None, "strength": None,
        "start_date": "2026-12-12", "start_time": "09:00",
    }
    windows = {1: {"open": 0, "close": 1439, "entry_cutoff": 1439,
                   "grade": "hard", "multi": False, "fact_ids": []}}
    report = validate(plan, slots, {}, windows)
    meal_codes = [w for w in report["warnings"] if w["code"] == "MEAL_UNCOVERED"]
    assert not meal_codes, f"行程未延伸到晚餐时段，不该报 MEAL_UNCOVERED: {meal_codes}"


def test_meal_uncovered_still_reported_when_in_scope() -> None:
    """行程确实覆盖了午餐时段但没有餐饮点 → 仍要报（不能把检查改没了）。"""
    from app.validator.checker import validate

    plan = {
        "days": [{
            "day_index": 1, "date": "2026-12-12", "start_time": "09:00", "end_time": "16:00",
            "walk_minutes": 50, "cost_cny": 100,
            "stops": [{
                "seq": 1, "poi_id": 1, "name_zh": "景区", "category": "scenic",
                "arrive": "11:00", "leave": "13:00", "stay_minutes": 120,
                "walk_minutes": 40, "travel": {"mode": "driving", "minutes": 10,
                                               "distance_m": 1000, "estimated": False},
                "ticket_cny": 50, "ticket_known": True, "citations": [], "warnings": [],
                "locked": False,
            }],
        }],
    }
    slots = {
        "days": 1, "party": {"adults": 2, "elders": 0, "children": 0},
        "rhythm": "relaxed", "budget_cny": None, "strength": None,
        "start_date": "2026-12-12", "start_time": "09:00",
    }
    windows = {1: {"open": 0, "close": 1439, "entry_cutoff": 1439,
                   "grade": "hard", "multi": False, "fact_ids": []}}
    report = validate(plan, slots, {}, windows)
    refs = [w["refs"] for w in report["warnings"] if w["code"] == "MEAL_UNCOVERED"]
    assert any("11:30-13:30" in str(r) for r in refs), "午餐时段被覆盖且无餐饮，应报"


# ---------------- 3. 真实路网 ----------------


def test_fetch_driving_leg_parses_response(monkeypatch) -> None:
    """能正确解析高德返回的 distance/duration，并标记 estimated=False。"""
    class _Resp:
        def json(self):
            return {"status": "1", "route": {"paths": [{"distance": "89859", "duration": "4409"}]}}

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def get(self, *_a, **_kw):
            return _Resp()

    monkeypatch.setattr(amap, "get_settings",
                        lambda: type("_S", (), {"amap_daily_budget": 800, "amap_key": "fake"})())
    monkeypatch.setattr(amap, "_quota_exceeded", lambda: False)
    monkeypatch.setattr(amap, "record_amap_call", lambda n=1: 0)
    monkeypatch.setattr("httpx.Client", lambda **_kw: _Client())

    leg = amap.fetch_driving_leg((110.302, 25.329), (110.496, 24.778))
    assert leg is not None
    assert leg.distance_m == 89859
    assert leg.minutes == 73          # 4409s ≈ 73min
    assert leg.estimated is False
    assert leg.provider == "amap"


def test_fetch_driving_leg_returns_none_on_bad_status(monkeypatch) -> None:
    """高德返回非 OK 时返回 None（调用方降级估算），不抛异常。"""
    class _Resp:
        def json(self):
            return {"status": "0", "info": "INVALID_USER_KEY"}

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def get(self, *_a, **_kw):
            return _Resp()

    monkeypatch.setattr(amap, "get_settings",
                        lambda: type("_S", (), {"amap_daily_budget": 800, "amap_key": "fake"})())
    monkeypatch.setattr(amap, "_quota_exceeded", lambda: False)
    monkeypatch.setattr("httpx.Client", lambda **_kw: _Client())
    assert amap.fetch_driving_leg((110.3, 25.3), (110.5, 24.8)) is None


def test_trim_for_matrix_limits_size() -> None:
    """候选裁剪：170 个候选要裁到可控规模（否则矩阵是上万条腿）。"""
    from app.facts.ledger import Candidate, Ticket
    from app.services.itinerary import _trim_for_matrix

    class _Win:
        open = 540
        close = 1080
        entry_cutoff = 1020
        grade = "reference"
        multi = False
        fact_ids: list[int] = []

    class _Poi:
        def __init__(self, i, category, rating):
            self.id = i
            self.category = category
            self.rating = rating
            self.lat = 25.3 + i * 0.001
            self.lng = 110.3 + i * 0.001

    cands = [Candidate(poi=_Poi(i, "scenic", 4.0), window=_Win(), ticket=Ticket(0.0, True))
             for i in range(1, 171)]
    slots = SlotsIn(days=2, origin=ORIGIN, party={"adults": 2, "elders": 0, "children": 0},
                    locale="zh-CN", start_date="2026-12-12", destination=["桂林市"])
    trimmed = _trim_for_matrix(cands, slots)
    # days(2) × cap(5) × factor(3) + days(2) = 32
    assert len(trimmed) == 32, f"应裁到 32 条，实际 {len(trimmed)}"
    assert len(trimmed) < len(cands)


def test_trim_for_matrix_keeps_locked_and_food() -> None:
    """锁定项必须保留；餐饮单独留名额（不被高分景区挤掉）。"""
    from app.facts.ledger import Candidate, Ticket
    from app.services.itinerary import _trim_for_matrix

    class _Win:
        open = 540
        close = 1080
        entry_cutoff = 1020
        grade = "reference"
        multi = False
        fact_ids: list[int] = []

    class _Poi:
        def __init__(self, i, category, rating):
            self.id = i
            self.category = category
            self.rating = rating
            self.lat = 25.3 + i * 0.001
            self.lng = 110.3 + i * 0.001

    # 200 个高分景区 + 5 个低分餐厅 + 1 个低分锁定项
    cands = [Candidate(poi=_Poi(i, "scenic", 4.9), window=_Win(), ticket=Ticket(0.0, True))
             for i in range(1, 201)]
    cands += [Candidate(poi=_Poi(900 + i, "food", 3.0), window=_Win(), ticket=Ticket(0.0, False))
              for i in range(1, 6)]
    locked_id = 999
    cands.append(Candidate(poi=_Poi(locked_id, "scenic", 2.0), window=_Win(), ticket=Ticket(0.0, False)))

    slots = SlotsIn(days=2, origin=ORIGIN, party={"adults": 2, "elders": 0, "children": 0},
                    locale="zh-CN", start_date="2026-12-12", destination=["桂林市"],
                    must_visit=[locked_id])
    trimmed = _trim_for_matrix(cands, slots)
    ids = {c.poi.id for c in trimmed}
    assert locked_id in ids, "锁定项必须保留"
    assert any(c.poi.category == "food" for c in trimmed), "餐饮必须保留名额"


def test_trim_for_matrix_noop_when_small() -> None:
    """候选本来就不多时不裁剪（保持原样）。"""
    from app.facts.ledger import Candidate, Ticket
    from app.services.itinerary import _trim_for_matrix

    class _Win:
        open = 540
        close = 1080
        entry_cutoff = 1020
        grade = "reference"
        multi = False
        fact_ids: list[int] = []

    class _Poi:
        def __init__(self, i):
            self.id = i
            self.category = "scenic"
            self.rating = 4.5
            self.lat = 25.3
            self.lng = 110.3

    cands = [Candidate(poi=_Poi(i), window=_Win(), ticket=Ticket(0.0, True)) for i in range(1, 6)]
    slots = SlotsIn(days=2, origin=ORIGIN, party={"adults": 2, "elders": 0, "children": 0},
                    locale="zh-CN", start_date="2026-12-12")
    assert len(_trim_for_matrix(cands, slots)) == 5


# ---------------- 4. 餐饮导入脚本 ----------------


def test_food_import_script_uses_min_rating_and_types() -> None:
    """餐饮导入脚本的口径：评分 ≥4.5、限定餐饮类、不编造。"""
    path = Path(__file__).resolve().parents[1] / "scripts" / "import_food_pois.py"
    spec = importlib.util.spec_from_file_location("import_food_pois", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.MIN_RATING == 4.5
    assert mod.FOOD_TYPES == "050000"
    assert len(mod.SEARCH_PLAN) >= 20, "应覆盖 14 城"
    cities = {c for c, _a, _k in mod.SEARCH_PLAN}
    assert len(cities) == 14, f"应覆盖 14 个城市，实际 {len(cities)}"


@pytest.mark.parametrize("raw,expect", [
    ("08:00-18:00", (480, 1080)),
    ("24小时营业", (0, 1439)),
    ("10:00-02:00", (600, 1560)),                       # 跨午夜（餐厅常见）
    ("11:00-23:00 10:00-14:00 17:00-22:00", (600, 1380)),  # 多时段取并集
    ("", None),
    ("全天", None),
])
def test_parse_open_time_handles_food_formats(raw, expect) -> None:
    """营业时间解析：跨午夜与多时段都要支持（餐饮大量是这种格式）。"""
    path = Path(__file__).resolve().parents[1] / "scripts" / "geocode_pois.py"
    spec = importlib.util.spec_from_file_location("geocode_pois", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.parse_open_time(raw) == expect


def test_split_days_respects_poi_cap_override() -> None:
    """局部重排放宽单日上限（实测：NO_FIT 后用户要求放宽，cap+2 再排）。

    relaxed 默认 cap=5：7 个点在默认上限下只排 5 个；override=7 时全排下。
    """
    req = _req(days=1)
    pois = [_poi(i, "桂林市") for i in range(1, 8)]
    buckets_default = split_days(req, pois)
    assert sum(len(b) for b in buckets_default) == 5, "默认 relaxed 上限 5"

    req_relaxed = _req(days=1, poi_cap_override=7)
    buckets_relaxed = split_days(req_relaxed, pois)
    assert sum(len(b) for b in buckets_relaxed) == 7, "override 后 7 个全进桶"
