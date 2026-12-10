"""M8 安全修复 P0-2 / P0-3：每日配额的时区口径与多 worker 一致性（匿名护栏 + 高德日预算）。

不依赖 Redis：用带 TTL 的内存桩；"现在"由可拨动的时钟控制（app.core.clock.now）。
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import redis as redis_lib

from app.core import clock, quota
from app.core.errors import ApiError
from app.integrations import amap
from tests.m8_fakes import CST, ControllableClock, FakeRedis


class _AnonSettings:
    anon_enabled = True
    anon_device_daily = 2
    anon_ip_daily = 5
    anon_llm_daily_budget = 200


class _AmapSettings:
    amap_daily_budget = 800
    amap_key = ""


@pytest.fixture
def rig(monkeypatch):
    """固定"现在" + 内存 Redis。两个模块的配置都换成桩，不受其他用例泄漏影响。"""
    when = ControllableClock(datetime(2026, 12, 5, 12, 0, tzinfo=CST))
    fake = FakeRedis(when)
    monkeypatch.setattr(clock, "now", when)
    monkeypatch.setattr(quota, "get_settings", lambda: _AnonSettings())
    monkeypatch.setattr(amap, "get_settings", lambda: _AmapSettings())
    monkeypatch.setattr(quota, "_get_redis", lambda: fake)
    quota.reset_local_counters()
    yield fake
    quota.reset_local_counters()


@pytest.fixture
def no_redis(monkeypatch):
    """本机无 Redis：只走进程内计数。"""
    when = ControllableClock(datetime(2026, 12, 5, 12, 0, tzinfo=CST))
    monkeypatch.setattr(clock, "now", when)
    monkeypatch.setattr(quota, "get_settings", lambda: _AnonSettings())
    monkeypatch.setattr(amap, "get_settings", lambda: _AmapSettings())
    monkeypatch.setattr(quota, "_get_redis", lambda: None)
    quota.reset_local_counters()
    yield when
    quota.reset_local_counters()


# ---------------- P0-2：日键与 TTL 同一时区口径 ----------------

@pytest.mark.parametrize("utc_now, expected", [
    (datetime(2026, 12, 4, 15, 59, 59, tzinfo=UTC), "2026-12-04"),  # 北京 12-04 23:59:59
    (datetime(2026, 12, 4, 16, 0, 0, tzinfo=UTC), "2026-12-05"),    # 北京 12-05 00:00:00
    (datetime(2026, 12, 5, 17, 0, tzinfo=UTC), "2026-12-06"),       # UTC 还是 12-05，北京已是 12-06
])
def test_today_is_project_date_not_utc_date(rig, utc_now, expected) -> None:
    rig.now.set(utc_now)
    assert clock.today_iso() == expected


@pytest.mark.parametrize("at, seconds", [
    (datetime(2026, 12, 5, 15, 59, 59, tzinfo=UTC), 1),     # 北京 23:59:59
    (datetime(2026, 12, 5, 16, 0, 0, tzinfo=UTC), 86400),   # 北京 00:00:00
    (datetime(2026, 12, 5, 12, 0, tzinfo=UTC), 14400),      # 北京 20:00 → 4 小时
    (datetime(2026, 12, 5, 20, 0, tzinfo=CST), 14400),      # 任意时区的 aware 时间都行
])
def test_seconds_to_next_day_is_next_project_midnight(at, seconds) -> None:
    assert clock.seconds_to_next_day(at) == seconds


@pytest.mark.parametrize("minute", [0, 7 * 60, 8 * 60, 12 * 60, 23 * 60 + 59])
def test_key_expiry_coincides_with_day_rollover(rig, minute) -> None:
    """不变量：日键失效的那一刻恰好换日，不存在'键过期但日期没变'的窗口。"""
    start = datetime(2026, 12, 5, 0, 0, tzinfo=CST) + timedelta(minutes=minute)
    ttl = clock.seconds_to_next_day(start)

    def day_at(at: datetime) -> str:
        rig.now.set(at)
        return clock.today_iso()

    assert day_at(start + timedelta(seconds=ttl - 1)) == day_at(start)
    assert day_at(start + timedelta(seconds=ttl)) != day_at(start)


def test_anon_counter_survives_utc_midnight(rig) -> None:
    """旧缺陷：日键用本地日期、TTL 按 UTC 零点 → 北京时间 08:00 键过期但日期未变，配额被重置。"""
    key = "anon:dev:dev-1:2026-12-05"
    rig.now.set(datetime(2026, 12, 5, 7, 59, tzinfo=CST))        # 北京 12-05 07:59，距 UTC 零点 1 分钟
    assert quota.anon_device_used("dev-1") == 1
    # 键必须活到北京时间的当天 24:00；旧实现在这里把 TTL 设到了 UTC 零点（= 北京 08:00）
    assert rig.expires[key] == datetime(2026, 12, 5, 16, 0, tzinfo=UTC).timestamp()
    rig.now.set(datetime(2026, 12, 5, 8, 0, 1, tzinfo=CST))      # 北京 08:00:01：UTC 零点刚过
    assert quota.anon_device_used("dev-1") == 2, "UTC 零点不应重置当日计数"
    assert quota.anon_device_used("dev-1") == 3
    with pytest.raises(ApiError) as exc:
        quota.check_anon_quota("dev-1", "1.1.1.1")
    assert exc.value.code == "ANON_QUOTA_EXCEEDED"


def test_anon_counter_resets_at_project_midnight(rig) -> None:
    rig.now.set(datetime(2026, 12, 5, 23, 59, 59, tzinfo=CST))
    assert quota.anon_device_used("dev-1") == 1
    rig.now.set(datetime(2026, 12, 6, 0, 0, 0, tzinfo=CST))
    assert quota.anon_device_used("dev-1") == 1                 # 新的一天重新计数
    assert "anon:dev:dev-1:2026-12-06" in rig.data


def test_redis_key_and_ttl_use_the_same_timezone(rig) -> None:
    rig.now.set(datetime(2026, 12, 5, 20, 0, tzinfo=CST))       # 北京 20:00 = UTC 12:00
    quota.anon_llm_used()
    key = "anon:llm:2026-12-05"
    assert key in rig.data
    # TTL 恰好到项目时区零点：北京时间 12-06 00:00 = UTC 12-05 16:00
    assert rig.expires[key] == datetime(2026, 12, 5, 16, 0, tzinfo=UTC).timestamp()


def test_key_left_without_ttl_is_healed_on_next_write(rig) -> None:
    """INCR 与 EXPIRE 之间进程崩溃会留下永不过期的键；下次写入补上 TTL，不让该设备当天被永久封死。"""
    key = "anon:llm:2026-12-05"
    rig.data[key] = 5
    assert quota.anon_llm_used() == 6
    assert rig.expires[key] > rig.now().timestamp()


def test_device_and_ip_limits_enforced_on_redis_counters(rig) -> None:
    quota.check_anon_quota("dev-1", "9.9.9.9")
    quota.check_anon_quota("dev-1", "9.9.9.9")
    with pytest.raises(ApiError) as exc:
        quota.check_anon_quota("dev-1", "9.9.9.9")               # 同设备第 3 次
    assert exc.value.code == "ANON_QUOTA_EXCEEDED"
    assert rig.data["anon:dev:dev-1:2026-12-05"] == 3            # 被拒的尝试同样计数


# ---------------- P0-2：进程内降级计数的换日滚动 ----------------

def test_local_fallback_rolls_over_daily(no_redis) -> None:
    assert quota.anon_device_used("dev-1") == 1
    assert quota.anon_device_used("dev-1") == 2
    assert quota.anon_ip_used("1.1.1.1") == 1
    assert set(quota._local) == {"anon:dev:dev-1:2026-12-05", "anon:ip:1.1.1.1:2026-12-05"}
    no_redis.set(datetime(2026, 12, 6, 0, 0, 1, tzinfo=CST))
    assert quota.anon_device_used("dev-1") == 1
    assert set(quota._local) == {"anon:dev:dev-1:2026-12-06"}   # 昨日键已清，不再无限堆积


def test_local_counts_are_flushed_when_redis_recovers(monkeypatch) -> None:
    """Redis 不可用期间攒下的进程内计数，在恢复后回灌，不白送额度。"""
    when = ControllableClock(datetime(2026, 12, 5, 12, 0, tzinfo=CST))
    fake = FakeRedis(when)
    holder = {"redis": None}
    monkeypatch.setattr(clock, "now", when)
    monkeypatch.setattr(quota, "get_settings", lambda: _AnonSettings())
    monkeypatch.setattr(quota, "_get_redis", lambda: holder["redis"])
    quota.reset_local_counters()
    try:
        assert quota.anon_llm_used() == 1
        assert quota.anon_llm_used() == 2
        holder["redis"] = fake
        assert quota.anon_llm_used() == 3
        assert fake.data["anon:llm:2026-12-05"] == 3
        assert quota._local == {}
    finally:
        quota.reset_local_counters()


def test_redis_failure_is_not_cached_for_the_process_lifetime(monkeypatch) -> None:
    """多 worker 语义一致的前提：连接失败不能缓存到进程结束，否则各 worker 会各算各的。"""
    attempts = {"n": 0}

    class _Settings:
        redis_url = "redis://localhost:6379/0"

    def flaky_from_url(*args, **kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise redis_lib.exceptions.ConnectionError("down")
        return FakeRedis(lambda: datetime(2026, 12, 5, 12, 0, tzinfo=CST))

    monkeypatch.setattr(quota, "get_settings", lambda: _Settings())
    monkeypatch.setattr(redis_lib.Redis, "from_url", flaky_from_url)
    quota.reset_local_counters()
    try:
        assert quota._get_redis() is None               # 首次失败 → 降级
        assert quota._get_redis() is None               # 退避窗口内不重复连接
        assert attempts["n"] == 1
        quota._redis_retry_at = 0.0                     # 退避窗口过去
        assert isinstance(quota._get_redis(), FakeRedis)  # 恢复后切回 Redis
    finally:
        quota.reset_local_counters()


# ---------------- P0-3：高德日预算跨 worker 共享 ----------------

def _restart_worker() -> None:
    """模拟一个全新的 worker 进程：清空一切进程内状态，只剩 Redis。"""
    quota.reset_local_counters()
    # 兼容旧实现的写法：计数挂在函数属性上，同样清掉
    state = getattr(amap, "_quota_state", None)
    if state is not None:
        state.__dict__.pop("_state", None)


def test_amap_budget_is_shared_across_workers(rig) -> None:
    """docker-compose 跑 2 个 worker：每日预算是全站 800，不是每个进程各 800。"""
    assert amap.record_amap_call(500) == 500             # worker A
    _restart_worker()
    assert amap.record_amap_call(400) == 900             # worker B 看到的是共享计数
    assert amap._quota_exceeded() is True
    assert amap.quota_remaining() == 0
    assert rig.data["amap:calls:2026-12-05"] == 900


def test_amap_80_percent_threshold(rig) -> None:
    amap.record_amap_call(639)
    assert amap._quota_state_at_80() is False
    amap.record_amap_call(1)                              # 640 = 800 × 80%
    assert amap._quota_state_at_80() is True
    assert amap._quota_exceeded() is False
    assert amap.quota_remaining() == 160


@pytest.mark.parametrize("amap_key", ["", "fake-amap-key"])
def test_get_route_matrix_without_real_falls_back_to_estimate(rig, monkeypatch, amap_key) -> None:
    """`real=False`（先估算求解的第一阶段）不消耗配额、不调 HTTP，全部走估算。

    这是性能关键路径：候选集笛卡尔积是几千条腿，若每条都调高德
    （实测 0.52s/条），单次生成要等好几分钟且当天配额立刻耗尽。
    """
    monkeypatch.setattr(amap, "get_settings", lambda: type("_S", (), {"amap_daily_budget": 800, "amap_key": amap_key})())
    amap.record_amap_call(10)
    rig.calls.clear()
    coords = {i: (24.77 + i * 0.01, 110.49 + i * 0.01) for i in (1, 2, 3, 4)}
    out = amap.get_route_matrix(None, [1, 2, 3, 4], coords=coords, real=False)
    assert len(out["legs"]) == 12                        # 6 条腿 × 双向
    assert out["quota_remaining"] == 790
    assert out["provider"] == "estimate"
    assert all(leg.provider == "estimate" and leg.estimated for leg in out["legs"].values())
    # real=False 不调 HTTP，因此不产生额外的配额消耗
    assert not rig.calls.count("incrby") or rig.calls.count("incrby") <= 1


def test_fetch_driving_leg_without_key_returns_none(monkeypatch) -> None:
    """无 key 时 `fetch_driving_leg` 返回 None，调用方降级估算（不抛异常）。"""
    monkeypatch.setattr(amap, "get_settings", lambda: type("_S", (), {"amap_daily_budget": 800, "amap_key": ""})())
    assert amap.fetch_driving_leg((110.3, 25.3), (110.5, 24.8)) is None


def test_fetch_driving_leg_respects_quota(monkeypatch) -> None:
    """配额耗尽时不再发 HTTP（返回 None 让调用方降级）。"""
    monkeypatch.setattr(amap, "get_settings", lambda: type("_S", (), {"amap_daily_budget": 10, "amap_key": "fake"})())
    monkeypatch.setattr(amap, "_quota_exceeded", lambda: True)
    assert amap.fetch_driving_leg((110.3, 25.3), (110.5, 24.8)) is None


def test_amap_quota_rolls_over_at_project_midnight(rig) -> None:
    rig.now.set(datetime(2026, 12, 5, 23, 59, tzinfo=CST))
    amap.record_amap_call(800)
    assert amap._quota_exceeded() is True
    rig.now.set(datetime(2026, 12, 6, 0, 0, 1, tzinfo=CST))
    assert amap.quota_remaining() == 800
    assert amap.record_amap_call(1) == 1


def test_amap_falls_back_to_process_local_without_redis(no_redis) -> None:
    assert amap.record_amap_call(3) == 3
    assert amap.quota_remaining() == 797
    no_redis.set(datetime(2026, 12, 6, 0, 0, 1, tzinfo=CST))
    assert amap.quota_remaining() == 800
