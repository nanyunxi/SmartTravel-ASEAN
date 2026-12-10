"""阶段3（M4 业务端点）纯逻辑测试：导出/对照卡/快照、幂等、匿名、认领、反馈、后台。

不依赖 PG：直接测领域与序列化函数。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.api.v1.itinerary import IDEMPOTENCY_TTL, build_export_text, build_local_card
from app.core.errors import ERROR_CATALOG, ApiError
from app.core.quota import reset_local_counters

PLAN = {
    "days": [
        {
            "day_index": 1, "date": "2026-12-06", "start_time": "09:00", "end_time": "12:00",
            "walk_minutes": 30, "cost_cny": 0,
            "origin": {"name": "阳朔县城（酒店）", "address": "桂林市阳朔县阳朔镇", "kind": "stay", "located": True, "poi_id": 13},
            "stops": [
                {
                    "seq": 1, "poi_id": 1, "name_zh": "西街", "name_vi": "Phố Tây", "name_en": "West Street",
                    "address_zh": "桂林市阳朔县蟠桃路", "category": "market",
                    "arrive": "09:00", "leave": "10:30", "stay_minutes": 90, "walk_minutes": 20,
                    "travel": {"mode": "walking", "minutes": 10, "from": "origin", "from_zh": "阳朔县城（酒店）",
                               "to_zh": "西街", "estimated": False},
                    "ticket_cny": 0, "ticket_known": True, "ticket_note": None,
                    "citations": [{"fact_id": 1, "original_text": "全年 全日营业", "source_title": "永安旅游",
                                   "fetched_at": "2026-11-17"}], "warnings": [], "locked": False,
                }
            ],
        }
    ]
}


# ---------------- 中文对照卡 ----------------

def test_local_card_is_pure_chinese() -> None:
    """冒烟 15：纯中文、无译文、无出处、离线可读。"""
    cards = build_local_card(PLAN)
    assert len(cards) == 1
    c = cards[0]
    assert c["name_zh"] == "西街"
    assert c["address_zh"] == "桂林市阳朔县蟠桃路"
    assert c["from_zh"] == "阳朔县城（酒店）"
    assert c["to_zh"] == "西街"
    assert c["travel_mode"] == "walking"
    assert c["travel_minutes"] == 10
    assert "name_vi" not in c and "citations" not in c and "warnings" not in c


def test_local_card_missing_address_shows_placeholder() -> None:
    plan = {"days": [{"day_index": 1, "stops": [
        {"seq": 1, "poi_id": 1, "name_zh": "某点", "address_zh": None, "arrive": "09:00",
         "travel": {"mode": "walking", "minutes": 5, "from_zh": "起点", "to_zh": "某点"}}
    ]}]}
    c = build_local_card(plan)[0]
    assert c["address_zh"] == "【待补中文地址】"


# ---------------- 导出 ----------------

def test_export_text_includes_citations() -> None:
    text = build_export_text(PLAN, "zh-CN", {})
    assert "西街" in text
    assert "09:00" in text
    assert "全年 全日营业" in text
    assert "[estimate]" not in text


def test_export_text_marks_estimate() -> None:
    plan = {"days": [{"day_index": 1, "stops": [
        {"seq": 1, "poi_id": 2, "name_zh": "兴坪古镇", "arrive": "09:00", "leave": "10:00",
         "travel": {"mode": "transit", "minutes": 40, "from_zh": "阳朔", "to_zh": "兴坪古镇", "estimated": True},
         "ticket_known": False}
    ]}]}
    text = build_export_text(plan, "zh-CN", {})
    assert "[estimate]" in text


# ---------------- 幂等 ----------------

def test_idempotency_returns_same_result_within_ttl() -> None:
    """幂等缓存经 core/kv（Redis 优先、不可用降级进程内），TTL 600 秒。"""
    from app.api.v1.itinerary import _idem_get, _idem_put

    result = {"itinerary_id": 1, "version": 2}
    _idem_put(1, "test-key", result)
    assert _idem_get(1, "test-key") == result
    assert IDEMPOTENCY_TTL == 600


def test_error_catalog_has_c2_and_business_codes() -> None:
    for code in ("LOCKED_DAY_CONFLICT", "INVALID_DAY", "STOP_NOT_FOUND", "NO_FIT",
                 "POI_EXISTS", "ANON_QUOTA_EXCEEDED", "ANON_BUDGET_EXHAUSTED",
                 "GUEST_INVALID", "IMPORT_SCHEMA_ERROR", "VALIDATION_ERROR"):
        assert code in ERROR_CATALOG, code


# ---------------- 匿名护栏 ----------------

def test_anon_quota_device_limit(monkeypatch) -> None:
    """冒烟 17：同设备第 3 次匿名生成超限。"""
    from app.core import quota

    reset_local_counters()
    monkeypatch.setattr(quota, "_get_redis", lambda: None)

    class FakeSettings:
        anon_enabled = True
        anon_device_daily = 2
        anon_ip_daily = 5
        anon_llm_daily_budget = 200

    monkeypatch.setattr(quota, "get_settings", lambda: FakeSettings())

    quota.check_anon_quota("dev-1", "1.2.3.4")  # 1
    quota.check_anon_quota("dev-1", "1.2.3.4")  # 2
    try:
        quota.check_anon_quota("dev-1", "1.2.3.4")  # 3 → 应抛
        assert False, "应抛出 ANON_QUOTA_EXCEEDED"
    except ApiError as exc:
        assert exc.code == "ANON_QUOTA_EXCEEDED"


def test_anon_quota_ip_limit(monkeypatch) -> None:
    from app.core import quota

    reset_local_counters()
    monkeypatch.setattr(quota, "_get_redis", lambda: None)

    class FakeSettings:
        anon_enabled = True
        anon_device_daily = 10
        anon_ip_daily = 2
        anon_llm_daily_budget = 200

    monkeypatch.setattr(quota, "get_settings", lambda: FakeSettings())
    quota.check_anon_quota("dev-a", "9.9.9.9")
    quota.check_anon_quota("dev-b", "9.9.9.9")
    try:
        quota.check_anon_quota("dev-c", "9.9.9.9")
        assert False
    except ApiError as exc:
        assert exc.code == "ANON_QUOTA_EXCEEDED"


def test_anon_disabled_rejects(monkeypatch) -> None:
    """护栏总开关关闭时一律拒绝。用 monkeypatch 以便用后恢复，避免把假配置泄漏给后续用例。"""
    from app.core import quota

    reset_local_counters()
    monkeypatch.setattr(quota, "_get_redis", lambda: None)

    class FakeSettings:
        anon_enabled = False
        anon_device_daily = 2
        anon_ip_daily = 5
        anon_llm_daily_budget = 200

    monkeypatch.setattr(quota, "get_settings", lambda: FakeSettings())
    try:
        quota.check_anon_quota("dev-1", "1.1.1.1")
        assert False
    except ApiError as exc:
        assert exc.code == "ANON_QUOTA_EXCEEDED"
    finally:
        reset_local_counters()


# ---------------- 快照 i18n ----------------

def test_snapshot_i18n_all_locales() -> None:
    from app.api.v1.itinerary import _snapshot_i18n

    for loc in ("zh-CN", "vi-VN", "en", "th-TH"):
        out = _snapshot_i18n(PLAN, loc)
        assert out["day.1"]
        assert "stop.1.1" in out


# ---------------- 服务层纯函数 ----------------

def test_status_from_report() -> None:
    from app.services.itinerary import status_from_report

    assert status_from_report({"errors": [], "unverified_segments": [], "reference_based_stops": []}) == "validated"
    assert status_from_report({"errors": [], "unverified_segments": [{}], "reference_based_stops": []}) == "unverified"
    assert status_from_report({"errors": [], "unverified_segments": [], "reference_based_stops": [1]}) == "reference_based"
    assert status_from_report({"errors": [{}], "unverified_segments": [], "reference_based_stops": []}) == "failed"


def test_fact_ids_of() -> None:
    from app.services.itinerary import fact_ids_of

    assert fact_ids_of(PLAN) == [1]


def test_default_title() -> None:
    from app.schemas.slots import SlotsIn
    from app.services.itinerary import default_title

    s = SlotsIn(days=2, origin={"name": "桂林北站", "name_zh": "桂林北站", "lat": 25.286, "lng": 110.318, "poi_id": 11})
    assert default_title(s) == "桂林北站出发 · 2 天行程"


# ---------------- 重排领域 ----------------

def test_replan_structural_blocked_poi(monkeypatch) -> None:
    """blocked 点位（如聚龙潭）不可排入（§6.4）。"""
    from datetime import date

    from app.facts import ledger
    from app.models import FactRecord, Poi
    from app.services.itinerary import _poi_block_reason

    poi = Poi(id=7, name_zh="聚龙潭", category="scenic", lat=24.762, lng=110.48, address_zh="x", stay_minutes=80,
              walk_intensity=2, lang_service=False, status="review", open_windows=None, ticket=None, amap_id="B0FFGJULONG")

    blocked_fact = FactRecord(id=1, fact_key="poi:7:hours", category="hours", poi_id=7, question="q",
                              answer_text="a", source_id=1, source_quote="quote", fetched_at=date(2026, 11, 17),
                              status="active", constraint_grade="blocked", verified_level="A", translations={}, answer_value={})

    monkeypatch.setattr(ledger, "load_facts", lambda db, poi_ids=None, statuses=None: {7: [blocked_fact]})
    reason = _poi_block_reason(object(), poi, [])
    assert reason == "POI_BLOCKED"


def test_replan_allows_poi_without_hours_facts(monkeypatch) -> None:
    """无 hours 事实 ≠ 拒绝添加（实测回归：「添加途径地没有可用时间窗」）。

    自动规划"没数据就不排"的纪律不变；但用户点名要加的途径点改为
    保守参考窗兜底（grade=reference），blocked 点位仍被拒绝。"""
    from app.facts import ledger
    from app.models import Poi
    from app.schemas.slots import SlotsIn
    from app.services.itinerary import _candidates_for_ids, _poi_block_reason

    poi = Poi(id=99, name_zh="某未登记小景点", category="scenic", lat=24.7, lng=110.4, address_zh="x",
              stay_minutes=60, walk_intensity=2, lang_service=False, status="active",
              open_windows=None, ticket=None, amap_id="X1")
    monkeypatch.setattr(ledger, "load_facts", lambda db, poi_ids=None, statuses=None: {99: []})
    assert _poi_block_reason(object(), poi, []) is None, "无事实不应再返回 NO_WINDOW"

    class _Q:
        def filter(self, *a, **k):
            return self

        def order_by(self, *a, **k):
            return self

        def all(self):
            return [poi]

    class _DB:
        def query(self, *a, **k):
            return _Q()

    cands = _candidates_for_ids(_DB(), SlotsIn(locale="zh-CN"), {99})
    assert len(cands) == 1, "无事实点位应进入候选（参考窗兜底）"
    assert cands[0].window.grade == "reference"
    assert cands[0].window.open < cands[0].window.entry_cutoff


def test_replan_swap_poi_exists() -> None:
    import pytest

    from app.solver.replan import check_locked_day

    plan = {"days": [{"day_index": 1, "locked_day": False, "stops": [{"poi_id": 1}]}]}
    check_locked_day(plan, "swap_poi", 1)  # 不抛（未锁定）
    plan["days"][0]["locked_day"] = True
    with pytest.raises(ValueError, match="LOCKED_DAY_CONFLICT"):
        check_locked_day(plan, "swap_poi", 1)
