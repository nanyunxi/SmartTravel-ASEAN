"""复核修复回归：审查发现的 4 处"测试过但实际没生效"的问题。

1) extract_agent 绕过 LlmGate（熔断/信号量失效）；
2) 幂等降级路径淘汰索引空转（_local_ts 从不登记新条目）；
3) refresh 复用撤销被 get_db 的 rollback 吞掉；
4) search_facts 守卫参数与执行参数不一致、空关键词退化为全表。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.llm import agent as llm_agent

# ---------------- 1) extract_agent 必须走 gate ----------------

@pytest.mark.asyncio
async def test_run_extract_respects_open_breaker() -> None:
    """熔断期间 run_extract 直接短路，不打网络（修复前 Agent.run 完全绕过 gate）。"""
    llm_agent.reset_gate()
    llm_agent.get_gate().open_break(60)

    class _Boom:
        async def run(self, *_a, **_kw):
            raise AssertionError("不应真正调用模型")

    llm_agent._extract_agent = _Boom()  # type: ignore[assignment]
    try:
        with pytest.raises(RuntimeError, match="LLM_UNAVAILABLE"):
            await llm_agent.run_extract("x")
    finally:
        llm_agent.reset_extract_agent()
        llm_agent.reset_gate()


@pytest.mark.asyncio
async def test_run_extract_opens_breaker_on_5xx() -> None:
    """服务端错误经 run_extract 也要打开熔断。"""
    llm_agent.reset_gate()

    class _Err(Exception):
        status_code = 503

    class _Boom:
        async def run(self, *_a, **_kw):
            raise _Err("server error")

    llm_agent._extract_agent = _Boom()  # type: ignore[assignment]
    try:
        # Task 1：熔断阈值为配置化 `LLM_CIRCUIT_FAIL_THRESHOLD`（默认 5，窗口 60s）。
        # 需连续失败达到阈值才打开——这里连续触发 5 次。
        for _ in range(5):
            with pytest.raises(_Err):
                await llm_agent.run_extract("x")
        assert llm_agent.get_gate().circuit_open() is True
    finally:
        llm_agent.reset_extract_agent()
        llm_agent.reset_gate()


@pytest.mark.asyncio
async def test_run_extract_validation_error_does_not_open_breaker() -> None:
    """schema 校验失败属内容问题，不熔断（否则模型偶尔抽风会惩罚所有用户）。"""
    llm_agent.reset_gate()

    class _Boom:
        async def run(self, *_a, **_kw):
            raise ValueError("Exceeded maximum output retries")

    llm_agent._extract_agent = _Boom()  # type: ignore[assignment]
    try:
        with pytest.raises(ValueError):
            await llm_agent.run_extract("x")
        assert llm_agent.get_gate().circuit_open() is False
    finally:
        llm_agent.reset_extract_agent()
        llm_agent.reset_gate()


# ---------------- 2) 幂等降级淘汰索引 ----------------

def test_idem_local_ts_registers_entries(monkeypatch) -> None:
    """每次写入幂等条目都要登记时间戳，否则淘汰逻辑永远空转。

    注意：必须 patch `kv._client`（决定读写路径的底层），只 patch `available()`
    会让 set_ex 仍然写进真实 Redis，导致本用例在有 Redis 时污染真实键并失败。
    """
    from app.api.v1 import itinerary as itin
    from app.core import kv

    monkeypatch.setattr(kv, "_client", lambda: None)
    kv.reset_local()

    itin._idem_put(1, "k1", {"v": 1})
    itin._idem_put(1, "k2", {"v": 2})

    stamps = kv.get(itin._IDEM_TS_KEY)
    assert isinstance(stamps, dict)
    assert len(stamps) == 2
    assert itin._idem_key(1, "k1") in stamps


def test_idem_trim_evicts_oldest(monkeypatch) -> None:
    """超过上限时淘汰最旧条目（修复前 stamps 恒为空，永不淘汰）。"""
    from app.api.v1 import itinerary as itin
    from app.core import kv

    # patch 底层客户端而非 available()：否则 set_ex 仍会写真实 Redis
    monkeypatch.setattr(kv, "_client", lambda: None)
    monkeypatch.setattr(itin, "_IDEM_MAX_LOCAL", 2)
    kv.reset_local()

    for i in range(5):
        itin._idem_put(1, f"k{i}", {"v": i})

    stamps = kv.get(itin._IDEM_TS_KEY) or {}
    assert len(stamps) <= 2, f"应淘汰到上限 2，实际 {len(stamps)}"
    # 最新的应保留
    assert itin._idem_key(1, "k4") in stamps


# ---------------- 3) refresh 撤销必须落库 ----------------

def test_fake_session_rollback_discards_flush() -> None:
    """测试替身本身要能区分 flush 与 commit，否则测不出撤销被回滚。"""
    from tests.m8_fakes import FakeSession

    class _Row:
        id = 1
        refresh_jti = "current"

    row = _Row()
    db = FakeSession(row)
    db.commit()          # 快照: current
    row.refresh_jti = None
    db.flush()
    db.rollback()
    assert row.refresh_jti == "current", "flush 后 rollback 应丢弃改动"

    row.refresh_jti = None
    db.commit()
    db.rollback()
    assert row.refresh_jti is None, "commit 后 rollback 不应丢弃"


def test_refresh_reuse_uses_commit(monkeypatch) -> None:
    """端点复用分支必须 commit（flush 会被 get_db 的 rollback 吞掉）。"""
    import inspect

    from app.api.v1 import auth

    src = inspect.getsource(auth)
    i = src.find("refresh_token_reuse")
    assert i > 0
    seg = src[max(0, i - 600):i]
    assert "db.commit()" in seg, "撤销后应 commit 而非仅 flush"
    assert "db.flush()" not in seg.split("user.refresh_jti = None")[-1], \
        "撤销后不应只 flush（会被 rollback 回滚）"


# ---------------- 4) search_facts 参数一致性 ----------------

def test_search_keywords_same_for_guard_and_exec() -> None:
    """守卫与真实执行必须用同一份关键词（修复前守卫含 diet、执行只传 interests）。

    用**读文件**而不是 `inspect.getsource`：全量跑时其他测试会 monkeypatch
    `AgentFSM` 的方法（如 `test_m7_wiring` 替换 `_run_inner`），
    而 `inspect.getsource` 依赖 `__code__.co_firstlineno`，
    在模块被 patch/reload 后可能取到相邻方法的源码，导致这条断言假失败
    （实测：单独跑通过、全量跑失败）。读文件是稳定的。
    """
    import pathlib

    src = (pathlib.Path(__file__).resolve().parents[1] / "app" / "agent" / "fsm.py").read_text(
        encoding="utf-8"
    )
    start = src.index("async def _continue_after_slots(")
    # 截到下一个同级方法定义为止
    nxt = src.index("\n    def ", start + 10)
    body = src[start:nxt]

    assert "search_keywords" in body, "应抽出统一的关键词变量"
    # 守卫与执行都引用同一变量
    assert body.count("search_keywords") >= 3
    # 不应再出现"守卫含 diet、执行只传 interests"的不一致写法
    assert 'keywords=" ".join(slots.interests or [])' not in body
