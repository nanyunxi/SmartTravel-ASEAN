"""pydantic-ai 统一出口单测：extract_agent 合法/非法输出、LlmGate 熔断细分、complete 降级。

用 TestModel/FunctionModel 驱动，不依赖真实 key/网络。

**真实模型已验证（通过）**，见 `docs/design/FIX-23_真实LLM链路验证记录.md`。
本文件的用例验证"框架接线正确"；真实模型的端到端验证由
`scripts/verify_extract_llm.py` 负责（需要真实 key，不进 CI）。

实测结论：修正 `EXTRACT_PROMPT` 后，智谱 `glm-4-flash` 上 `run_extract()` **5/5 通过**。
修正前的失败根因是提示词未描述 `ExtractOut` 的 `slots` 外层包装，
且未禁用 `null` 值——不是模型能力问题。复现：`python scripts/verify_extract_llm.py`。
"""
from __future__ import annotations

import logging
import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest
from pydantic_ai.models.test import TestModel

from app.llm import agent as llm_agent

VALID_SLOTS = {
    "days": 2,
    "origin": {"name": "阳朔县城", "name_zh": "阳朔县城", "lat": 24.776, "lng": 110.494, "poi_id": 13},
    "party": {"adults": 2, "elders": 0, "children": 0},
    "budget_cny": 500,
    "diet": [],
    "interests": ["nature"],
    "rhythm": "relaxed",
    "must_visit": [],
    "locale": "vi-VN",
    "start_date": "2026-12-06",
    "start_time": "09:00",
    "opt_in": [],
}


@pytest.mark.asyncio
async def test_extract_agent_returns_typed_output() -> None:
    """TestModel 驱动：extract_agent 的 result.output 是 ExtractOut（结构化，非字符串）。"""
    # ExtractOut 的外层是 {"slots": {...}, "understood": bool}
    payload = {"slots": VALID_SLOTS, "understood": True}
    agent = llm_agent.build_extract_agent(TestModel(custom_output_args=payload))
    result = await agent.run("两天两个人预算500")
    from app.agent.prompts.schema import ExtractOut

    assert isinstance(result.output, ExtractOut)
    assert result.output.slots.days == 2


@pytest.mark.asyncio
async def test_extract_agent_invalid_output_falls_back(monkeypatch, caplog) -> None:
    """非法输出：框架重试后仍失败 → _extract_with_llm 记 llm_extract_failed 并返回 None（走规则兜底）。"""
    from app.agent import fsm as fsm_mod

    class _BrokenAgent:
        async def run(self, *_a, **_kw):
            raise RuntimeError("output validation failed")

    monkeypatch.setattr(llm_agent, "get_extract_agent", lambda: _BrokenAgent())
    caplog.set_level(logging.WARNING)

    out = await fsm_mod._extract_with_llm("随便说点什么", None, "vi-VN")
    assert out is None
    assert any("llm_extract_failed" in r.message or "llm_extract_failed" in r.getMessage()
               for r in caplog.records), [r.getMessage() for r in caplog.records]


@pytest.mark.asyncio
async def test_complete_returns_text_and_usage(monkeypatch) -> None:
    """complete 返回 (text, usage)，usage 来自框架真实计数（TestModel 有 token 统计）。"""
    llm_agent.reset_gate()
    fake_model = TestModel(custom_output_text="你好")

    # Task 1 后 complete() 走 get_channel_model（按渠道+超时缓存），注入假模型避免真联网。
    monkeypatch.setattr(llm_agent, "get_channel_model",
                        lambda channel, timeout_s, stream=False: fake_model)
    monkeypatch.setattr(llm_agent, "get_settings", lambda: _settings_stub())

    text, usage = await llm_agent.complete([{"role": "user", "content": "hi"}])
    assert text == "你好"
    assert usage.total_tokens > 0


def _settings_stub(**over):
    base = {
        "deepseek_api_key": "k", "litellm_model": "", "llm_timeout": 5,
        "llm_temperature": 0.2, "llm_max_concurrency": 2,
        "deepseek_base_url": "https://x", "deepseek_model": "m",
        "llm1_base_url": "", "llm1_api_key": "",
        # Task 1 新增配置面（假 settings 必须齐全，见 test_llm_timeout_retry._settings）
        "llm_read_timeout_s": 20.0, "llm_connect_timeout_s": 5.0,
        "llm_stream_idle_timeout_s": 8.0, "llm_stream_total_timeout_s": 30.0,
        "llm_max_retries": 2, "llm_retry_base_s": 0.5, "llm_retry_jitter_s": 0.2,
        "llm_circuit_fail_threshold": 5, "llm_circuit_window_s": 60.0,
        "llm_circuit_open_s": 30.0, "eval_isolate_budget": False,
        "eval_llm_model": "", "eval_llm_base_url": "", "eval_llm_key": "",
    }
    base.update(over)
    return type("_S", (), base)()


@pytest.mark.asyncio
async def test_complete_opens_breaker_on_5xx(monkeypatch) -> None:
    """5xx 触发熔断：之后直接短路抛 LLM_UNAVAILABLE，不再打网络。"""
    llm_agent.reset_gate()

    class _Err(Exception):
        status_code = 503

    async def boom(*_a, **_kw):
        raise _Err("server error")

    monkeypatch.setattr(llm_agent, "_complete_once", boom)
    monkeypatch.setattr(llm_agent, "get_channel_model",
                        lambda channel, timeout_s, stream=False: object())
    monkeypatch.setattr(llm_agent, "get_settings", lambda: _settings_stub())

    # Task 1：熔断阈值为配置化 LLM_CIRCUIT_FAIL_THRESHOLD（默认 5）——连续失败 5 次才打开。
    for _ in range(5):
        with pytest.raises(RuntimeError):
            await llm_agent.complete([{"role": "user", "content": "x"}])
    assert llm_agent.get_gate().circuit_open() is True
    # 熔断后直接短路（不再调用 _complete_once）
    with pytest.raises(RuntimeError, match="LLM_UNAVAILABLE"):
        await llm_agent.complete([{"role": "user", "content": "x"}])
    llm_agent.reset_gate()


@pytest.mark.asyncio
async def test_complete_401_does_not_open_breaker(monkeypatch) -> None:
    """401（key 错）不熔断：避免坏 key 惩罚所有用户。"""
    llm_agent.reset_gate()

    class _Err(Exception):
        status_code = 401

    async def boom(*_a, **_kw):
        raise _Err("unauthorized")

    monkeypatch.setattr(llm_agent, "_complete_once", boom)
    monkeypatch.setattr(llm_agent, "get_channel_model",
                        lambda channel, timeout_s, stream=False: object())
    monkeypatch.setattr(llm_agent, "get_settings", lambda: _settings_stub(deepseek_api_key="bad"))

    with pytest.raises(RuntimeError):
        await llm_agent.complete([{"role": "user", "content": "x"}])
    assert llm_agent.get_gate().circuit_open() is False
    llm_agent.reset_gate()
