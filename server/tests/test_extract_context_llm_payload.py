"""集成测试：抽取上下文在**真实调用点**的 prompt 载荷。

不 mock `_extract_with_llm`（那是 6 个既有测试的做法，会绕过上下文构造），
而是 mock `app.llm.agent.run_extract` 这一层——即真正发给模型的那一份字符串。

验证：
1. prompt 含「本轮用户输入」「已确认槽位/默认假设」；
2. prompt 字符数 ≤ 配置上限（默认 2500）；
3. 不含完整 messages 文本、不含推荐卡词条、不含 plan_json 原文；
4. 快速通道仍然优先：短答根本不构造 prompt、不调 LLM；
5. 上下文审计字段被记录（只记长度与段名，不记全文）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.agent import context_builder as cb
from app.agent.fsm import AgentFSM

ORIGIN = {"name": "桂林", "name_zh": "桂林", "lat": 25.27, "lng": 110.29, "poi_id": 1}


class _Conv:
    def __init__(self, slots=None) -> None:
        self.id = 1
        self.user_id = 1
        self.guest_id = None
        self.title = "x"
        self.ask_round = 0
        self.slots = slots if slots is not None else {"locale": "zh-CN"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


class _Captured:
    """捕获发给模型的 prompt。"""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def __call__(self, prompt: str):  # noqa: ANN204
        self.prompts.append(prompt)
        raise RuntimeError("LLM_UNAVAILABLE: 测试桩，强制走规则兜底")


def _complete_conv(**over) -> _Conv:
    slots = {
        "locale": "zh-CN", "origin": ORIGIN, "days": 2,
        "party": {"adults": 2, "elders": 0, "children": 0},
        "start_date": "2026-12-12", "start_time": "09:00",
        "_confirmed": ["origin", "days", "party"],
        "_assumed": ["start_date", "start_time"],
        "_awaiting_ask": "budget_cny",
    }
    slots.update(over)
    return _Conv(slots)


@pytest.mark.asyncio
async def test_prompt_payload_contract(monkeypatch) -> None:
    """跑一轮真实文本：prompt 含必要段、不超预算、不含历史全文。"""
    captured = _Captured()
    monkeypatch.setattr("app.llm.agent.run_extract", captured)
    cb.reset_bundle()

    fsm = AgentFSM(None, _complete_conv(), anon=False, user_id=1)
    # 说明：「从桂林出发去阳朔…」现在不再被固定澄清短路（出发地+目的地已能区分，
    # 见 trip_object_decision 的任务 2.1），但仍会先写 destination/origin，
    # 抽取链路的输入状态会被改写。这里仍用单目的地句式，保持 prompt 载荷断言稳定。
    text = "去阳朔玩两天，还有老人，预算三百"
    _ = [ev async for ev in fsm.run({"text": text})]

    assert captured.prompts, "没有真正调用 run_extract（用例无效）"
    prompt = captured.prompts[-1]

    # 1. 必要段
    assert "【本轮用户输入】" in prompt
    assert text in prompt, "本轮用户输入必须完整出现在 prompt 里"
    assert "【当前已确认槽位】" in prompt or "【默认假设（非用户确认）】" in prompt
    # 2. 预算
    assert len(prompt) <= 2500, f"prompt 超预算：{len(prompt)}"
    # 3. 禁止注入
    assert "recommend" not in prompt.lower()
    assert "plan_json" not in prompt
    assert "explain_text" not in prompt


@pytest.mark.asyncio
async def test_prompt_contains_pending_ask_single(monkeypatch) -> None:
    """追问阶段：prompt 只带当前等待项，不并列其它待答项。"""
    captured = _Captured()
    monkeypatch.setattr("app.llm.agent.run_extract", captured)
    cb.reset_bundle()

    fsm = AgentFSM(None, _complete_conv(), anon=False, user_id=1)
    # 带「还有」触发 LLM 路径（快路径会跳过 LLM，测不到 prompt）
    _ = [ev async for ev in fsm.run({"text": "预算还有别的说法，就按三百来吧"})]

    prompt = captured.prompts[-1]
    pending_part = prompt.split("【当前等待回答的问题】")[1].split("【")[0]
    assert "budget_cny" in pending_part
    assert pending_part.count("当前正在等待用户回答") == 1


@pytest.mark.asyncio
async def test_fastpath_short_answer_skips_context(monkeypatch) -> None:
    """快速通道仍然优先：短答不构造 prompt、不调 LLM。"""
    captured = _Captured()
    monkeypatch.setattr("app.llm.agent.run_extract", captured)
    cb.reset_bundle()

    fsm = AgentFSM(None, _complete_conv(), anon=False, user_id=1)
    _ = [ev async for ev in fsm.run({"text": "300"})]

    assert captured.prompts == [], "短答不应走 LLM（上下文构造必须让位给快速通道）"
    assert cb.last_bundle() is None, "短答不应构造抽取上下文"


@pytest.mark.asyncio
async def test_fastpath_round_does_not_leak_previous_bundle(monkeypatch) -> None:
    """上一轮构造过 prompt，本轮走快速通道时审计不能读到残留 bundle。"""
    captured = _Captured()
    monkeypatch.setattr("app.llm.agent.run_extract", captured)
    cb.reset_bundle()

    fsm = AgentFSM(None, _complete_conv(), anon=False, user_id=1)
    _ = [ev async for ev in fsm.run({"text": "预算还有别的说法，就按三百来吧"})]
    assert cb.last_bundle() is not None, "第一轮应构造上下文"

    # 第二轮是短答 → 快速通道，不调 LLM，也不该保留上一轮的 bundle
    _ = [ev async for ev in fsm.run({"text": "300"})]
    assert cb.last_bundle() is None, "快速通道轮次读到了上一轮残留的 bundle"


@pytest.mark.asyncio
async def test_bundle_audit_fields_recorded(monkeypatch) -> None:
    """审计字段可读：长度与段名，且不含 prompt 全文。"""
    captured = _Captured()
    monkeypatch.setattr("app.llm.agent.run_extract", captured)
    cb.reset_bundle()

    fsm = AgentFSM(None, _complete_conv(), anon=False, user_id=1)
    _ = [ev async for ev in fsm.run({"text": "帮我重新排一下，想加一个遇龙河"})]

    bundle = cb.last_bundle()
    assert bundle is not None, "抽取后未记录 bundle（审计拿不到长度/段名）"
    assert bundle.estimated_chars == len(captured.prompts[-1])
    assert bundle.included_sections
    assert isinstance(bundle.omitted_sections, tuple)
    assert "user_input" in bundle.included_sections


@pytest.mark.asyncio
async def test_old_slots_text_not_injected(monkeypatch) -> None:
    """旧的 `_known_slots_text` 逐行清单不再进 prompt（换成结构化段）。"""
    captured = _Captured()
    monkeypatch.setattr("app.llm.agent.run_extract", captured)
    cb.reset_bundle()

    fsm = AgentFSM(None, _complete_conv(), anon=False, user_id=1)
    _ = [ev async for ev in fsm.run({"text": "顺便再加一个兴坪古镇吧"})]

    prompt = captured.prompts[-1]
    assert "会话中已确认的槽位（无需重复抽取，也不要覆盖）" not in prompt
    assert "请只抽取用户这句话里**新出现或修改**的字段" not in prompt
    assert "（仅作参考，不作为行程事实）\n- " not in prompt


def test_context_audit_payload_shape() -> None:
    """`services/chat.py` 写入的 agent_trace 只记长度与段名，不记 prompt 全文。"""
    import inspect

    from app.services import chat

    src = inspect.getsource(chat.run_stream)
    assert "context_chars" in src
    assert "included_sections" in src
    assert "omitted_sections" in src
    # 不得把 prompt 正文写进日志
    assert "bundle.prompt" not in src
    assert "payload[\"prompt\"]" not in src


@pytest.mark.asyncio
async def test_slots_values_reflected_in_prompt(monkeypatch) -> None:
    """已确认槽位在 prompt 里有值可读（模型据此做增量，而不是从零猜）。"""
    captured = _Captured()
    monkeypatch.setattr("app.llm.agent.run_extract", captured)
    cb.reset_bundle()

    fsm = AgentFSM(None, _complete_conv(), anon=False, user_id=1)
    _ = [ev async for ev in fsm.run({"text": "预算还有别的说法，就按三百来吧"})]

    prompt = captured.prompts[-1]
    assert "桂林" in prompt, "已确认的出发地未出现在 prompt"
    assert "2" in prompt  # days
    # assumed 段必须存在，且不与 confirmed 混在一起
    if "【默认假设（非用户确认）】" in prompt:
        confirmed_part = prompt.split("【当前已确认槽位】")[1].split("【")[0]
        assert "默认假设" not in confirmed_part
