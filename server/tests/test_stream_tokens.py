"""Task 3 真 token 流式（STREAM_TOKENS，默认关）测试。

覆盖：
- stream_complete 正常分片、拼接 == 原文、usage 回调记账；
- 渠道失败 / 空流 / 熔断 → RuntimeError(LLM_UNAVAILABLE)，供调用方回退；
- 已产出内容后中途失败 → 不换渠道重试（避免重复），抛异常交由调用方 replace 纠正；
- STREAM_TOKENS 关闭时：闲聊轨不调用流式接口（零回归）；
- STREAM_TOKENS 开启时：闲聊轨逐片发 explain_delta，异常回退非流式/完整 replace。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402


def _stub_settings(**over) -> object:
    base = dict(
        deepseek_api_key="k", litellm_model="", llm_timeout=5,
        llm_temperature=0.2, llm_max_concurrency=2,
        deepseek_base_url="https://x", deepseek_model="m",
        llm1_base_url="", llm1_api_key="", stream_tokens=False,
        explain_stream_min_ms=0, explain_stream_max_ms=0,
        # Task 1 新增配置面（假 settings 必须齐全）
        llm_read_timeout_s=20.0, llm_connect_timeout_s=5.0,
        llm_stream_idle_timeout_s=8.0, llm_stream_total_timeout_s=30.0,
        llm_max_retries=2, llm_retry_base_s=0.5, llm_retry_jitter_s=0.2,
        llm_circuit_fail_threshold=5, llm_circuit_window_s=60.0,
        llm_circuit_open_s=30.0, eval_isolate_budget=False,
        eval_llm_model="", eval_llm_base_url="", eval_llm_key="",
    )
    base.update(over)
    return type("_S", (), base)()


# ---------------- stream_complete ----------------

@pytest.mark.asyncio
async def test_stream_complete_yields_chunks_and_usage(monkeypatch) -> None:
    from pydantic_ai.models.test import TestModel

    from app.llm import agent as llm_agent

    llm_agent.reset_gate()
    fake_model = TestModel(custom_output_text="你好世界")
    # Task 1 后 stream_complete 走 get_channel_model(channel, timeout_s, stream=...)
    monkeypatch.setattr(llm_agent, "get_channel_model",
                        lambda channel, timeout_s, stream=False: fake_model)
    monkeypatch.setattr(llm_agent, "get_settings", lambda: _stub_settings())

    usages: list = []
    chunks = [c async for c in llm_agent.stream_complete(
        [{"role": "user", "content": "hi"}], on_usage=usages.append)]
    assert chunks, "应至少产出 1 片"
    assert "".join(chunks) == "你好世界"
    assert usages and usages[0].total_tokens > 0, "token 记账应回调 usage"


@pytest.mark.asyncio
async def test_stream_complete_empty_stream_raises(monkeypatch) -> None:
    """空流 → 视为失败，抛 RuntimeError(LLM_UNAVAILABLE) 供调用方回退。"""
    from pydantic_ai.models.test import TestModel

    from app.llm import agent as llm_agent

    llm_agent.reset_gate()
    monkeypatch.setattr(llm_agent, "get_channel_model",
                        lambda channel, timeout_s, stream=False: TestModel(custom_output_text=""))
    monkeypatch.setattr(llm_agent, "get_settings", lambda: _stub_settings())

    chunks: list[str] = []
    with pytest.raises(RuntimeError, match="LLM_UNAVAILABLE"):
        async for c in llm_agent.stream_complete([{"role": "user", "content": "hi"}]):
            chunks.append(c)
    assert chunks == []


@pytest.mark.asyncio
async def test_stream_complete_channel_failure_raises(monkeypatch) -> None:
    from app.llm import agent as llm_agent

    llm_agent.reset_gate()

    def _boom():
        raise RuntimeError("LLM_UNAVAILABLE: no key")

    def _boom(channel, timeout_s, stream=False):
        raise RuntimeError("LLM_UNAVAILABLE: no key")

    monkeypatch.setattr(llm_agent, "get_channel_model", _boom)
    monkeypatch.setattr(llm_agent, "get_settings", lambda: _stub_settings())

    with pytest.raises(RuntimeError, match="LLM_UNAVAILABLE"):
        [c async for c in llm_agent.stream_complete([{"role": "user", "content": "hi"}])]


@pytest.mark.asyncio
async def test_stream_complete_circuit_open_raises(monkeypatch) -> None:
    from app.llm import agent as llm_agent

    llm_agent.reset_gate()
    llm_agent.get_gate().open_break(60)
    monkeypatch.setattr(llm_agent, "get_settings", lambda: _stub_settings())
    try:
        with pytest.raises(RuntimeError, match="circuit open"):
            [c async for c in llm_agent.stream_complete([{"role": "user", "content": "hi"}])]
    finally:
        llm_agent.reset_gate()


@pytest.mark.asyncio
async def test_stream_complete_midway_failure_does_not_retry(monkeypatch) -> None:
    """已产出内容后失败：不再换渠道重试（避免重复输出），抛异常交调用方 replace。"""
    from app.llm import agent as llm_agent

    llm_agent.reset_gate()
    monkeypatch.setattr(llm_agent, "get_channel_model",
                        lambda channel, timeout_s, stream=False: object())
    monkeypatch.setattr(llm_agent, "get_settings", lambda: _stub_settings())

    calls = {"n": 0}

    async def fake_stream_once(model, messages, *, temperature, max_tokens, on_usage=None,
                               timeout_s=30.0):
        calls["n"] += 1
        if calls["n"] == 1:
            yield "部分"
            raise RuntimeError("connection dropped")
        yield "完整重试"

    monkeypatch.setattr(llm_agent, "_stream_once", fake_stream_once)

    got: list[str] = []
    with pytest.raises(RuntimeError, match="LLM_UNAVAILABLE"):
        async for c in llm_agent.stream_complete([{"role": "user", "content": "hi"}]):
            got.append(c)
    assert got == ["部分"]
    assert calls["n"] == 1, "已产出内容后不得再换渠道重试"


# ---------------- fsm._run_travel_chat 流式接入 ----------------

class _Conv:
    def __init__(self, slots=None):
        self.id = 1
        self.user_id = None
        self.guest_id = "g"
        self.title = "x"
        self.ask_round = 0
        self.slots = slots or {"locale": "zh-CN"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


def _enable_stream(monkeypatch) -> None:
    from app.agent import fsm as fsm_mod

    monkeypatch.setattr(fsm_mod, "get_settings", lambda: _stub_settings(stream_tokens=True))


@pytest.mark.asyncio
async def test_stream_flag_off_never_calls_stream(monkeypatch) -> None:
    """默认关闭：闲聊轨走 Task 2 非流式分段，不触碰流式接口（零回归）。"""
    from app.agent import chat_qa
    from app.agent.fsm import AgentFSM

    called = {"stream": False}

    async def fake_answer(text, **kwargs):
        return "12 月的桂林早晚偏冷，带一件轻薄羽绒服就够了。", None

    async def fake_stream(*a, **k):
        called["stream"] = True
        yield "不应被调用"

    monkeypatch.setattr(chat_qa, "answer_travel_question", fake_answer)
    monkeypatch.setattr(chat_qa, "stream_travel_question", fake_stream)

    fsm = AgentFSM(None, _Conv({"locale": "zh-CN", "destination": ["桂林"]}), anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "需要带羽绒服吗"})]

    assert called["stream"] is False, "开关关闭时不得调用流式接口"
    joined = "".join(e["data"]["text"] for e in events if e["event"] == "explain_delta")
    assert "羽绒服" in joined
    done = next(e for e in events if e["event"] == "done")
    assert done["data"]["answer_source"] == "llm_chat"


@pytest.mark.asyncio
async def test_stream_flag_on_chat_streams_deltas(monkeypatch) -> None:
    from app.agent import chat_qa
    from app.agent.fsm import AgentFSM

    _enable_stream(monkeypatch)

    async def fake_stream(text, **kwargs):
        for part in ("12 月", "的桂林", "早晚偏冷。", "带羽绒服。"):
            yield part

    monkeypatch.setattr(chat_qa, "stream_travel_question", fake_stream)

    fsm = AgentFSM(None, _Conv({"locale": "zh-CN", "destination": ["桂林"]}), anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "需要带羽绒服吗"})]
    names = [e["event"] for e in events]
    parts = [e["data"]["text"] for e in events if e["event"] == "explain_delta"]
    assert "".join(parts) == "12 月的桂林早晚偏冷。带羽绒服。"
    assert parts and all((e["data"].get("purpose") == "chat") for e in events if e["event"] == "explain_delta")
    assert names[-1] == "done"
    done = next(e for e in events if e["event"] == "done")
    assert done["data"]["answer_source"] == "llm_chat"
    assert not any(e["event"] == "ask" for e in events)


@pytest.mark.asyncio
async def test_stream_flag_on_midway_failure_replaces_with_full_answer(monkeypatch) -> None:
    """已发出部分 token 后失败 → 用非流式完整答案 replace 纠正（不重复、不留半截）。"""
    from app.agent import chat_qa
    from app.agent.fsm import AgentFSM

    _enable_stream(monkeypatch)

    async def fake_stream(text, **kwargs):
        yield "部分"
        raise RuntimeError("connection dropped")

    async def fake_answer(text, **kwargs):
        return "完整答案：带一件外套。", None

    monkeypatch.setattr(chat_qa, "stream_travel_question", fake_stream)
    monkeypatch.setattr(chat_qa, "answer_travel_question", fake_answer)

    fsm = AgentFSM(None, _Conv({"locale": "zh-CN"}), anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "需要带羽绒服吗"})]
    deltas = [e for e in events if e["event"] == "explain_delta"]
    assert deltas and deltas[0]["data"]["text"] == "部分"
    assert deltas[-1]["data"].get("replace") is True, "应有一个 replace 事件纠正"
    assert deltas[-1]["data"]["text"] == "完整答案：带一件外套。"
    done = next(e for e in events if e["event"] == "done")
    assert done["data"]["answer_source"] == "llm_chat"


@pytest.mark.asyncio
async def test_stream_flag_on_immediate_failure_falls_back_task2(monkeypatch) -> None:
    """尚未发出任何 token 即失败 → 走 Task 2 非流式分段，与开关关闭一致。"""
    from app.agent import chat_qa
    from app.agent.fsm import AgentFSM

    _enable_stream(monkeypatch)

    async def fake_stream(text, **kwargs):
        raise RuntimeError("no stream")
        yield  # pragma: no cover

    async def fake_answer(text, **kwargs):
        return "完整答案：带一件外套。", None

    monkeypatch.setattr(chat_qa, "stream_travel_question", fake_stream)
    monkeypatch.setattr(chat_qa, "answer_travel_question", fake_answer)

    fsm = AgentFSM(None, _Conv({"locale": "zh-CN"}), anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "需要带羽绒服吗"})]
    deltas = [e for e in events if e["event"] == "explain_delta"]
    assert deltas and all(not e["data"].get("replace") for e in deltas)
    assert "".join(e["data"]["text"] for e in deltas) == "完整答案：带一件外套。"
    done = next(e for e in events if e["event"] == "done")
    assert done["data"]["answer_source"] == "llm_chat"
