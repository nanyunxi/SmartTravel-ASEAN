"""LLM 统一出口（pydantic-ai 1.x）。

替代原手写四件套（adapter / registry / deepseek / litellm）与 integrations/deepseek.py：
- 结构化抽取：`extract_agent`（Agent[..., ExtractOut]），输出校验失败由框架自动重试；
- 自由文本：`complete()`，返回 (text, usage)；usage 取真实 token，缺失时才字符估算并 log；
- 运维护栏（pydantic-ai 不内置，必须保留）：并发信号量 + 熔断（仅 429/402/5xx/超时触发，
  401/403/400 直接抛 LLM_UNAVAILABLE 不开熔断）；
- 多渠道 fallback：配置了 LITELLM_MODEL 时，DeepSeek 失败/熔断后按同签名尝试 litellm 兼容端点。

降级语义不变：所有失败抛 RuntimeError（含 LLM_UNAVAILABLE 字样），调用方捕获后走规则兜底。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from pydantic_ai import Agent
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from app.core.config import get_settings

# 注意：EXTRACT_PROMPT / ExtractOut 走函数内惰性导入。
# app.agent.prompts 在包初始化时会经 tools → facts → translate 反向导入本模块，
# 模块级导入会形成循环（translate 需要 complete）。

logger = logging.getLogger("zhiyou.llm.agent")

# ---------------- 熔断 + 并发信号量（从 integrations/deepseek.py 迁移） ----------------

_BREAK_SECONDS = 60.0
# 触发熔断的状态/异常：限流、欠费、服务端错误、超时
_BREAK_STATUS = {402, 429}


class LlmGate:
    """一次进程内的 LLM 护栏：并发信号量 + 熔断。

    - 熔断只在"服务端侧问题"时打开（429/402/5xx/超时）；
    - 401/403/400 属配置错误（key 错、模型名错），不熔断——否则坏 key 会惩罚所有用户。
    """

    def __init__(self) -> None:
        self._sem: asyncio.Semaphore | None = None
        self._break_until = 0.0

    def _semaphore(self) -> asyncio.Semaphore:
        if self._sem is None:
            self._sem = asyncio.Semaphore(max(1, get_settings().llm_max_concurrency))
        return self._sem

    def circuit_open(self) -> bool:
        return time.monotonic() < self._break_until

    def open_break(self, seconds: float = _BREAK_SECONDS) -> None:
        self._break_until = time.monotonic() + seconds

    def reset(self) -> None:
        self._break_until = 0.0
        self._sem = None

    @staticmethod
    def should_break(exc: BaseException) -> bool:
        """是否属于"服务端侧问题"（应熔断）。配置类错误返回 False。"""
        status = getattr(exc, "status_code", None)
        if status is None:
            # pydantic-ai 会把 HTTP 错误包成 ModelHTTPError（带 status_code）
            status = getattr(exc, "status", None)
        if isinstance(status, int):
            if status in _BREAK_STATUS or status >= 500:
                return True
            if status in (400, 401, 403):
                return False
        # 超时/连接类
        name = type(exc).__name__.lower()
        if "timeout" in name or "connect" in name:
            return True
        return False


_gate = LlmGate()


def get_gate() -> LlmGate:
    return _gate


def reset_gate() -> None:
    """测试用：清空熔断状态与信号量。"""
    _gate.reset()


# ---------------- 模型构造 ----------------

def _normalize_base_url(url: str) -> str:
    """裸域名补 /v1（DeepSeek 两种都兼容；OpenAI SDK 需要带 /v1 的 base_url）。"""
    u = (url or "").rstrip("/")
    if not u:
        return "https://api.deepseek.com/v1"
    # 只在"裸域名/无路径"时补 /v1。已有路径（如智谱 /api/paas/v4、Azure 的
    # /openai/deployments/xxx）必须原样保留，否则会拼出 /v4/v1 这种 404 路径。
    from urllib.parse import urlparse

    path = (urlparse(u).path or "").rstrip("/")
    if path:
        return u
    return u + "/v1"


def build_deepseek_model() -> OpenAIChatModel:
    s = get_settings()
    if not s.deepseek_api_key:
        raise RuntimeError("LLM_UNAVAILABLE: DEEPSEEK_API_KEY 未配置")
    provider = OpenAIProvider(
        base_url=_normalize_base_url(s.deepseek_base_url),
        api_key=s.deepseek_api_key,
    )
    return OpenAIChatModel(model_name=s.deepseek_model, provider=provider)


# FIX-16：模型对象复用。OpenAIChatModel/Provider 内部持有 httpx 连接池，
# 每次调用新建等于每请求新建连接池（无连接复用、TLS 握手开销、fd 泄漏风险）。
# 这里按"配置指纹"缓存，配置变更（换 key/base_url/model）时自动重建。
_model_cache: dict[str, Any] = {}


def _cache_key(*parts: Any) -> str:
    return "|".join(str(p) for p in parts)


def get_deepseek_model() -> OpenAIChatModel:
    """复用 DeepSeek 模型实例（连接池级复用）。"""
    s = get_settings()
    key = _cache_key("ds", s.deepseek_base_url, s.deepseek_model, s.deepseek_api_key[:8])
    hit = _model_cache.get(key)
    if hit is None:
        hit = build_deepseek_model()
        _model_cache[key] = hit
    return hit


def get_litellm_model() -> OpenAIChatModel:
    """复用 LiteLLM 兼容端点模型实例。"""
    s = get_settings()
    key = _cache_key("lite", s.litellm_model, s.llm1_base_url or s.deepseek_base_url,
                     (s.llm1_api_key or s.deepseek_api_key)[:8])
    hit = _model_cache.get(key)
    if hit is None:
        hit = build_litellm_model()
        _model_cache[key] = hit
    return hit


def reset_models() -> None:
    """测试用：清空模型缓存（配置变更后也应由调用方触发）。"""
    _model_cache.clear()


async def aclose() -> None:
    """关闭缓存的模型客户端连接池（app/main.py lifespan shutdown 调用）。

    pydantic-ai 的 OpenAIProvider 内部持有 AsyncOpenAI → httpx.AsyncClient；
    进程退出前主动关闭，避免 "Unclosed client session" 告警与 fd 泄漏。
    """
    for model in list(_model_cache.values()):
        client = getattr(getattr(model, "client", None), "_client", None)
        closer = getattr(client, "close", None)
        if callable(closer):
            try:
                await closer()
            except Exception:
                pass
    _model_cache.clear()


def build_litellm_model() -> OpenAIChatModel:
    """LiteLLM 兼容端点（同 OpenAI 协议）。未配置 base_url 时复用 LLM_1_BASE_URL。"""
    s = get_settings()
    base = s.llm1_base_url or s.deepseek_base_url
    key = s.llm1_api_key or s.deepseek_api_key
    if not s.litellm_model or not base or not key:
        raise RuntimeError("LLM_UNAVAILABLE: litellm 渠道未完整配置")
    provider = OpenAIProvider(base_url=_normalize_base_url(base), api_key=key)
    return OpenAIChatModel(model_name=s.litellm_model, provider=provider)


def _settings_dict(*, json_mode: bool = False, temperature: float | None = None,
                   max_tokens: int | None = None) -> dict[str, Any]:
    s = get_settings()
    out: dict[str, Any] = {"timeout": s.llm_timeout}
    out["temperature"] = s.llm_temperature if temperature is None else temperature
    if max_tokens is not None:
        out["max_tokens"] = max_tokens
    if json_mode:
        # OpenAI 兼容渠道的 JSON 模式
        out["extra_body"] = {"response_format": {"type": "json_object"}}
    return out


# ---------------- 结构化抽取（①） ----------------

def build_extract_agent(model: Any = None) -> Agent:
    """构造抽取 Agent。model 可注入（测试用 TestModel/FunctionModel）。

    **提示词来源**：`app/agent/prompts/extract.txt`（经 `loader.load_prompt("extract")`
    读取，即 `schema.SYSTEM_PROMPT_EXTRACT`）。

    FIX-23 之前这里用的是 `schema.EXTRACT_PROMPT`（1335 字符的精简版），
    而 6200+ 字符的 `extract.txt` 写了却从未被引用——属于"写了没接"的悬空资源。
    现已接入完整版：它包含角色边界、四阶段流程、8 条硬规则、枚举硬约束表和多组示例，
    实测抽取质量明显更好（LLM 不再把已识别的字段误报进 missing）。

    注意：完整版提示词更长，`glm-4-flash` 在极短输入（如"我想去阳朔"）上偶发
    输出自然语言而非 JSON，因此 `retries` 从 1 提到 2——第一次失败后框架会带着
    校验错误重试，实测可消除该抖动。
    """
    from app.agent.prompts.schema import SYSTEM_PROMPT_EXTRACT, ExtractOut

    return Agent(
        model if model is not None else build_deepseek_model(),
        # FIX-20：pydantic-ai 的 Agent 是泛型 Agent[AgentDepsT, OutputDataT]，
        # 且 model 形参是超长 Literal 联合；传 Any 型 model + 结构化 output_type 时
        # mypy 无法选中重载（运行时完全正常，TestModel/FunctionModel 与真实模型都验证过）。
        # 这是第三方库的重载签名限制，不是本项目类型缺陷。
        output_type=ExtractOut,  # type: ignore[arg-type]
        system_prompt=SYSTEM_PROMPT_EXTRACT,
        retries=2,
    )


# 模块级惰性单例：真实调用时才构造（缺 key 时 import 不炸）
_extract_agent: Agent | None = None


def get_extract_agent() -> Agent:
    global _extract_agent
    if _extract_agent is None:
        _extract_agent = build_extract_agent()
    return _extract_agent


def reset_extract_agent() -> None:
    global _extract_agent
    _extract_agent = None


# ---------------- 自由文本（②③） ----------------

@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


def _estimate_usage(messages: list[dict], text: str) -> Usage:
    """仅在响应缺失 usage 时的兜底估算（全项目唯一一处字符估算）。"""
    src = sum(len(str(m.get("content", ""))) for m in messages)
    p = max(1, int(src / 1.6))
    c = max(1, int(len(text) / 1.6))
    logger.warning("llm_usage_missing, falling back to char estimate",
                   extra={"extra_fields": {"prompt_chars": src, "out_chars": len(text)}})
    return Usage(prompt_tokens=p, completion_tokens=c, total_tokens=p + c)


def _usage_of(result: Any) -> Usage | None:
    u = getattr(result, "usage", None)
    if u is None:
        return None
    inp = int(getattr(u, "input_tokens", 0) or getattr(u, "prompt_tokens", 0) or 0)
    out = int(getattr(u, "output_tokens", 0) or getattr(u, "completion_tokens", 0) or 0)
    total = int(getattr(u, "total_tokens", 0) or 0) or (inp + out)
    if inp == 0 and out == 0 and total == 0:
        return None
    return Usage(prompt_tokens=inp, completion_tokens=out, total_tokens=total)


async def _complete_once(model: Any, messages: list[dict], *, json_mode: bool,
                         temperature: float | None, max_tokens: int | None) -> tuple[str, Usage]:
    """单渠道一次调用（含信号量）。失败原样抛出，由 complete() 决定熔断/回退。"""
    agent = Agent(  # type: ignore[call-overload]
        # FIX-20：同上——model 为 Any 时无法匹配 pydantic-ai 的重载。
        model,
        output_type=str,
        retries=0,
        model_settings=_settings_dict(json_mode=json_mode, temperature=temperature, max_tokens=max_tokens),
    )
    async with _gate._semaphore():
        result = await agent.run(messages[-1]["content"] if messages else "")
    text = result.output if isinstance(result.output, str) else str(result.output)
    usage = _usage_of(result) or _estimate_usage(messages, text)
    return text, usage


async def run_extract(prompt: str) -> Any:
    """结构化抽取出口（Agent 路径）。

    必须走本函数而不是直接用 get_extract_agent().run()：Agent 是 pydantic-ai 的对象，
    不经过 complete() 的护栏，若调用方直接 run 就绕过了熔断与并发信号量
    （坏 key/限流期间仍会持续打网络，等于护栏失效）。本函数把 Agent 调用
    纳入同一套 LlmGate，语义与 complete() 对齐。
    """
    if _gate.circuit_open():
        raise RuntimeError("LLM_UNAVAILABLE: circuit open")

    try:
        agent = get_extract_agent()
    except Exception as exc:
        raise RuntimeError(f"LLM_UNAVAILABLE: {exc}") from exc

    try:
        async with _gate._semaphore():
            return await agent.run(prompt)
    except Exception as exc:
        # 只有"服务端侧问题"才熔断；schema 校验失败等属内容问题，不熔断
        if _gate.should_break(exc):
            _gate.open_break()
        raise


def llm_budget_exhausted(*, anon: bool, user_id: int | None) -> bool:
    """LLM 日预算预检（FIX-08）。

    - 匿名：全局匿名每日调用数 ≥ ANON_LLM_DAILY_BUDGET；
    - 登录：该用户当日调用数 ≥ USER_LLM_DAILY_BUDGET。
    超限时调用方返回 None 走规则兜底（不硬失败，保持行程可用）。
    """
    from app.core import clock, quota as _q

    s = get_settings()
    if anon:
        used = _q.daily_incr(f"anon:llm:{clock.today_iso()}", 0)
        return used >= s.anon_llm_daily_budget
    if user_id is not None:
        used = _q.daily_incr(f"user:llm:{user_id}:{clock.today_iso()}", 0)
        return used >= s.user_llm_daily_budget
    return False


def record_llm_call(*, anon: bool, user_id: int | None) -> None:
    """真实 LLM 调用成功后计数（FIX-08：计费口径归位到调用点，而非消息入口）。"""
    from app.core import clock, quota as _q

    if anon:
        _q.daily_incr(f"anon:llm:{clock.today_iso()}")
    elif user_id is not None:
        _q.daily_incr(f"user:llm:{user_id}:{clock.today_iso()}")


async def complete(
    messages: list[dict],
    *,
    json_mode: bool = False,
    temperature: float | None = None,
    max_tokens: int | None = None,
) -> tuple[str, Usage]:
    """通用文本出口。返回 (text, usage)。全部渠道失败抛 RuntimeError(LLM_UNAVAILABLE)。

    降级语义：调用方捕获异常走规则兜底（与旧 registry.complete 一致）。
    """
    s = get_settings()
    if _gate.circuit_open():
        raise RuntimeError("LLM_UNAVAILABLE: circuit open")

    channels: list[Any] = []
    deepseek_err: Exception | None = None
    try:
        # 复用缓存的模型实例（连接池级复用，FIX-16）
        channels.append(get_deepseek_model())
    except Exception as exc:  # 未配置 key 等
        deepseek_err = exc

    last_exc: Exception | None = deepseek_err
    for model in channels:
        try:
            return await _complete_once(model, messages, json_mode=json_mode,
                                        temperature=temperature, max_tokens=max_tokens)
        except Exception as exc:
            last_exc = exc
            logger.warning("llm channel failed", extra={"extra_fields": {"channel": "deepseek", "err": str(exc)}})
            if _gate.should_break(exc):
                _gate.open_break()

    # 多渠道 fallback：仅当配置了 litellm
    if s.litellm_model:
        try:
            lite = get_litellm_model()
            return await _complete_once(lite, messages, json_mode=json_mode,
                                        temperature=temperature, max_tokens=max_tokens)
        except Exception as exc:
            last_exc = exc
            logger.warning("llm channel failed", extra={"extra_fields": {"channel": "litellm", "err": str(exc)}})

    raise RuntimeError(f"LLM_UNAVAILABLE: {last_exc}") from last_exc
