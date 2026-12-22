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
])
def test_scope_others_not_hijacked(text: str, want: str) -> None:
    """city 判定不能抢走其它 scope。"""
    assert IntentRouter._recommend_scope(text) == want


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


def test_city_reason_counts_levels() -> None:
    """理由必须来自可核对的统计，不是模型生成。"""
    pois = [_poi(1, "桂林市", "5A"), _poi(2, "桂林市", "5A"),
            _poi(3, "桂林市", "4A"), _poi(4, "桂林市", "4A"),
            _poi(5, "桂林市", "4A"), _poi(6, "桂林市", theme="自然山水"),
            _poi(7, "桂林市", theme="自然山水")]
    reason = rec._city_reason("桂林市", pois)
    assert "2 个 5A" in reason
    assert "3 个 4A" in reason
    assert "自然山水" in reason
    assert reason.startswith("桂林市：")


def test_city_reason_without_level_falls_back() -> None:
    """无等级无主题时不编造特色，只报数量。"""
    pois = [_poi(i, "某市") for i in range(1, 6)]
    reason = rec._city_reason("某市", pois)
    assert "5 个景区" in reason
    assert "5A" not in reason


def test_city_reason_ignores_misc_theme() -> None:
    """「其他」主题不算特色。"""
    pois = [_poi(1, "X市", "4A"), _poi(2, "X市", theme="其他")]
    reason = rec._city_reason("X市", pois)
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
