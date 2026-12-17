"""问答轨 ReAct 智能体（LangChain create_react_agent）单测。

覆盖：
- 预算耗尽 / 无模型 → 退化为规则单跳（不调 LLM、不烧钱）；
- 工具包装：调用记录进 collector、出处随工具收集、超次数截断；
- 多轮上下文：历史从 DB 读取、注入提示；
- ReAct 循环：假模型先调工具、再综合出自然语言回答，带出处。
"""
from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402

from app.agent import qa_graph, qa_tools  # noqa: E402
from app.core import kv  # noqa: E402


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def limit(self, n):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeDB:
    def __init__(self, rows=None, pois=None, messages=None):
        self.rows = rows or []
        self.pois = pois or []
        self.messages = messages or []

    def query(self, model):
        if model.__name__ == "Message":
            return _FakeQuery(self.messages)
        if model.__name__ == "FactRecord":
            return _FakeQuery(self.rows)
        return _FakeQuery(self.pois)

    def get(self, model, ident):
        return None


def _make_fact(**kw):
    from datetime import datetime, timedelta, timezone

    v = dict(
        id=1, fact_key="poi:1:hours", category="hours", poi_id=1,
        question="西街开放时间", answer_text="全天开放", answer_value={},
        source_id=1, source_quote="西街全天可自由出入。", locator="正文",
        fetched_at=datetime.now(timezone.utc) - timedelta(days=1),
        valid_until=None, status="active", conflict_group=None,
        verified_level="A", constraint_grade="reference",
        search_tokens="西街 开放", translations={},
    )
    v.update(kw)
    return SimpleNamespace(**v)


def _make_poi(**kw):
    v = dict(id=1, name_zh="西街", status="active", category="scenic")
    v.update(kw)
    return SimpleNamespace(**v)


class _ScriptedChatModel(BaseChatModel):
    """脚本化假聊天模型：按队列依次返回 AIMessage，支持 bind_tools，驱动 ReAct 循环。"""

    replies: list = []

    def __init__(self, replies: list[AIMessage], **kwargs: Any) -> None:
        super().__init__(replies=list(replies), **kwargs)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # type: ignore[override]
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # type: ignore[override]
        msg = self.replies.pop(0) if self.replies else AIMessage(content="（无更多回复）")
        return ChatResult(generations=[ChatGeneration(message=msg)])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):  # type: ignore[override]
        return self._generate(messages, stop, run_manager, **kwargs)


def _fake_model(*replies: AIMessage) -> _ScriptedChatModel:
    return _ScriptedChatModel(list(replies))


@pytest.fixture(autouse=True)
def _reset_kv():
    kv.reset_local()
    client = kv._client()
    if client is not None:
        for prefix in ("qa_plan:v1:*", "qa:v1:*", "route:v1:*"):
            for k in (client.keys(prefix) or []):
                client.delete(k)
    yield


# ---------------- 预算耗尽 / 无模型 → 规则单跳 ----------------

@pytest.mark.asyncio
async def test_budget_exhausted_falls_back_to_rule_single_hop(monkeypatch) -> None:
    """预算耗尽 → 不调 LLM，规则命中工具单跳。"""
    db = _FakeDB()
    monkeypatch.setattr(
        qa_tools, "execute",
        lambda tool, args, *, db, locale: qa_tools.Answer(
            text="全天开放", answer_source="fact_records"),
    )
    out = await qa_graph.run_qa(
        text="西街几点开门", locale="zh-CN", db=db,
        budget_exhausted=lambda: True,
    )
    assert out.plan == ["fact_hours"]
    assert out.answer_source == "fact_records"
    assert out.text == "全天开放"


@pytest.mark.asyncio
async def test_no_model_falls_back_to_rule_single_hop(monkeypatch) -> None:
    """无可用模型（仅注入 llm_complete）→ 规则单跳，保证总有回答。"""
    db = _FakeDB()
    monkeypatch.setattr(
        qa_tools, "execute",
        lambda tool, args, *, db, locale: qa_tools.Answer(
            text="t", answer_source=tool),
    )
    out = await qa_graph.run_qa(
        text="西街几点开门", locale="zh-CN", db=db,
        llm_complete=lambda *a, **k: None,
    )
    assert out.plan == ["fact_hours"]


# ---------------- 工具包装与 collector ----------------

@pytest.mark.asyncio
async def test_react_tools_record_citations_and_sources(monkeypatch) -> None:
    """调用工具时，出处/来源/工具名都记进 collector。"""
    collector: dict[str, Any] = {"calls": 0, "tools": [], "citations": [],
                                 "sources": [], "answer_sources": []}
    db = _FakeDB()
    monkeypatch.setattr(
        qa_tools, "execute",
        lambda tool, args, *, db, locale: qa_tools.Answer(
            text="西街全天开放", citations=["西街全天可自由出入。"],
            source="阳朔县政府", answer_source="fact_records"),
    )
    tools = qa_graph._make_react_tools(db, "zh-CN", collector)
    by_name = {t.name: t for t in tools}
    assert set(by_name) == set(qa_graph._TOOL_DESC)
    # 工具返回的是可 await 的 coroutine 工具
    result = await by_name["fact_hours"].ainvoke({"poi": "西街"})
    assert "全天开放" in result
    assert collector["tools"] == ["fact_hours"]
    assert collector["citations"] == ["西街全天可自由出入。"]
    assert collector["sources"] == ["阳朔县政府"]
    assert collector["answer_sources"] == ["fact_records"]


@pytest.mark.asyncio
async def test_react_tool_returns_no_result_when_empty(monkeypatch) -> None:
    """工具无结果 → 返回「未查到可靠信息」，不抛异常。"""
    collector: dict[str, Any] = {"calls": 0, "tools": [], "citations": [],
                                 "sources": [], "answer_sources": []}
    monkeypatch.setattr(qa_tools, "execute", lambda *a, **k: None)
    tools = qa_graph._make_react_tools(_FakeDB(), "zh-CN", collector)
    by_name = {t.name: t for t in tools}
    result = await by_name["fact_hours"].ainvoke({"poi": "象鼻山"})
    assert result == qa_graph._NO_RESULT


@pytest.mark.asyncio
async def test_react_tool_stops_after_max_calls(monkeypatch) -> None:
    """超过最大调用次数 → 返回收尾提示，逼 LLM 停止调工具。"""
    collector: dict[str, Any] = {"calls": 0, "tools": [], "citations": [],
                                 "sources": [], "answer_sources": []}
    monkeypatch.setattr(
        qa_tools, "execute",
        lambda tool, args, *, db, locale: qa_tools.Answer(text="t", answer_source=tool),
    )
    tools = qa_graph._make_react_tools(_FakeDB(), "zh-CN", collector)
    by_name = {t.name: t for t in tools}
    for _ in range(qa_graph.REACT_MAX_TOOL_CALLS):
        await by_name["fact_hours"].ainvoke({"poi": "西街"})
    result = await by_name["fact_hours"].ainvoke({"poi": "西街"})
    assert "最多调用次数" in result


# ---------------- 多轮上下文 ----------------

def test_history_from_db_reads_recent_messages() -> None:
    msgs = [
        SimpleNamespace(role="user", content_json={"text": "桂林两天"}, id=1),
        SimpleNamespace(role="assistant", content_json={"explain_text": "好的"}, id=2),
        SimpleNamespace(role="user", content_json={"text": "那明天呢"}, id=3),
    ]
    db = _FakeDB(messages=msgs)
    history = qa_graph._history_from_db(db, 1)
    assert len(history) == 3
    texts = [h["text"] for h in history]
    assert "桂林两天" in texts and "那明天呢" in texts
    assert all(h["role"] in ("user", "assistant") for h in history)


def test_context_block_includes_history_for_coreference() -> None:
    block = qa_graph._build_context_block(
        {"city": "桂林"},
        [{"role": "user", "text": "桂林两天"}, {"role": "assistant", "text": "好的"}],
    )
    assert "最近对话" in block
    assert "桂林两天" in block
    assert "桂林" in block


# ---------------- ReAct 循环全流程 ----------------

@pytest.mark.asyncio
async def test_react_loop_calls_tool_then_synthesizes(monkeypatch) -> None:
    """ReAct：模型先调 fact_hours，拿到结果后综合成自然语言回答，附出处。"""
    db = _FakeDB(rows=[_make_fact(poi_id=1)], pois=[_make_poi(id=1)])
    monkeypatch.setattr(
        qa_tools, "execute",
        lambda tool, args, *, db, locale: qa_tools.Answer(
            text="西街全天开放", citations=["西街全天可自由出入。"],
            source="阳朔县政府", answer_source="fact_records"),
    )
    model = _fake_model(
        AIMessage(content="", tool_calls=[
            {"name": "fact_hours", "args": {"poi": "西街"}, "id": "call_1", "type": "tool_call"}
        ]),
        AIMessage(content="西街是开放式街区，全天都可以去逛，不用赶时间。"),
    )
    out = await qa_graph.run_qa(
        text="西街几点开门", locale="zh-CN", db=db, model=model,
    )
    assert out.text == "西街是开放式街区，全天都可以去逛，不用赶时间。"
    assert out.plan == ["fact_hours"]
    assert out.answer_source == "fact_records"
    assert any("西街全天可自由出入" in c for c in out.citations)


@pytest.mark.asyncio
async def test_react_loop_handles_no_tool_result_honestly(monkeypatch) -> None:
    """工具查不到 → 模型如实说明，不编造，回答仍来自模型综合。"""
    db = _FakeDB()
    monkeypatch.setattr(qa_tools, "execute", lambda *a, **k: None)
    model = _fake_model(
        AIMessage(content="", tool_calls=[
            {"name": "fact_hours", "args": {"poi": "象鼻山"}, "id": "call_1", "type": "tool_call"}
        ]),
        AIMessage(content="这个暂时没有查到可靠的开放时间，建议出发前再确认一下。"),
    )
    out = await qa_graph.run_qa(
        text="象鼻山几点开门", locale="zh-CN", db=db, model=model,
    )
    assert "没有查到" in out.text
    assert out.citations == []
