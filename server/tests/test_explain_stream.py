"""Task 2 伪流式 + 过程进度的专项测试。

覆盖：
- `stream_explain` 分片拼接 == 原文；片间有延时（可调）；空文本/短文本行为；
- 事件只含 `explain_delta`，data 只带 text（+ 可选 purpose）；
- qa_graph 进度回调：首个工具前发 state(RETRIEVE)，每个工具发 tool 事件；
- fsm._run_qa 转发进度：工具阶段先出 state/tool，再出 explain_delta，最后 done。
"""
from __future__ import annotations

import contextlib
import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.explain_stream import chunk_text, stream_explain  # noqa: E402

# ---------------- stream_explain ----------------

@pytest.mark.asyncio
async def test_stream_explain_concatenates_to_original() -> None:
    text = "西街全天开放，从早到晚都能逛，夜间也很热闹。"
    events = [ev async for ev in stream_explain(text, min_ms=0, max_ms=0)]
    assert [e["event"] for e in events] == ["explain_delta"] * len(events)
    assert "".join(e["data"]["text"] for e in events) == text


@pytest.mark.asyncio
async def test_stream_explain_slices_small() -> None:
    text = "一二三四五六七八九十"
    events = [ev async for ev in stream_explain(text, size=3, min_ms=0, max_ms=0)]
    assert len(events) >= 3
    assert all(len(e["data"]["text"]) <= 3 for e in events)


@pytest.mark.asyncio
async def test_stream_explain_empty_text_yields_one_event() -> None:
    """空文本仍发一个空片（与既有 _chunk 口径一致，保证前端有事件可挂）。"""
    events = [ev async for ev in stream_explain("", min_ms=0, max_ms=0)]
    assert len(events) == 1
    assert events[0]["data"]["text"] == ""


@pytest.mark.asyncio
async def test_stream_explain_passes_purpose() -> None:
    events = [ev async for ev in stream_explain("abc", purpose="explain", min_ms=0, max_ms=0)]
    assert events[0]["data"]["purpose"] == "explain"


@pytest.mark.asyncio
async def test_stream_explain_sleeps_between_chunks() -> None:
    """片间有延时（不阻塞事件循环，但总时长受控）。"""
    import time

    text = "一二三四五六七八九十一二三四五六七八九十"
    t0 = time.monotonic()
    [ev async for ev in stream_explain(text, min_ms=200, max_ms=200)]
    elapsed = time.monotonic() - t0
    assert elapsed >= 0.15, "分片之间应有节奏，不能瞬时刷完"


def test_chunk_text_basic() -> None:
    assert chunk_text("abcdef", 3) == ["abc", "def"]
    assert chunk_text("", 3) == [""]


# ---------------- 进度回调（qa_graph） ----------------

@pytest.mark.asyncio
async def test_react_progress_emits_state_then_tools() -> None:
    """工具被调用时：首个工具前发 state(RETRIEVE)，之后每个工具发 tool 事件。"""
    from app.agent import qa_graph

    seen: list[tuple[str, dict]] = []

    async def _on_progress(kind: str, payload: dict) -> None:
        seen.append((kind, payload))

    # 直接验证 _make_react_tools 的进度行为：构造工具并手动触发一次调用。
    collector: dict = {"calls": 0, "tools": []}
    tools = qa_graph._make_react_tools(None, "zh-CN", collector, on_progress=_on_progress)
    # 只关心事件序列：进度在工具执行前已发出，执行本身（db=None）成功与否不影响断言。
    tool = tools[0]
    with contextlib.suppress(Exception):
        await tool.ainvoke({})

    kinds = [k for k, _ in seen]
    assert kinds[0] == "state" and seen[0][1].get("state") == "RETRIEVE"
    assert "tool" in kinds


@pytest.mark.asyncio
async def test_react_progress_none_callback_no_error() -> None:
    """无回调时工具照常构造与调用，不因进度缺失报错。"""
    from app.agent import qa_graph

    collector: dict = {"calls": 0, "tools": []}
    tools = qa_graph._make_react_tools(None, "zh-CN", collector)
    assert len(tools) > 0


# ---------------- fsm._run_qa 进度转发 ----------------

@pytest.mark.asyncio
async def test_qa_run_forwards_progress_before_answer(monkeypatch) -> None:
    """工具阶段先出 state/tool，再出 explain_delta，最后 done（事件名只含 11 种）。"""
    from app.agent import qa_graph
    from app.agent.fsm import AgentFSM

    async def fake_run_qa(**kwargs):
        # 模拟 run_qa 内部通过 on_progress 发进度，再返回结果。
        on_progress = kwargs.get("on_progress")
        if on_progress:
            await on_progress("state", {"state": "RETRIEVE"})
            await on_progress("tool", {"name": "fact_hours", "status": "ok"})
        return qa_graph.QaOutcome(text="西街全天开放", answer_source="fact_records")

    monkeypatch.setattr(qa_graph, "run_qa", fake_run_qa)

    class _Conv:
        id = 1
        user_id = None
        guest_id = "g"
        title = "x"
        ask_round = 0
        slots = {"locale": "zh-CN"}
        session_generation = 1
        session_state_version = 1
        active_state = "EXTRACT"
        last_active_at = None

    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "西街几点开门"})]
    names = [e["event"] for e in events]
    # 进度（state/tool）必须出现在 explain_delta 之前，done 在最后。
    assert names[0] == "state"
    assert "tool" in names
    assert names.index("tool") < names.index("explain_delta")
    assert names[-1] == "done"
    # 拼接后的完整答案
    joined = "".join(e["data"]["text"] for e in events if e["event"] == "explain_delta")
    assert "西街全天开放" in joined
