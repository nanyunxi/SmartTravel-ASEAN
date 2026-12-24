"""FIX-08 回归：限流固定窗口 + LLM 计费归位。"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.core import ratelimit as rl
from app.core.errors import ApiError


@pytest.fixture(autouse=True)
def _no_redis(monkeypatch):
    """本机无 Redis：强制降级到进程内窗口，验证降级路径也正确。"""
    monkeypatch.setattr(rl._quota, "_get_redis", lambda: None)
    rl.reset_local()
    yield
    rl.reset_local()


def test_rate_limit_allows_under_limit() -> None:
    for _ in range(5):
        rl.check_rate_limit("k1", 10, 60)  # 不抛


def test_rate_limit_blocks_over_limit() -> None:
    for _ in range(3):
        rl.check_rate_limit("k2", 3, 60)
    with pytest.raises(ApiError) as ei:
        rl.check_rate_limit("k2", 3, 60)
    assert ei.value.code == "RATE_LIMITED"
    assert ei.value.status == 429


def test_rate_limit_zero_means_unlimited() -> None:
    for _ in range(100):
        rl.check_rate_limit("k3", 0, 60)  # limit<=0 不限制


def test_rate_limit_window_isolation() -> None:
    """不同 key 互不影响。"""
    for _ in range(3):
        rl.check_rate_limit("a", 3, 60)
    rl.check_rate_limit("b", 3, 60)  # 另一个 key 仍可用


def test_rate_limit_window_expires(monkeypatch) -> None:
    """窗口过期后计数重置（用极短窗口验证）。"""
    import time as _t
    for _ in range(2):
        rl.check_rate_limit("k4", 2, 1)
    with pytest.raises(ApiError):
        rl.check_rate_limit("k4", 2, 1)
    _t.sleep(1.1)
    rl.check_rate_limit("k4", 2, 1)  # 新窗口，放行


def test_key_builders() -> None:
    assert rl.user_key(7, "min") == "rl:user:7:min"
    assert rl.guest_key("d1", "min") == "rl:guest:d1:min"
    assert rl.ip_key("1.2.3.4", "hour") == "rl:ip:1.2.3.4:hour"


def test_check_anon_quota_no_longer_counts_llm(monkeypatch) -> None:
    """计费归位：check_anon_quota 不再读写 anon:llm 计数。"""
    from app.core import quota

    seen = []

    def fake_incr(key, amount=1):
        seen.append(key)
        return 1

    monkeypatch.setattr(quota, "daily_incr", fake_incr)
    monkeypatch.setattr(quota, "get_settings", lambda: type("_S", (), {
        "anon_enabled": True, "anon_device_daily": 99, "anon_ip_daily": 99,
        "anon_llm_daily_budget": 1,
    })())

    quota.check_anon_quota("dev", "1.1.1.1")
    assert not any("anon:llm" in k for k in seen), seen


def test_llm_budget_exhausted_and_record(monkeypatch) -> None:
    """llm_budget_exhausted / record_llm_call 走 daily_incr（匿名与登录分别计数）。"""
    from app.core import quota
    from app.llm import agent as llm_agent

    counts: dict[str, int] = {}

    def fake_incr(key, amount=1):
        counts[key] = counts.get(key, 0) + amount
        return counts[key]

    monkeypatch.setattr(quota, "daily_incr", fake_incr)
    monkeypatch.setattr(llm_agent, "get_settings", lambda: type("_S", (), {
        "anon_llm_daily_budget": 2, "user_llm_daily_budget": 3,
        # Task 2：评测隔离开关（默认 false，不隔离才计数）
        "eval_isolate_budget": False,
    })())

    # 匿名：未超
    assert llm_agent.llm_budget_exhausted(anon=True, user_id=None) is False
    llm_agent.record_llm_call(anon=True, user_id=None)
    llm_agent.record_llm_call(anon=True, user_id=None)
    assert llm_agent.llm_budget_exhausted(anon=True, user_id=None) is True

    # 登录：独立计数
    assert llm_agent.llm_budget_exhausted(anon=False, user_id=9) is False
    for _ in range(3):
        llm_agent.record_llm_call(anon=False, user_id=9)
    assert llm_agent.llm_budget_exhausted(anon=False, user_id=9) is True
    assert any("user:llm:9" in k for k in counts)
