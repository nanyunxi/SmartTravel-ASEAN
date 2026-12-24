"""FIX-16 回归：真实 usage / max_tokens 贯通 / 连接复用 / 熔断细分。

注：原 FIX-16 针对手写 httpx 层（integrations/deepseek.py），该模块已在
pydantic-ai 迁移中删除。本文件验证同等能力在新架构（app/llm/agent.py）下成立。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.llm import agent as llm_agent


def _settings(**over):
    base = {
        "deepseek_api_key": "k" * 20, "deepseek_base_url": "https://api.deepseek.com",
        "deepseek_model": "deepseek-chat", "litellm_model": "", "llm1_base_url": "",
        "llm1_api_key": "", "llm_timeout": 12, "llm_temperature": 0.2,
        "llm_max_concurrency": 4,
        # Task 1 新增配置面（complete/stream 读取；假 settings 必须齐全）
        "llm_read_timeout_s": 20.0, "llm_connect_timeout_s": 5.0,
        "llm_stream_idle_timeout_s": 8.0, "llm_stream_total_timeout_s": 30.0,
        "llm_max_retries": 2, "llm_retry_base_s": 0.5, "llm_retry_jitter_s": 0.2,
        "llm_circuit_fail_threshold": 5, "llm_circuit_window_s": 60.0,
        "llm_circuit_open_s": 30.0, "eval_isolate_budget": False,
        "eval_llm_model": "", "eval_llm_base_url": "", "eval_llm_key": "",
    }
    base.update(over)
    return type("_S", (), base)()


# ---------------- 1) 真实 usage ----------------

def test_usage_prefers_real_tokens() -> None:
    """框架给了 input/output_tokens 就用真实值，不估算。"""

    class _U:
        input_tokens = 11
        output_tokens = 18
        total_tokens = 29

    class _R:
        usage = _U()

    u = llm_agent._usage_of(_R())
    assert (u.prompt_tokens, u.completion_tokens, u.total_tokens) == (11, 18, 29)


def test_usage_none_when_absent() -> None:
    """没有 usage 时返回 None，交由 complete() 决定是否估算。"""

    class _R:
        usage = None

    assert llm_agent._usage_of(_R()) is None


def test_estimate_only_as_fallback() -> None:
    """字符估算只作为兜底存在，且会记 warning。"""
    import inspect

    src = inspect.getsource(llm_agent)
    # 估算只在 _estimate_usage 一个函数里
    assert src.count("/ 1.6") == 2
    fn = inspect.getsource(llm_agent._estimate_usage)
    assert "llm_usage_missing" in fn


# ---------------- 2) max_tokens 贯通 ----------------

def test_max_tokens_forwarded_to_model_settings() -> None:
    s = llm_agent._settings_dict(max_tokens=512)
    assert s["max_tokens"] == 512


def test_max_tokens_omitted_when_none() -> None:
    """不传 max_tokens 时不应硬编码默认值（原实现写死 1024 是 bug）。"""
    s = llm_agent._settings_dict()
    assert "max_tokens" not in s


def test_temperature_and_timeout_from_settings() -> None:
    s = llm_agent._settings_dict()
    # Task 1：非流式读超时改为分级配置 LLM_READ_TIMEOUT_S（默认 20s），旧 LLM_TIMEOUT 不再使用。
    from app.core.config import get_settings as _gs

    assert s["timeout"] == float(_gs().llm_read_timeout_s)
    assert s["temperature"] == 0.2     # LLM_TEMPERATURE


def test_json_mode_sets_response_format() -> None:
    s = llm_agent._settings_dict(json_mode=True)
    assert s["extra_body"]["response_format"] == {"type": "json_object"}


# ---------------- 3) 连接复用 ----------------

def test_model_instance_is_cached(monkeypatch) -> None:
    """同一配置下多次取模型应返回同一实例（连接池复用）。"""
    llm_agent.reset_models()
    monkeypatch.setattr(llm_agent, "get_settings", lambda: _settings())
    made = []

    def _build(channel, *, timeout_s, stream=False):
        made.append(1)
        return object()

    monkeypatch.setattr(llm_agent, "_channel_model", _build)

    a = llm_agent.get_deepseek_model()
    b = llm_agent.get_deepseek_model()
    assert a is b
    assert len(made) == 1, "应只构造一次"


def test_model_cache_invalidated_on_config_change(monkeypatch) -> None:
    """配置变化（换 model）时应重建，不能复用旧连接。"""
    llm_agent.reset_models()
    monkeypatch.setattr(llm_agent, "get_channel_model",
                        lambda channel, timeout_s, stream=False: object())

    monkeypatch.setattr(llm_agent, "get_settings", lambda: _settings(deepseek_model="m1"))
    a = llm_agent.get_deepseek_model()
    monkeypatch.setattr(llm_agent, "get_settings", lambda: _settings(deepseek_model="m2"))
    b = llm_agent.get_deepseek_model()
    assert a is not b


@pytest.mark.asyncio
async def test_aclose_clears_cache(monkeypatch) -> None:
    llm_agent.reset_models()
    monkeypatch.setattr(llm_agent, "get_settings", lambda: _settings())
    # 只替换底层构造器 _channel_model，让真实的 get_channel_model 正常填充缓存。
    monkeypatch.setattr(llm_agent, "_channel_model",
                        lambda channel, timeout_s, stream=False: object())
    llm_agent.get_deepseek_model()
    assert llm_agent._model_cache
    await llm_agent.aclose()
    assert not llm_agent._model_cache


def test_lifespan_closes_llm_clients() -> None:
    """app/main.py 的 shutdown 必须关闭 LLM 连接池。"""
    import inspect

    from app import main

    src = inspect.getsource(main.lifespan)
    assert "aclose" in src


# ---------------- 4) 熔断细分 ----------------

class _Err(Exception):
    def __init__(self, status_code: int):
        self.status_code = status_code


@pytest.mark.parametrize("status", [402, 429, 500, 502, 503])
def test_break_on_server_side_errors(status: int) -> None:
    assert llm_agent.LlmGate.should_break(_Err(status)) is True


@pytest.mark.parametrize("status", [400, 401, 403])
def test_no_break_on_config_errors(status: int) -> None:
    """坏 key / 坏参数不该熔断所有用户（原实现会 60s 熔断）。"""
    assert llm_agent.LlmGate.should_break(_Err(status)) is False


def test_break_on_timeout() -> None:
    assert llm_agent.LlmGate.should_break(TimeoutError("t")) is True
