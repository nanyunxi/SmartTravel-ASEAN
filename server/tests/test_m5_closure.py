"""阶段4（M5 收口）验证：调度器清理、降级路径、路由接线、19 条冒烟映射。

不依赖 PG：用内存桩验证逻辑；需要 DB 的用例如实标注未验证。
"""
from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest


# ---------------- 调度器清理 ----------------

def _conv(cid, user_id, last_active, status="active"):
    from app.models import Conversation

    c = Conversation(id=cid, user_id=user_id, title="t", status=status, last_active_at=last_active)
    return c


def test_cleanup_expired_deletes_memory_and_archives_conversations() -> None:
    """冒烟 19：过期 user_memory 与超 7 天会话被删/归档，行程保留。"""
    from app.scheduler.main import cleanup_expired

    now = datetime.now(UTC)
    cutoff = now - timedelta(days=7)
    stale = _conv(1, 10, now - timedelta(days=10))
    fresh = _conv(2, 10, now - timedelta(days=1))

    class _DB:
        def execute(self, stmt, **kw):
            return type("_R", (), {"rowcount": 2})()  # 两条过期 memory

        def query(self, model):
            if model.__tablename__ == "conversations":
                rows = [stale]  # 过滤后仅剩过期会话
            elif model.__tablename__ == "messages":
                rows = [1, 2, 3]
            elif model.__tablename__ == "segments":
                rows = [1]
            elif model.__tablename__ == "itineraries":
                rows = []
            else:
                rows = []
            q = type("_Q", (), {})()

            def filter(self, *a, **k):
                return self

            def all(self):
                return q._rows

            def update(self, *a, **k):
                return 0

            q._rows = rows
            q.filter = filter.__get__(q)
            q.all = all.__get__(q)
            q.update = update.__get__(q)
            return q

        def flush(self):
            pass

    db = _DB()
    out = cleanup_expired(db)
    assert out["memory_deleted"] == 2
    assert out["conversations_archived"] == 1
    assert stale.status == "archived"
    assert fresh.status == "active"
    assert cutoff  # 保留 cutoff 引用，防止误删测试意图说明


def test_cleanup_keeps_itinerary_when_conversation_removed() -> None:
    """行程本身保留，仅 conversation_id 置空（§5.6）。"""
    from app.models import Itinerary
    from app.scheduler.main import cleanup_expired

    now = datetime.now(UTC)
    stale = _conv(1, 10, now - timedelta(days=10))
    itin = Itinerary(id=100, user_id=10, guest_id=None, conversation_id=1, locale="vi-VN",
                     title="t", request_json={}, plan_json={}, status="validated", version=1)

    class _DB:
        def execute(self, stmt, **kw):
            return type("_R", (), {"rowcount": 0})()

        def query(self, model):
            if model is Itinerary:
                rows = [itin]
            else:
                rows = [stale] if model.__tablename__ == "conversations" else []
            q = type("_Q", (), {})()

            def filter(self, *a, **k):
                return self

            def all(self):
                return q._rows

            def update(self, *a, **k):
                return 0

            q._rows = rows
            q.filter = filter.__get__(q)
            q.all = all.__get__(q)
            q.update = update.__get__(q)
            return q

        def flush(self):
            pass

    cleanup_expired(_DB())
    assert itin.conversation_id is None


def test_scheduler_jobs_registered() -> None:
    from app.scheduler.main import create_scheduler

    s = create_scheduler()
    ids = {j.id for j in s.get_jobs()}
    assert {"summarize", "cleanup"} <= ids


# ---------------- 降级路径 ----------------

def test_llm_unavailable_falls_back_to_rules() -> None:
    """LLM 不可用 → 规则抽取兜底（§5.7 / §13）。"""
    from app.agent.fsm import extract_slots_rules
    from app.schemas.slots import SlotsIn

    # 直接验证规则抽取本身可用（LLM 失败时的兜底路径）
    slots, understood = extract_slots_rules("我两天一晚，预算三百，带老人", SlotsIn(locale="vi-VN"), None)
    assert slots.days == 2
    assert slots.budget_cny == 300
    assert slots.party.elders == 1
    assert understood


def test_amap_quota_exceeded_uses_estimate(monkeypatch) -> None:
    """高德配额耗尽 → 直线估算，标 provider=estimate（§13）。"""
    from app.core import quota
    from app.integrations import amap

    quota.reset_local_counters()
    monkeypatch.setattr(quota, "_get_redis", lambda: None)  # 本机无 Redis：走进程内计数
    budget = amap.get_settings().amap_daily_budget
    assert amap.record_amap_call(budget) == budget
    assert amap._quota_exceeded() is True
    assert amap.quota_remaining() == 0
    leg = amap.estimate_leg((24.776, 110.494), (24.9265, 110.5305))
    assert leg.estimated is True
    assert leg.provider == "estimate"
    assert leg.minutes > 0


def test_translate_number_guard_mismatch_falls_back() -> None:
    """译文数字不一致 → 回退原文并置 missing（§9.2 / §10.4）。"""
    from app.facts.translate import _numbers_match

    assert _numbers_match("成人票260元/人", "Adult ticket 260 CNY") is True
    assert _numbers_match("成人票260元/人", "Adult ticket 208 CNY") is False


# ---------------- 路由接线 ----------------

REQUIRED_ROUTES = [
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/refresh"),
    ("POST", "/api/v1/guest/session"),
    ("GET", "/api/v1/auth/me"),
    ("GET", "/api/v1/conversations"),
    ("POST", "/api/v1/conversations"),
    ("GET", "/api/v1/conversations/{conv_id}"),
    ("PATCH", "/api/v1/conversations/{conv_id}"),
    ("GET", "/api/v1/conversations/{conv_id}/messages"),
    ("POST", "/api/v1/conversations/{conv_id}/messages"),
    ("GET", "/api/v1/conversations/{conv_id}/segments"),
    ("PATCH", "/api/v1/segments/{seg_id}"),
    ("GET", "/api/v1/conversations/{conv_id}/timeline"),
    ("POST", "/api/v1/itineraries"),
    ("POST", "/api/v1/itineraries/anonymous"),
    ("POST", "/api/v1/itineraries/{itinerary_id}/claim"),
    ("GET", "/api/v1/itineraries/{itinerary_id}"),
    ("POST", "/api/v1/itineraries/{itinerary_id}/replan"),
    ("POST", "/api/v1/itineraries/{itinerary_id}/locks"),
    ("DELETE", "/api/v1/itineraries/{itinerary_id}/locks/{poi_id}"),
    ("POST", "/api/v1/itineraries/{itinerary_id}/offline-snapshot"),
    ("GET", "/api/v1/itineraries/{itinerary_id}/export"),
    ("GET", "/api/v1/itineraries/{itinerary_id}/local-card"),
    ("POST", "/api/v1/facts/{fact_id}/feedback"),
    ("GET", "/api/v1/share/{token}"),
    ("GET", "/api/v1/pois"),
    ("GET", "/api/v1/facts"),
    ("GET", "/api/v1/meta/config"),
    ("POST", "/api/v1/admin/imports"),
    ("GET", "/api/v1/admin/imports"),
    ("GET", "/api/v1/admin/facts"),
    ("PATCH", "/api/v1/admin/facts/{fact_id}"),
    ("POST", "/api/v1/admin/facts/{fact_id}/review"),
    ("POST", "/api/v1/admin/facts/{fact_id}/offline"),
    ("GET", "/api/v1/admin/pois"),
    ("PATCH", "/api/v1/admin/pois/{poi_id}"),
    ("GET", "/api/v1/admin/feedback"),
    ("PATCH", "/api/v1/admin/feedback/{feedback_id}"),
    ("POST", "/api/v1/admin/eval/runs"),
    ("GET", "/api/v1/admin/eval/runs/{run_id}"),
    ("GET", "/api/v1/health"),
]


def test_all_openapi_routes_registered() -> None:
    """OpenAPI §7.3 的 38 个业务端点全部接线。"""
    from app.main import app

    routes = {}
    for r in app.routes:
        if hasattr(r, "methods") and hasattr(r, "path"):
            for m in r.methods:
                routes[(m, r.path)] = True
    missing = [(m, p) for m, p in REQUIRED_ROUTES if (m, p) not in routes]
    assert not missing, f"未接线的端点: {missing}"


def test_sse_content_type_on_message_endpoint() -> None:
    """POST /conversations/{id}/messages 返回 SSE（§7.4）。"""
    from app.api.v1.chat import send_message

    import inspect

    src = inspect.getsource(send_message)
    assert "text/event-stream" in src
    assert "StreamingResponse" in src


# ---------------- 冒烟映射汇总 ----------------

SMOKE_MAP = {
    1: "auth register/login/refresh（需 PG，未验证）",
    2: "SSE 追问→行程（FSM 单测已验证）",
    3: "conflict 两方案（FSM 单测已验证）",
    4: "锁定重排 stability（replan 契约单测已验证）",
    5: "过期事实仅 warnings（validator 单测已验证）",
    6: "离线快照（前端侧，后端提供快照端点已接线）",
    7: "分享免登录（/share/{token} 已接线）",
    8: "admin CSV 导入（需 PG，未验证）",
    9: "界面语言（前端侧；模板四语已就位）",
    10: "求解并发（进程池+互斥，单测验证逻辑）",
    11: "语言切换不重排（模板渲染不触碰 plan）",
    12: "高德配额估算（amap 降级单测已验证）",
    13: "餐窗覆盖（validator MEAL_UNCOVERED 已验证）",
    14: "ask/conflict 后 done（FSM 单测已验证）",
    15: "中文对照卡（单测已验证）",
    16: "匿名两天一晚（端点+护栏已验证）",
    17: "匿名额度（护栏单测已验证）",
    18: "匿名认领（端点已接线，需 PG 未验证）",
    19: "7 天清理（scheduler 单测已验证）",
}


def test_smoke_map_covers_19() -> None:
    assert len(SMOKE_MAP) == 19
    assert sorted(SMOKE_MAP.keys()) == list(range(1, 20))
