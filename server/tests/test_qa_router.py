"""问答轨任务 1：一跳工具路由单测。"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import qa_router  # noqa: E402
from app.core import kv  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_kv():
    _clear_qa_keys()
    yield
    _clear_qa_keys()


def _clear_qa_keys() -> None:
    kv.reset_local()
    client = kv._client()
    if client is not None:
        try:
            keys = client.keys("route:v1:*")
            if keys:
                client.delete(*keys)
        except Exception:
            pass


@pytest.mark.asyncio
@pytest.mark.parametrize("text,expected", [
    ("西街几点开门", "fact_hours"),
    ("晚上还能进兴坪吗", "fact_hours"),
    ("兴坪要票不", "fact_ticket"),
    ("明天桂林天气怎么样", "weather"),
])
async def test_route_selects_tool(text: str, expected: str) -> None:
    calls: list = []

    async def fake_complete(messages, **kwargs):
        calls.append(1)
        return ('{"tool":"none","args":{},"confidence":0}', None)

    d = await qa_router.route_question(text, locale="zh-CN", llm_complete=fake_complete)
    assert d.tool == expected, f"{text} → {d.tool}"
    assert not calls, "规则快路径不应调 LLM"


@pytest.mark.asyncio
async def test_route_cache_no_second_llm_call() -> None:
    calls: list = []

    async def fake_complete(messages, **kwargs):
        calls.append(1)
        return ('{"tool":"fact_taboo","args":{"poi":"西街"},"confidence":0.9}', None)

    # 「讲究」不匹配任何规则 → 走 LLM 一跳；第二次应命中缓存。
    text = "西街有什么讲究"
    d1 = await qa_router.route_question(text, locale="zh-CN", llm_complete=fake_complete)
    d2 = await qa_router.route_question(text, locale="zh-CN", llm_complete=fake_complete)
    assert d1.tool == "fact_taboo" and d2.tool == "fact_taboo"
    assert d2.cache_hit is True
    assert len(calls) == 1, f"同问法第二次不应再调 LLM，实际 {len(calls)} 次"


@pytest.mark.asyncio
async def test_llm_low_confidence_becomes_none() -> None:
    async def fake_complete(messages, **kwargs):
        return ('{"tool":"fact_hours","args":{"poi":"象鼻山"},"confidence":0.3}', None)

    d = await qa_router.route_question("它那边情况怎么样", locale="zh-CN", llm_complete=fake_complete)
    assert d.tool == "none"


@pytest.mark.asyncio
async def test_llm_invalid_tool_becomes_none() -> None:
    async def fake_complete(messages, **kwargs):
        return ('{"tool":"make_up_tool","args":{},"confidence":0.99}', None)

    d = await qa_router.route_question("这个怎么弄呢", locale="zh-CN", llm_complete=fake_complete)
    assert d.tool == "none"


@pytest.mark.asyncio
async def test_planning_text_is_fast_path_none() -> None:
    calls: list = []

    async def fake_complete(messages, **kwargs):
        calls.append(1)
        return ('{"tool":"fact_hours","args":{},"confidence":0.9}', None)

    d = await qa_router.route_question(
        "帮我排桂林三天的行程", locale="zh-CN", llm_complete=fake_complete
    )
    assert d.tool == "none"
    assert not calls, "规划文本不应调 LLM 路由"


@pytest.mark.asyncio
async def test_pronoun_resolution_uses_context() -> None:
    calls: list = []

    async def fake_complete(messages, **kwargs):
        calls.append(messages)
        return ('{"tool":"fact_hours","args":{"poi":"西街"},"confidence":0.9}', None)

    class Snapshot:
        destination = ["西街"]
        slots = {"destination": ["西街"]}

    await qa_router.route_question(
        "它那边情况怎么样", locale="zh-CN", snapshot=Snapshot(), llm_complete=fake_complete
    )
    assert calls, "模糊指代应走 LLM 一跳"
    assert "西街" in calls[0][0]["content"], "上下文目的地应进 prompt 供指代消解"


def test_compound_question_has_other_tool_signal() -> None:
    """复合问法识别：推荐 + 其他工具信号 → 应送进多步图，不被推荐流整体抢走。"""
    assert qa_router.has_other_tool_signal("阳朔天气怎么样，顺便推荐几个景点")
    assert qa_router.has_other_tool_signal("推荐几个必去景点，顺便看看票价")
    # 纯推荐问法不应误判为复合
    assert not qa_router.has_other_tool_signal("推荐桂林必去景点")
    assert not qa_router.has_other_tool_signal("有什么好玩的景点")
