"""多城 / 住宿 / 餐饮槽位回归。

覆盖：
1. `SlotsIn` 新字段默认值不破坏既有契约
2. `load_candidates` 按城市过滤（含 city 为 NULL 的旧数据兼容）
3. 追问链路：destination / lodging_area / meal_pref 各问一次、可跳过
4. 住宿推荐只给公开评分 ≥4.5、每城前 5、不含价格与预订入口
5. 铁路接驳表结构（transfer 类事实）
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import slot_policy  # noqa: E402
from app.agent.fsm import AgentFSM  # noqa: E402
from app.schemas.slots import SlotsIn  # noqa: E402

ORIGIN = {"name": "桂林", "name_zh": "桂林", "lat": 25.27, "lng": 110.29, "poi_id": 1}


class _Conv:
    def __init__(self, slots=None):
        self.id = 1
        self.user_id = None
        self.guest_id = "g"
        self.title = "x"
        self.ask_round = 0
        self.slots = slots or {"locale": "zh-CN"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


def _complete_slots(**over):
    base = {
        "locale": "zh-CN", "origin": ORIGIN, "days": 2,
        "party": {"adults": 2, "elders": 0, "children": 0},
        "start_date": "2026-12-12", "start_time": "09:00",
        "_confirmed": ["origin", "days", "party", "start_date", "start_time"],
        "_assumed": [],
    }
    base.update(over)
    return base


# ---------------- 1. SlotsIn 新字段 ----------------


def test_new_slot_fields_have_safe_defaults() -> None:
    """新字段必须全部可选、有默认值——旧客户端不传也要能跑。"""
    s = SlotsIn()
    assert s.destination == []
    assert s.max_cities == 1
    assert s.lodging_area is None
    assert s.meal_pref == []


def test_max_cities_is_bounded() -> None:
    """max_cities 限制在 1-3，避免一次排太多城市拖垮求解。"""
    with pytest.raises(Exception):
        SlotsIn(max_cities=0)
    with pytest.raises(Exception):
        SlotsIn(max_cities=4)
    assert SlotsIn(max_cities=3).max_cities == 3


def test_city_choices_cover_14_cities() -> None:
    """14 城与前端 scenic/*.json 对齐，且不重复。"""
    names = [cn for _code, cn in slot_policy.CITY_CHOICES]
    assert len(names) == 14
    assert len(set(names)) == 14
    assert "桂林市" in names and "南宁市" in names


# ---------------- 2. 候选集按城市过滤 ----------------


def test_load_active_pois_filters_by_city() -> None:
    """按城市过滤时，只返回该城市 + city 为 NULL 的旧数据（向后兼容）。"""
    from app.facts.ledger import load_active_pois

    class _Q:
        def __init__(self, rows):
            self._rows = rows
            self.filters = []

        def filter(self, *criteria):
            self.filters.extend(criteria)
            return self

        def order_by(self, *_a):
            return self

        def all(self):
            return self._rows

    class _DB:
        def __init__(self, rows):
            self._q = _Q(rows)

        def query(self, _model):
            return self._q

    rows = [object()]
    db = _DB(rows)
    out = load_active_pois(db, categories={"scenic"}, cities=["桂林市"])
    assert out == rows
    # 生成了 OR 条件（city IN (...) OR city IS NULL）
    assert len(db._q.filters) == 3  # status + category + city(OR)


def test_load_candidates_without_cities_keeps_old_behaviour() -> None:
    """不传 cities 时不加城市条件（单城/兼容路径）。"""
    import inspect

    from app.facts import ledger

    src = inspect.getsource(ledger.load_candidates)
    assert "cities: list[str] | None = None" in src
    assert "cities=cities" in src


def test_window_from_poi_reads_open_windows() -> None:
    """`Poi.open_windows` 能转成求解器要的 Window（多城批量导入的营业时间走这条）。

    这是多城功能能否可用的**关键接线**：高德营业时间存在 `Poi.open_windows` 上，
    而 `poi_window` 只认 fact_records。不接这一段，688 条导入的景区全部进不了候选集
    （实测：494 条 active、候选 0 条）。
    """
    from app.facts import ledger

    class _P:
        open_windows = {"open_min": 480, "close_min": 1080, "entry_cutoff_min": 1020}

    w = ledger.window_from_poi(_P())
    assert w is not None
    assert w.open == 480
    assert w.close == 1080
    assert w.entry_cutoff == 1020
    # 高德数据不是官方公示 → reference 级别
    assert w.grade == "reference"


def test_window_from_poi_returns_none_on_bad_data() -> None:
    """缺失/非法 open_windows 返回 None，不猜时间。"""
    from app.facts import ledger

    class _Empty:
        open_windows = None

    class _Bad:
        open_windows = {"open_min": 1080, "close_min": 480}  # 倒挂

    class _MissingKey:
        open_windows = {"open_min": 480}

    assert ledger.window_from_poi(_Empty()) is None
    assert ledger.window_from_poi(_Bad()) is None
    assert ledger.window_from_poi(_MissingKey()) is None


def test_load_candidates_falls_back_to_poi_windows() -> None:
    """load_candidates 在 fact 无 hours 时回退到 Poi.open_windows。"""
    import inspect

    from app.facts import ledger

    src = inspect.getsource(ledger.load_candidates)
    assert "window_from_poi(p)" in src, "缺 fact 时必须回退到 Poi.open_windows"


# ---------------- 3. 追问链路 ----------------


def test_askable_extra_order_is_time_first() -> None:
    """附加追问顺序：时间优先（影响排程最大），其余为偏好。"""
    assert slot_policy.ASKABLE_EXTRA[0] == "start_time"
    assert set(slot_policy.ASKABLE_EXTRA) == {
        "start_time", "destination", "lodging_area", "meal_pref",
    }


def test_missing_slots_asks_one_extra_at_a_time() -> None:
    """附加项一轮只问一个，不把 4 个问题同时抛给用户。"""
    slots = SlotsIn(**{k: v for k, v in _complete_slots().items() if not k.startswith("_")})
    out = slot_policy.missing_slots(slots, {"origin", "days", "party", "start_date", "start_time"})
    assert out == ["destination"], f"应只问第一个未提供的附加项，实际 {out}"


def test_destination_provided_skips_ask() -> None:
    """已经给了目的地就不再问。"""
    slots = SlotsIn(**{k: v for k, v in _complete_slots().items() if not k.startswith("_")},
                    destination=["桂林市"])
    out = slot_policy.missing_slots(
        slots, {"origin", "days", "party", "start_date", "start_time"}
    )
    assert "destination" not in out


def test_extra_not_blocking_when_include_extra_false() -> None:
    """求解前的最后闸门：附加项未提供不算阻塞。"""
    slots = SlotsIn(**{k: v for k, v in _complete_slots().items() if not k.startswith("_")})
    out = slot_policy.missing_slots(
        slots, {"origin", "days", "party", "start_date", "start_time"},
        include_extra=False,
    )
    assert out == []


@pytest.mark.asyncio
async def test_fsm_asks_destination_after_time(monkeypatch) -> None:
    """时间答完后，下一个追问是目的地。"""
    async def _no_llm(text, base, locale):  # noqa: ANN001
        return None

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)

    fsm = AgentFSM(None, _Conv(_complete_slots()), anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "就这些"})]
    asks = [e for e in events if e["event"] == "ask"]
    assert asks and asks[0]["data"]["slot"] == "destination"
    # 追问不再给选项（用户要求"直接问"）；问句 key 仍要在
    assert asks[0]["data"]["options"] == []
    assert asks[0]["data"]["question_key"] == "ask.destination"


@pytest.mark.asyncio
async def test_fsm_destination_choice_writes_cities_and_max_cities() -> None:
    """选了城市 → 写入 destination，max_cities 跟随数量。"""
    conv = _Conv(_complete_slots())
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    [ev async for ev in fsm.run({"choice": {"slot": "destination", "value": ["桂林市"]}})]
    assert conv.slots["destination"] == ["桂林市"]
    assert conv.slots["max_cities"] == 1


@pytest.mark.asyncio
async def test_fsm_rejects_unknown_city() -> None:
    """非白名单城市 → VALIDATION_ERROR，不静默接受。"""
    fsm = AgentFSM(None, _Conv(_complete_slots()), anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run(
        {"choice": {"slot": "destination", "value": ["火星市"]}}
    )]
    assert events[0]["event"] == "error"
    assert events[0]["data"]["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_fsm_meal_pref_accepts_only_whitelist() -> None:
    """用餐偏好只接受 MEAL_PREFS 里的值。"""
    conv = _Conv(_complete_slots())
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    [ev async for ev in fsm.run({"choice": {"slot": "meal_pref", "value": ["local"]}})]
    assert conv.slots["meal_pref"] == ["local"]

    fsm2 = AgentFSM(None, _Conv(_complete_slots()), anon=False, user_id=None, guest_id="g")
    bad = [ev async for ev in fsm2.run(
        {"choice": {"slot": "meal_pref", "value": ["想吃米其林"]}}
    )]
    assert bad[0]["event"] == "error"


@pytest.mark.asyncio
async def test_fsm_lodging_area_choice() -> None:
    """住宿区域选择写入槽位。"""
    conv = _Conv(_complete_slots())
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    [ev async for ev in fsm.run({"choice": {"slot": "lodging_area", "value": "阳朔县"}})]
    assert conv.slots["lodging_area"] == "阳朔县"


# ---------------- 4. 住宿推荐 ----------------


def test_lodging_boundary_no_booking() -> None:
    """推荐结果**不含**价格与预订入口（项目定位：信息层，不做交易）。"""
    from app.services import lodging

    item = lodging.Lodging(name="测试酒店", area="阳朔县", rating=4.8, address="某路 1 号")
    assert item.bookable is False
    # 数据类里没有价格/链接字段
    fields = set(item.__dataclass_fields__)
    assert "price" not in fields
    assert "booking_url" not in fields


def test_lodging_min_rating_is_45() -> None:
    """只推荐公开评分 ≥ 4.5 的住宿（用户确认的口径）。"""
    from app.services import lodging

    assert lodging.MIN_RATING == 4.5
    assert lodging.TOP_N == 5


def test_lodging_summarize_without_key_reports_reason(monkeypatch) -> None:
    """没有 AMAP_KEY 时返回明确原因，不编造酒店。"""
    from app.services import lodging

    # key 现在优先读项目配置（.env.local），所以要把两处都清掉才算"未配置"
    monkeypatch.delenv("AMAP_KEY", raising=False)
    monkeypatch.setattr(
        lodging, "_amap_key", lambda: ""
    )
    out = lodging.summarize("桂林市")
    assert out["items"] == []
    assert out["unavailable_reason"] == "AMAP_KEY_NOT_CONFIGURED"


def test_lodging_filters_below_min_rating(monkeypatch) -> None:
    """低于 4.5 的结果被过滤掉。"""
    from app.services import lodging

    class _Resp:
        def json(self):
            return {
                "status": "1",
                "pois": [
                    {"name": "高分酒店", "biz_ext": {"rating": "4.8"}, "adname": "阳朔县",
                     "address": "A", "id": "1"},
                    {"name": "低分酒店", "biz_ext": {"rating": "3.9"}, "adname": "阳朔县",
                     "address": "B", "id": "2"},
                    {"name": "无评分", "biz_ext": {}, "adname": "阳朔县", "address": "C", "id": "3"},
                ],
            }

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def get(self, *_a, **_kw):
            return _Resp()

    monkeypatch.setenv("AMAP_KEY", "fake")
    monkeypatch.setattr(lodging.httpx, "Client", lambda **_kw: _Client())
    items = lodging.recommend("桂林市", "阳朔县")
    assert [x.name for x in items] == ["高分酒店"]


def test_lodging_caps_at_top_n(monkeypatch) -> None:
    """每城最多 5 家。"""
    from app.services import lodging

    class _Resp:
        def json(self):
            return {
                "status": "1",
                "pois": [
                    {"name": f"酒店{i}", "biz_ext": {"rating": "4.9"}, "adname": "X",
                     "address": "A", "id": str(i)}
                    for i in range(12)
                ],
            }

    class _Client:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def get(self, *_a, **_kw):
            return _Resp()

    monkeypatch.setenv("AMAP_KEY", "fake")
    monkeypatch.setattr(lodging.httpx, "Client", lambda **_kw: _Client())
    assert len(lodging.recommend("桂林市")) == 5


# ---------------- 5. 铁路接驳表 ----------------


def test_transfer_table_shape() -> None:
    """接驳表：每条有分钟数、发车时段、来源可追溯。"""
    import importlib.util
    import pathlib

    path = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "import_transfers.py"
    spec = importlib.util.spec_from_file_location("import_transfers", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert len(mod.TRANSFERS) >= 20, "应覆盖主要城市对"
    for (a, b), (minutes, window, note) in mod.TRANSFERS.items():
        assert 10 <= minutes <= 600, f"{a}-{b} 时长不合理: {minutes}"
        assert a.endswith("市") and b.endswith("市")
        assert "-" in window and note
    assert mod.SOURCE_URL.startswith("https://kyfw.12306.cn"), "来源必须是 12306"


def test_transfer_table_has_guilin_nanning() -> None:
    """核心城市对必须存在（多城排程的最小闭环）。"""
    import importlib.util
    import pathlib

    path = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "import_transfers.py"
    spec = importlib.util.spec_from_file_location("import_transfers", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert ("南宁市", "桂林市") in mod.TRANSFERS
    minutes = mod.TRANSFERS[("南宁市", "桂林市")][0]
    assert 100 <= minutes <= 180, f"南宁-桂林高铁应约 2 小时，实际 {minutes}"
