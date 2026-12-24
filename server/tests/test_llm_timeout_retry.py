"""Task 1：LLM 超时/重试/退避/熔断/降级链 单测（fake，不真联网）。

覆盖：
- 超时/429/5xx 重试，400 不重试，重试耗尽抛错；
- 重试整体受场景超时上限约束（RAG 不拖过设定上限）；
- 熔断打开/半开恢复；
- 预算只在真实调用计数（重试也计），评测隔离模式不计数；
- env 覆盖生效；超时真正落到 httpx 客户端。
"""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402


def _http_err(status: int) -> Exception:
    """构造带 status_code 的异常（须继承 BaseException 才能 raise）。"""

    class _E(Exception):
        pass

    _E.status_code = status
    return _E()


def _settings(**kw) -> SimpleNamespace:
    base = dict(
        llm_read_timeout_s=20.0, llm_connect_timeout_s=5.0,
        llm_stream_idle_timeout_s=8.0, llm_stream_total_timeout_s=30.0,
        llm_max_retries=2, llm_retry_base_s=0.0, llm_retry_jitter_s=0.0,
        llm_circuit_fail_threshold=5, llm_circuit_window_s=60.0,
        llm_circuit_open_s=30.0, eval_isolate_budget=False,
        litellm_model="", eval_llm_model="", eval_llm_base_url="", eval_llm_key="",
        deepseek_base_url="https://api.example.com", deepseek_model="m",
        deepseek_api_key="k", llm1_base_url="", llm1_api_key="",
        anon_llm_daily_budget=100, user_llm_daily_budget=100,
        llm_timeout=20, llm_max_concurrency=4, llm_temperature=0.3,
    )
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture(autouse=True)
def _reset_gate():
    from app.llm import agent as a

    a.reset_gate()
    a.reset_models()
    yield
    a.reset_gate()
    a.reset_models()


def _fake_channel_model(monkeypatch, **kw):
    """屏蔽真实模型构造，返回假模型对象（`model_name` 供日志）。"""
    from app.llm import agent as a

    model = SimpleNamespace(model_name="fake-model")
    monkeypatch.setattr(a, "get_channel_model", lambda channel, timeout_s, stream=False: model)
    return model


# ------------------------------------------------------------------ 纯函数
def test_retryable_and_error_kind() -> None:
    import httpx

    from app.llm import agent as a

    class _H:
        status_code = 429

    class _S:
        status_code = 500

    class _C:
        status_code = 400

    assert a._is_retryable(httpx.ReadTimeout("x")) is True
    assert a._is_retryable(httpx.ConnectError("x")) is True
    assert a._is_retryable(_H()) is True
    assert a._is_retryable(_S()) is True
    assert a._is_retryable(_C()) is False
    assert a._error_kind(httpx.ReadTimeout("x")) == "timeout"
    assert a._error_kind(_H()) == "rate_limit"
    assert a._error_kind(_S()) == "server"
    assert a._error_kind(_C()) == "client"


# ------------------------------------------------------------------ 重试
@pytest.mark.asyncio
async def test_timeout_retries_then_success(monkeypatch) -> None:
    from app.llm import agent as a

    _fake_channel_model(monkeypatch)
    monkeypatch.setattr(a, "get_settings", lambda: _settings())
    calls: list[int] = []
    seen_timeouts: list[float] = []

    async def fake_once(m, messages, *, json_mode, temperature, max_tokens, timeout_s):
        calls.append(1)
        seen_timeouts.append(timeout_s)
        if len(calls) == 1:
            raise asyncio.TimeoutError("read timeout")
        return "ok", a.Usage(1, 1, 2)

    monkeypatch.setattr(a, "_complete_once", fake_once)
    text, usage = await a.complete([{"role": "user", "content": "hi"}], timeout_s=15.0)
    assert text == "ok"
    assert len(calls) == 2, "超时应重试一次后成功"
    assert usage.total_tokens == 2
    assert seen_timeouts[-1] <= 15.0


@pytest.mark.asyncio
async def test_429_and_500_retry(monkeypatch) -> None:
    from app.llm import agent as a

    _fake_channel_model(monkeypatch)
    monkeypatch.setattr(a, "get_settings", lambda: _settings())
    attempts = {"n": 0}

    class _E(Exception):
        status_code = 429

    class _E5(Exception):
        status_code = 500

    async def fake_once(m, messages, *, json_mode, temperature, max_tokens, timeout_s):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise _E()
        if attempts["n"] == 2:
            raise _E5()
        return "ok", a.Usage(1, 1, 2)

    monkeypatch.setattr(a, "_complete_once", fake_once)
    await a.complete([{"role": "user", "content": "hi"}], timeout_s=20.0)
    assert attempts["n"] == 3, "429 与 500 各重试一次后成功"


@pytest.mark.asyncio
async def test_400_not_retried(monkeypatch) -> None:
    from app.llm import agent as a

    _fake_channel_model(monkeypatch)
    monkeypatch.setattr(a, "get_settings", lambda: _settings())
    attempts = {"n": 0}

    class _E(Exception):
        status_code = 400

    async def fake_once(m, messages, *, json_mode, temperature, max_tokens, timeout_s):
        attempts["n"] += 1
        raise _E()

    monkeypatch.setattr(a, "_complete_once", fake_once)
    with pytest.raises(RuntimeError) as ei:
        await a.complete([{"role": "user", "content": "hi"}], timeout_s=20.0)
    assert "LLM_UNAVAILABLE" in str(ei.value)
    assert attempts["n"] == 1, "4xx 不重试"


@pytest.mark.asyncio
async def test_retries_exhausted_raises(monkeypatch) -> None:
    from app.llm import agent as a

    _fake_channel_model(monkeypatch)
    monkeypatch.setattr(a, "get_settings", lambda: _settings(llm_max_retries=2))
    attempts = {"n": 0}

    class _E(Exception):
        status_code = 429

    async def fake_once(m, messages, *, json_mode, temperature, max_tokens, timeout_s):
        attempts["n"] += 1
        raise _E()

    monkeypatch.setattr(a, "_complete_once", fake_once)
    with pytest.raises(RuntimeError):
        await a.complete([{"role": "user", "content": "hi"}], timeout_s=20.0)
    assert attempts["n"] == 3, "重试耗尽：1 次原始 + 2 次重试"


# ------------------------------------------------------------------ 超时上限
@pytest.mark.asyncio
async def test_rag_timeout_bounded(monkeypatch) -> None:
    """重试整体受场景超时上限约束，RAG 不得拖过设定上限。"""
    from app.llm import agent as a

    _fake_channel_model(monkeypatch)
    monkeypatch.setattr(a, "get_settings", lambda: _settings(llm_max_retries=5))

    async def slow_once(m, messages, *, json_mode, temperature, max_tokens, timeout_s):
        await asyncio.sleep(30)
        return "ok", a.Usage()

    monkeypatch.setattr(a, "_complete_once", slow_once)
    t0 = asyncio.get_running_loop().time()
    with pytest.raises(RuntimeError):
        await a.complete([{"role": "user", "content": "hi"}], timeout_s=1.0)
    elapsed = asyncio.get_running_loop().time() - t0
    assert elapsed < 3.0, f"应在场景超时上限附近放弃，实际 {elapsed:.2f}s"


@pytest.mark.asyncio
async def test_timeout_propagates_to_http_client(monkeypatch) -> None:
    """超时真正落到 httpx 客户端（建连/读），不是只有外层 wait_for。"""
    from app.llm import agent as a

    c = a._get_http_client(connect=5.0, read=15.0, idle=8.0, total=30.0)
    assert c.timeout.connect == pytest.approx(5.0)
    assert c.timeout.read == pytest.approx(15.0)
    assert a._get_http_client(connect=5.0, read=15.0, idle=8.0, total=30.0) is c, "同档位复用"


# ------------------------------------------------------------------ 熔断
@pytest.mark.asyncio
async def test_circuit_opens_and_half_open_recovers(monkeypatch) -> None:
    from app.llm import agent as a

    _fake_channel_model(monkeypatch)
    # 窗口取 0.5s（0.05s 在高负载下时序 flaky）：打开→过期→半开的节奏更稳。
    st = _settings(llm_max_retries=0, llm_circuit_fail_threshold=3, llm_circuit_open_s=0.5)
    monkeypatch.setattr(a, "get_settings", lambda: st)

    class _E(Exception):
        status_code = 429

    async def fake_once(m, messages, *, json_mode, temperature, max_tokens, timeout_s):
        raise _E()

    monkeypatch.setattr(a, "_complete_once", fake_once)
    for _ in range(3):
        with pytest.raises(RuntimeError):
            await a.complete([{"role": "user", "content": "hi"}], timeout_s=5.0)
    assert a._gate.circuit_open(), "连续失败达阈值应打开熔断"
    assert not a._gate._allow(), "熔断打开期间不放行"

    import time as _t

    _t.sleep(0.55)  # 等熔断窗口过期 → 半开
    assert a._gate._allow(), "熔断窗口过期后应半开放行探测"

    async def ok_once(m, messages, *, json_mode, temperature, max_tokens, timeout_s):
        return "ok", a.Usage(1, 1, 2)

    monkeypatch.setattr(a, "_complete_once", ok_once)
    text, _ = await a.complete([{"role": "user", "content": "hi"}], timeout_s=5.0)
    assert text == "ok"
    assert not a._gate.circuit_open(), "半开探测成功应关闭熔断"


# ------------------------------------------------------------------ 预算计数
@pytest.mark.asyncio
async def test_budget_counted_on_each_attempt(monkeypatch) -> None:
    from app.llm import agent as a

    _fake_channel_model(monkeypatch)
    monkeypatch.setattr(a, "get_settings", lambda: _settings(llm_max_retries=2))
    counts: list[tuple[bool, int]] = []
    monkeypatch.setattr(a, "record_llm_call",
                        lambda *, anon, user_id: counts.append((anon, user_id)))

    class _E(Exception):
        status_code = 500

    async def fake_once(m, messages, *, json_mode, temperature, max_tokens, timeout_s):
        raise _E()

    monkeypatch.setattr(a, "_complete_once", fake_once)
    with pytest.raises(RuntimeError):
        await a.complete([{"role": "user", "content": "hi"}], timeout_s=5.0,
                         anon=True, user_id=None)
    assert len(counts) == 3, "每次真实调用（含重试）都计一次"


@pytest.mark.asyncio
async def test_eval_isolate_budget_not_counted(monkeypatch) -> None:
    from app.llm import agent as a

    _fake_channel_model(monkeypatch)
    monkeypatch.setattr(a, "get_settings",
                        lambda: _settings(llm_max_retries=0, eval_isolate_budget=True))
    counted = []
    monkeypatch.setattr(a, "record_llm_call",
                        lambda *, anon, user_id: counted.append(1))

    async def fake_once(m, messages, *, json_mode, temperature, max_tokens, timeout_s):
        return "ok", a.Usage()

    monkeypatch.setattr(a, "_complete_once", fake_once)
    await a.complete([{"role": "user", "content": "hi"}], timeout_s=5.0)
    assert counted == [], "评测隔离模式下不计数"


def test_record_llm_call_respects_isolation(monkeypatch) -> None:
    """Task 2：record_llm_call 直接调用时也受隔离开关约束。"""
    from app.core import quota
    from app.llm import agent as a

    counted = []
    monkeypatch.setattr(quota, "daily_incr", lambda key, amount=1: counted.append(key) or 1)
    # 关隔离：计数
    monkeypatch.setattr(a, "get_settings", lambda: _settings(eval_isolate_budget=False))
    a.record_llm_call(anon=True, user_id=None)
    assert counted and counted[0].startswith("anon:llm:"), counted
    # 开隔离：不计数
    monkeypatch.setattr(a, "get_settings", lambda: _settings(eval_isolate_budget=True))
    counted.clear()
    a.record_llm_call(anon=True, user_id=None)
    assert counted == [], "隔离模式下 record_llm_call 不计数"


# ------------------------------------------------------------------ REAct 总超时
@pytest.mark.asyncio
async def test_react_total_timeout_falls_back(monkeypatch) -> None:
    """REACT 总超时触发规则单跳兜底，不得挂死。"""
    from app.agent import qa_graph as qg

    monkeypatch.setattr(qg, "get_settings",
                        lambda: SimpleNamespace(react_total_timeout_s=0.2))

    class _FakeGraph:
        async def ainvoke(self, state):
            await asyncio.sleep(30)
            return {}

    monkeypatch.setattr(qg, "build_react_agent", lambda **kw: _FakeGraph())
    t0 = asyncio.get_running_loop().time()
    outcome = await qg.run_qa(text="hi", locale="zh-CN", db=None, model=object(),
                              history=[], memories="")
    elapsed = asyncio.get_running_loop().time() - t0
    assert elapsed < 5.0, f"总超时兜底不得挂死，实际 {elapsed:.2f}s"
    assert any(t.get("detail") == "total_timeout_fallback" for t in outcome.trace), outcome.trace


# ------------------------------------------------------------------ env 覆盖
def test_env_overrides_config(monkeypatch) -> None:
    """env 覆盖生效：用独立 Settings 实例验证解析，不污染全局单例。"""
    from app.core import config as cfg

    for k, v in {
        "APP_SECRET": "x" * 40,
        "DATABASE_URL": "sqlite:///:memory:",
        "REDIS_URL": "redis://localhost:1/0",
        "LLM_MAX_RETRIES": "7",
        "LLM_CONNECT_TIMEOUT_S": "9",
        "RAG_LLM_TIMEOUT_S": "11",
        "EVAL_LLM_MODEL": "stable-model",
        "EVAL_LLM_BASE_URL": "https://stable.example/v1",
        "EVAL_LLM_KEY": "evalkey",
        "EVAL_ISOLATE_BUDGET": "true",
    }.items():
        monkeypatch.setenv(k, v)

    s = cfg.Settings()
    assert s.llm_max_retries == 7
    assert s.llm_connect_timeout_s == 9.0
    assert s.rag_llm_timeout_s == 11.0
    assert s.eval_llm_model == "stable-model"
    assert s.eval_llm_base_url == "https://stable.example/v1"
    assert s.eval_llm_key == "evalkey"
    assert s.eval_isolate_budget is True
