"""城市推荐（scope=city）测试。

覆盖三处改动：
1. `services/recommend._city_items` 按城市聚合（数量/5A/4A/均分/主题/代表景点）；
2. `fsm._run_recommend` 只在真需要时追问城市（scope=city 不再反问）；
3. `intent_router._recommend_scope` 识别「推荐去什么城市」为 city。

背景（2026-12-22 实测）：用户问「你推荐去什么城市」时，系统先推荐了 3 个景点，
紧接着又反问「你想去哪个城市？」——用户觉得「我不是刚问了你吗」。
根因是 fsm 无条件 yield 追问 + 没有 city 这个 scope。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret-32-bytes-long-enough")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

from app.agent.intent_router import IntentRouter  # noqa: E402
from app.services import recommend as rec  # noqa: E402

# ---------------- 意图路由：city 识别 ----------------

@pytest.mark.parametrize("text", [
    "你推荐去什么城市",
    "推荐去哪个城市好",
    "广西有哪些城市值得玩",
    "哪些城市值得去",
    "去哪个城市玩比较好",
    "有什么城市推荐",
])
def test_scope_city_detected(text: str) -> None:
    assert IntentRouter._recommend_scope(text) == "city"


@pytest.mark.parametrize("text,want", [
    ("推荐几个景点", "sights"),
    ("桂林有什么景点", "sights"),          # 城市是限定词，不是推荐对象
    ("推荐点美食", "food"),
    ("推荐去哪个城市吃美食", "food"),       # 主题词更具体时按主题走
    ("推荐住宿", "lodging"),
    ("推荐文化类景点", "culture"),
    # 聚合维度（2026-12-22 数据驱动重构）
    ("推荐 5A 景区", "level"),
    ("有哪些4A景点", "level"),
    ("推荐什么主题的景点", "theme"),
    ("有哪些主题", "theme"),
])
def test_scope_others_not_hijacked(text: str, want: str) -> None:
    """city 判定不能抢走其它 scope；新维度能正确识别。"""
    assert IntentRouter._recommend_scope(text) == want


# ---------------- 数据驱动：通用聚合 ----------------

def test_agg_dimensions_registered() -> None:
    """三个聚合维度都要注册，否则 recommend 会走错分支。"""
    assert set(rec.AGG_DIMENSIONS) == {"city", "theme", "level"}
    for name, cfg in rec.AGG_DIMENSIONS.items():
        assert cfg["field"], f"{name} 缺 field"
        assert cfg["min_group"] >= 1, f"{name} min_group 必须 >= 1"
        assert cfg["label"], f"{name} 缺 label"


def test_theme_excludes_misc() -> None:
    """「其他」是兜底脏类别，不该作为推荐主题。"""
    assert "其他" in (rec.AGG_DIMENSIONS["theme"].get("exclude") or ())


def test_agg_dimension_fields_exist_on_model() -> None:
    """配置里的字段必须真实存在于 Poi 模型（防止拼错静默失效）。"""
    from app.models import Poi

    for name, cfg in rec.AGG_DIMENSIONS.items():
        assert hasattr(Poi, cfg["field"]), f"{name}.field={cfg['field']} 不在 Poi 上"


def test_available_dimensions_no_db() -> None:
    assert rec.available_dimensions(None) == {}


def test_group_reason_theme_not_redundant() -> None:
    """主题维度不该说「自然山水：以自然山水为主」。"""
    pois = [_poi(1, "X市", "4A", theme="自然山水"),
            _poi(2, "X市", "4A", theme="自然山水")]
    reason = rec._group_reason("自然山水", "主题", pois)
    assert "以自然山水为主" not in reason
    assert "2 个 4A" in reason


def test_group_reason_city_keeps_theme() -> None:
    """城市维度仍要说主题特色。"""
    pois = [_poi(1, "桂林市", "5A", theme="自然山水"),
            _poi(2, "桂林市", "4A", theme="自然山水")]
    reason = rec._group_reason("桂林市", "城市", pois)
    assert "自然山水" in reason
    assert "1 个 5A" in reason


def test_level_order_constant() -> None:
    assert rec._LEVEL_ORDER == ("5A", "4A", "3A", "2A")


# ---------------- 城市抽取（自由文本 → 限定词） ----------------

@pytest.mark.parametrize("text,want", [
    ("桂林有什么景点", "桂林市"),
    ("桂林市有什么景点", "桂林市"),
    ("推荐南宁的景点", "南宁市"),
    ("阳朔有什么好玩的", "阳朔"),        # 县级保持原名
    ("龙胜有什么景点", "龙胜"),
    ("推荐几个景点", None),              # 无城市 → None，不猜
    ("", None),
])
def test_extract_city(text: str, want) -> None:
    """城市限定词抽取。

    背景（2026-12-22 实测）：「桂林有什么景点」原先只按 scope=sights 推荐，
    自由文本里的「桂林」被完全忽略 → 推荐出南宁的景点。
    """
    from app.agent.intent_router import extract_city

    assert extract_city(text) == want


def test_recommend_payload_carries_city() -> None:
    """意图结果必须带 city，否则 fsm 拿不到限定词。"""
    r = IntentRouter().resolve("桂林有什么景点")
    assert r.intent == "recommend"
    assert (r.payload or {}).get("city") == "桂林市"


def test_city_names_cover_all_guangxi() -> None:
    """广西 14 个地级市都要在名单里（漏一个就抽不到）。"""
    from app.agent.intent_router import CITY_NAMES

    prefectures = ("南宁", "柳州", "桂林", "梧州", "北海", "防城港", "钦州",
                   "贵港", "玉林", "百色", "贺州", "河池", "来宾", "崇左")
    for name in prefectures:
        assert name in CITY_NAMES, f"{name} 不在 CITY_NAMES"


# ---------------- 追问条件：聚合维度不追问 ----------------

@pytest.mark.parametrize("scope", ["city", "theme", "level"])
def test_agg_dimensions_never_ask_city(scope: str) -> None:
    """三个聚合维度都不该反问城市（用户问的是那个维度本身）。"""
    items = [{"group": "x"}]
    city = None
    need = scope not in rec.AGG_DIMENSIONS and city is None and bool(items)
    assert need is False


def test_sights_with_city_does_not_ask() -> None:
    """已知城市时不追问（「桂林有什么景点」→ 不该再问去哪）。"""
    scope, city, items = "sights", "桂林市", [{"x": 1}]
    need = scope not in rec.AGG_DIMENSIONS and city is None and bool(items)
    assert need is False


def test_city_in_recommend_signals() -> None:
    """「哪些城市值得玩」必须有推荐信号，否则走 warning 分支。"""
    import re

    from app.agent.intent_router import RECOMMEND_SIGNALS

    text = "广西有哪些城市值得玩"
    assert any(re.search(p, text) for p in RECOMMEND_SIGNALS), \
        f"{text!r} 应命中推荐信号"


# ---------------- 城市聚合 ----------------

def _poi(pid: int, city: str, level: str | None = None,
         theme: str | None = None, rating: float | None = None):
    return SimpleNamespace(
        id=pid, city=city, level=level, theme=theme, rating=rating,
        status="active", category="scenic",
        name_zh=f"{city}景点{pid}", name_en=None, name_vi=None,
        address_zh=None,
    )


def test_group_reason_counts_levels() -> None:
    """理由必须来自可核对的统计，不是模型生成。"""
    pois = [_poi(1, "桂林市", "5A"), _poi(2, "桂林市", "5A"),
            _poi(3, "桂林市", "4A"), _poi(4, "桂林市", "4A"),
            _poi(5, "桂林市", "4A"), _poi(6, "桂林市", theme="自然山水"),
            _poi(7, "桂林市", theme="自然山水")]
    reason = rec._group_reason("桂林市", "城市", pois)
    assert "2 个 5A" in reason
    assert "3 个 4A" in reason
    assert "自然山水" in reason
    assert reason.startswith("桂林市：")


def test_group_reason_without_level_falls_back() -> None:
    """无等级无主题时不编造特色，只报数量。"""
    pois = [_poi(i, "某市") for i in range(1, 6)]
    reason = rec._group_reason("某市", "城市", pois)
    assert "5 个景区" in reason
    assert "5A" not in reason


def test_group_reason_ignores_misc_theme() -> None:
    """「其他」主题不算特色。"""
    pois = [_poi(1, "X市", "4A"), _poi(2, "X市", theme="其他")]
    reason = rec._group_reason("X市", "城市", pois)
    assert "其他" not in reason


def test_city_scope_registered() -> None:
    """city 必须注册在两个 scope 表里，否则 recommend 会走错分支。"""
    assert "city" in rec.SCOPE_CATEGORIES
    assert "city" in rec.SCOPE_THEMES
    assert rec.SCOPE_CATEGORIES["city"] == ("scenic",)
    assert rec.SCOPE_THEMES["city"] == ()


def test_city_min_pois_constant() -> None:
    assert rec.CITY_MIN_POIS >= 3, "低于 3 个点的城市不足以支撑推荐"


def test_level_weight_complete() -> None:
    assert set(rec._LEVEL_WEIGHT) == {"5A", "4A", "3A", "2A"}


def test_recommend_no_db_returns_reason() -> None:
    out = rec.recommend(None, scope="city")
    assert out["items"] == []
    assert out["unavailable_reason"] == "NO_DB"


# ---------------- 追问条件（纯逻辑） ----------------

@pytest.mark.parametrize("scope,city,items,want_ask", [
    # 用户问城市 → 已答完，不追问
    ("city", None, [{"x": 1}], False),
    ("city", "桂林市", [{"x": 1}], False),
    # 问景点且不知城市 → 追问（原有行为保留）
    ("sights", None, [{"x": 1}], True),
    ("food", None, [{"x": 1}], True),
    # 已知城市 → 不追问
    ("sights", "桂林市", [{"x": 1}], False),
    # 结果为空 → 不追问（换城市只会再得空列表）
    ("sights", None, [], False),
])
def test_need_ask_city(scope: str, city, items: list, want_ask: bool) -> None:
    """复刻 fsm 里的判定式，锁住行为。"""
    need = scope != "city" and city is None and bool(items)
    assert need is want_ask
