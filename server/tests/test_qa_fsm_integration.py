"""问答轨任务 6/8：多步自主图总装、槽位不变、trace、done 标记单测。"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import qa_graph  # noqa: E402
from app.agent.fsm import AgentFSM  # noqa: E402
from app.core import kv  # noqa: E402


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


def _clear_qa_keys() -> None:
    kv.reset_local()
    client = kv._client()
    if client is not None:
        try:
            for prefix in ("qa:v1:*", "route:v1:*", "weather:v1:*", "qa_plan:v1:*"):
                keys = client.keys(prefix)
                if keys:
                    client.delete(*keys)
        except Exception:
            pass


@pytest.fixture(autouse=True)
def _reset_kv():
    _clear_qa_keys()
    yield
    _clear_qa_keys()


@pytest.mark.asyncio
async def test_qa_hit_yields_answer_and_keeps_state(monkeypatch) -> None:
    """问答命中：答案 + 出处 + 拉回；槽位摘要与追问轮次完全不变。"""
    from app.agent.qa_graph import QaOutcome

    async def fake_run_qa(**kwargs):
        return QaOutcome(
            text="西街全天开放",
            citations=["西街全天可自由出入。"],
            source="阳朔县政府",
            answer_source="fact_records",
            plan=["fact_hours"],
        )

    monkeypatch.setattr(qa_graph, "run_qa", fake_run_qa)

    conv = _Conv({"locale": "zh-CN", "destination": ["阳朔"]})
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "西街几点开门"})]

    # 伪流式分片后，整句被切成小片；拼接后校验完整答案（Task 2 验收口径）。
    joined = "".join(e["data"]["text"] for e in events if e["event"] == "explain_delta")
    assert "西街全天开放" in joined
    assert "西街全天可自由出入" in joined, "出处只取工具引用"
    assert "直接回答" in joined, "拉回语"
    assert not [e for e in events if e["event"] == "ask"], "问答轨不重发追问卡"
    assert not [e for e in events if e["event"] == "warning"]
    done = next(e for e in events if e["event"] == "done")
    assert done["data"]["answer_source"] == "fact_records"
    assert conv.slots == {"locale": "zh-CN", "destination": ["阳朔"]}
    assert conv.ask_round == 0
    # trace 能看到这一跳（图产出 answer_source）
    assert any(s["name"] == "qa:fact_records" for s in fsm.runner.trace.steps)


@pytest.mark.asyncio
async def test_qa_miss_static_fallback_no_warning(monkeypatch) -> None:
    """台账没有的景点 → 静态兜底、无警告；槽位/轮次不变。"""
    from app.agent.qa_graph import QaOutcome

    async def fake_run_qa(**kwargs):
        return QaOutcome()  # 无任何结果

    monkeypatch.setattr(qa_graph, "run_qa", fake_run_qa)

    conv = _Conv({"locale": "zh-CN"})
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "象鼻山几点开门"})]
    done = next(e for e in events if e["event"] == "done")
    assert done["data"]["clarification_key"] == "clarify.chat.plan_chitchat"
    assert done["data"]["answer_source"] == "none"
    assert not any(e["event"] == "warning" for e in events)
    assert conv.slots == {"locale": "zh-CN"}
    assert conv.ask_round == 0


@pytest.mark.asyncio
async def test_qa_low_confidence_uses_fallback(monkeypatch) -> None:
    """低置信度/规划不出 → tool 为空 → 静态兜底，无 warning。"""
    from app.agent.qa_graph import QaOutcome

    async def fake_run_qa(**kwargs):
        return QaOutcome()

    monkeypatch.setattr(qa_graph, "run_qa", fake_run_qa)

    conv = _Conv({"locale": "zh-CN"})
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "西街适合老人吗"})]
    done = next(e for e in events if e["event"] == "done")
    assert done["data"]["clarification_key"] == "clarify.chat.plan_chitchat"
    assert not any(e["event"] == "warning" for e in events)


@pytest.mark.asyncio
async def test_qa_fast_path_skips_plan_llm(monkeypatch) -> None:
    """规则命中工具时走单跳快路径，不调用规划 LLM（fast_tool 透传）。"""
    from app.agent.qa_graph import QaOutcome

    seen: dict = {}

    async def fake_run_qa(**kwargs):
        seen.update(kwargs)
        return QaOutcome(text="x", answer_source="fact_hours")

    monkeypatch.setattr(qa_graph, "run_qa", fake_run_qa)

    conv = _Conv({"locale": "zh-CN", "destination": ["桂林市"]})
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    [ev async for ev in fsm.run({"text": "西街几点开门"})]
    # 「几点开门」命中 fact_hours 规则 → 作为 fast_tool 传入，跳过规划 LLM
    assert seen.get("fast_tool") == "fact_hours"
    assert "fact_hours" in seen.get("fast_args", {}).get("poi", "") or seen.get("fast_args")
