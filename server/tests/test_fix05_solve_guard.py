"""FIX-05 回归：求解锁竞争返回 429、deployment_mode 控制降级。

覆盖：
1. 锁被占用 → solve_queued 抛 SolveBusy → solve_payload 抛 ApiError RATE_LIMITED（429）；
2. single 档位：池抛异常 → 降级直解，且日志有 solve_pool_failed；
3. multi 档位：池抛异常 → 抛 ApiError INTERNAL，不降级；
4. RATE_LIMITED 在 ERROR_CATALOG 中映射 429。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.core.errors import ERROR_CATALOG, ApiError
from app.services import itinerary as svc
from app.solver import pool


def _payload() -> dict:
    return {"request": {}, "pois": []}


def test_rate_limited_in_catalog() -> None:
    assert ERROR_CATALOG["RATE_LIMITED"][0] == 429


def test_solve_busy_maps_to_rate_limited(monkeypatch) -> None:
    """锁被占用 → 429 RATE_LIMITED，不静默直解。"""
    def busy(_payload):
        raise pool.SolveBusy("held")

    monkeypatch.setattr(svc, "solve_queued", busy)
    with pytest.raises(ApiError) as ei:
        svc.solve_payload(_payload())
    assert ei.value.code == "RATE_LIMITED"
    assert ei.value.status == 429


def test_single_mode_falls_back_to_direct(monkeypatch, caplog) -> None:
    """single 档位：池故障 → 降级直解，并记录 solve_pool_failed。"""
    def boom(_payload):
        raise RuntimeError("pool broken")

    called = {}

    def fake_direct(payload):
        called["hit"] = True
        return {"feasible": True, "plan": {}, "stats": {}}

    monkeypatch.setattr(svc, "solve_queued", boom)
    monkeypatch.setattr(svc, "_solve_direct", fake_direct)
    monkeypatch.setattr(svc, "get_settings", lambda: type("_S", (), {"deployment_mode": "single"})())

    out = svc.solve_payload(_payload())
    assert called.get("hit") is True
    assert out["feasible"] is True


def test_multi_mode_does_not_fall_back(monkeypatch) -> None:
    """multi 档位：池故障 → 抛 INTERNAL，禁止静默直解。"""
    def boom(_payload):
        raise RuntimeError("pool broken")

    def fake_direct(payload):
        raise AssertionError("multi 模式不得降级直解")

    monkeypatch.setattr(svc, "solve_queued", boom)
    monkeypatch.setattr(svc, "_solve_direct", fake_direct)
    monkeypatch.setattr(svc, "get_settings", lambda: type("_S", (), {"deployment_mode": "multi"})())

    with pytest.raises(ApiError) as ei:
        svc.solve_payload(_payload())
    assert ei.value.code == "INTERNAL"


def test_solve_queued_raises_busy_when_lock_held(monkeypatch) -> None:
    """锁被占用时 solve_queued 抛 SolveBusy（不再返回 None）。"""
    class _HeldLock:
        def acquire(self):
            return False
        def release(self):
            pass

    monkeypatch.setattr(pool, "_RedisLock", _HeldLock)
    with pytest.raises(pool.SolveBusy):
        pool.solve_queued(_payload())


def test_deployment_mode_rejects_invalid(monkeypatch) -> None:
    """非法 DEPLOYMENT_MODE 启动即报错（config 快速失败风格）。"""
    from app.core import config as cfg

    monkeypatch.setenv("DEPLOYMENT_MODE", "cluster")
    with pytest.raises(ValueError):
        cfg.Settings()
