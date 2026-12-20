"""closed_days 预填与问答提示测试（P1-2）。

覆盖：
1. `prefill_closed_days.infer_from_quote` 的判定规则（含两种语序）；
2. `qa_tools._closed_days_caveat` 的三条边界：
   unknown → 提示；none → 不提示；非 hours/ticket → 不提示；
3. 四语文案齐备。
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

os.environ.setdefault("APP_SECRET", "test-secret-32-bytes-long-enough")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.qa_tools import _CLOSED_DAYS_SENSITIVE, _CLOSED_DAYS_UNKNOWN, _closed_days_caveat  # noqa: E402

SERVER = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "prefill_closed_days", SERVER / "scripts" / "prefill_closed_days.py")
prefill = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prefill)


# ---------------- 预填规则 ----------------

@pytest.mark.parametrize("quote,want", [
    # 星期在前（实测最常见的语序）
    ("周二至周日 9:00-17:00（16:30 停止入园），周一闭馆", "mon"),
    ("每周二至周日 9:00-17:00，周一闭馆（法定节假日正常开放）", "mon"),
    ("每周一至周六 9:00-16:30，周日闭馆", "sun"),
    ("9:00-17:00（周五闭馆，法定节假日除外）", "fri"),
    # 全年开放
    ("标注包 open_hours 字段：08:00-18:00（全年开放）", "none"),
    ("09:30-23:30（全年无休）", "none"),
])
def test_infer_from_quote(quote: str, want: str) -> None:
    got = prefill.infer_from_quote(quote)
    assert got is not None, f"{quote!r} 应可判定"
    assert got[0] == want, f"{quote!r} -> {got}"


@pytest.mark.parametrize("quote", [
    "08:00-17:30",                       # 只有时间，没有闭园信息
    "标注包 open_hours 字段：10:00-22:00",  # 无任何闭园线索
    "",                                   # 空
])
def test_infer_from_quote_unknown_stays(quote: str) -> None:
    """**禁止编造**：无明确线索必须返回 None（保持 unknown）。"""
    assert prefill.infer_from_quote(quote) is None


def test_infer_returns_evidence() -> None:
    """依据必须能核对（含原文片段）。"""
    got = prefill.infer_from_quote("周二至周日 9:00-17:00，周一闭馆")
    assert got is not None
    assert "周一闭馆" in got[1]


def test_weekday_map_complete() -> None:
    assert set(prefill._WEEKDAY.values()) == {
        "mon", "tue", "wed", "thu", "fri", "sat", "sun"}


# ---------------- 问答提示 ----------------

class _Rec:
    """最小 FactRecord 替身。"""

    def __init__(self, category: str, poi_id: int | None) -> None:
        self.category = category
        self.poi_id = poi_id


class _Row:
    def __init__(self, cd: str | None) -> None:
        self._cd = cd

    def __getitem__(self, i: int) -> str | None:
        return self._cd


class _DB:
    def __init__(self, closed_days: str | None) -> None:
        self._cd = closed_days

    def execute(self, *_a, **_k):
        db = self

        class _R:
            def fetchone(self_inner):
                return _Row(db._cd)
        return _R()


def test_caveat_on_unknown_hours() -> None:
    out = _closed_days_caveat(_DB("unknown"), _Rec("hours", 1), "zh-CN")
    assert out
    assert "现场公示" in out


def test_caveat_on_unknown_ticket() -> None:
    out = _closed_days_caveat(_DB("unknown"), _Rec("ticket", 1), "zh-CN")
    assert out


def test_no_caveat_when_none() -> None:
    assert _closed_days_caveat(_DB("none"), _Rec("hours", 1), "zh-CN") == ""


def test_no_caveat_when_known_weekday() -> None:
    assert _closed_days_caveat(_DB("mon"), _Rec("hours", 1), "zh-CN") == ""


def test_no_caveat_for_other_categories() -> None:
    """问禁忌时提示闭园日是噪音。"""
    assert _closed_days_caveat(_DB("unknown"), _Rec("taboo", 1), "zh-CN") == ""
    assert _closed_days_caveat(_DB("unknown"), _Rec("transfer", 1), "zh-CN") == ""


def test_no_caveat_without_poi() -> None:
    assert _closed_days_caveat(_DB("unknown"), _Rec("hours", None), "zh-CN") == ""


def test_caveat_all_locales() -> None:
    for loc in ("zh-CN", "en", "vi-VN", "th-TH"):
        out = _closed_days_caveat(_DB("unknown"), _Rec("hours", 1), loc)
        assert out, f"{loc} 缺文案"


def test_caveat_unknown_locale_falls_back() -> None:
    out = _closed_days_caveat(_DB("unknown"), _Rec("hours", 1), "ja-JP")
    assert out == _CLOSED_DAYS_UNKNOWN["zh-CN"]


def test_sensitive_categories() -> None:
    assert _CLOSED_DAYS_SENSITIVE == frozenset({"hours", "ticket"})
