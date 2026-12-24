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
import random
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator

import httpx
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
    """一次进程内的 LLM 护栏：并发信号量 + 滑动窗口熔断。

    - 熔断只在"服务端侧问题"时打开（429/402/5xx/超时）；
    - 401/403/400 属配置错误（key 错、模型名错），不熔断——否则坏 key 会惩罚所有用户。
    - 连续失败 ≥ `LLM_CIRCUIT_FAIL_THRESHOLD`（在 `LLM_CIRCUIT_WINDOW_S` 窗口内）→ 打开
      `LLM_CIRCUIT_OPEN_S`，期间直接快速失败；到期后半开（放行一次真实探测，成功则关闭，
      失败则重新打开）。
    """

    def __init__(self) -> None:
        self._sem: asyncio.Semaphore | None = None
        self._break_until = 0.0
        self._fail_times: list[float] = []  # 滑动窗口内的失败时刻（monotonic）
        self._half_open = False

    def _semaphore(self) -> asyncio.Semaphore:
        if self._sem is None:
            self._sem = asyncio.Semaphore(max(1, get_settings().llm_max_concurrency))
        return self._sem

    def circuit_open(self) -> bool:
        return time.monotonic() < self._break_until

    def _now(self) -> float:
        return time.monotonic()

    def _prune(self) -> None:
        s = get_settings()
        t = self._now()
        win = float(s.llm_circuit_window_s)
        self._fail_times = [t_i for t_i in self._fail_times if t - t_i <= win]

    def record_failure(self) -> None:
        """记录一次失败；窗口内累计到阈值则打开熔断。"""
        s = get_settings()
        self._prune()
        self._fail_times.append(self._now())
        if len(self._fail_times) >= int(s.llm_circuit_fail_threshold):
            self._break_until = self._now() + float(s.llm_circuit_open_s)
            self._half_open = False
            self._fail_times.clear()

    def record_success(self) -> None:
        self._fail_times.clear()
        self._half_open = False

    def _allow(self) -> bool:
        """是否放行本次调用（熔断/半开探测判定）。"""
        if self._now() >= self._break_until:
            self._break_until = 0.0
            self._half_open = True  # 半开：放行一次真实探测
        return not (self._break_until > self._now() and not self._half_open)

    def open_break(self, seconds: float = _BREAK_SECONDS) -> None:
        self._break_until = self._now() + seconds
        self._half_open = False

    def reset(self) -> None:
        self._break_until = 0.0
        self._sem = None
        self._fail_times.clear()
        self._half_open = False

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


# ---------------- httpx 客户端（超时分级真正落到传输层） ----------------

#: 每个 (连接, 读, 空闲, 总) 超时组合缓存一个 AsyncClient，避免每次调用新建连接池。
#: 超时是调用方维度（RAG/REACT/EVAL 不同），按组合分桶即可覆盖，池数可控。
_http_client_cache: dict[tuple[float, float, float, float], httpx.AsyncClient] = {}


def _get_http_client(*, connect: float, read: float, idle: float,
                     total: float) -> httpx.AsyncClient:
    """取/建带分级超时的 httpx 客户端。

    - 建连/读超时直接写进 httpx.Timeout，**由底层传输层强制**（连接泄漏/半开请求会被
      真正掐断，而不是只靠外层 asyncio.wait_for 取消后遗留连接）；
    - 流式空闲用 read=idle；总长由调用方 asyncio.wait_for 兜底（也写入 total）。
    """
    timeout = httpx.Timeout(connect=connect, read=read, write=read, pool=connect)
    key = (round(connect, 3), round(read, 3), round(idle, 3), round(total, 3))
    client = _http_client_cache.get(key)
    if client is None:
        client = httpx.AsyncClient(timeout=timeout, follow_redirects=True)
        _http_client_cache[key] = client
    return client


def _channel_model(channel: str, *, timeout_s: float, stream: bool) -> OpenAIChatModel:
    """按超时/渠道构造模型（连接池级复用，FIX-16 的超时维度扩展）。

    `timeout_s` 是该场景的单次调用上限；底层 httpx 客户端按它建立连接/读超时，
    实现超时真正传到传输层。评测模型覆盖（EVAL_LLM_MODEL/BASE_URL/KEY）在此生效。
    """
    s = get_settings()
    if channel == "deepseek":
        base = s.eval_llm_base_url or s.deepseek_base_url
        model = s.eval_llm_model or s.deepseek_model
        key = s.eval_llm_key or s.deepseek_api_key
        if not key:
            raise RuntimeError("LLM_UNAVAILABLE: DEEPSEEK_API_KEY 未配置")
    elif channel == "litellm":
        base = s.llm1_base_url or s.deepseek_base_url
        model = s.litellm_model
        key = s.llm1_api_key or s.deepseek_api_key
        if not model or not base or not key:
            raise RuntimeError("LLM_UNAVAILABLE: litellm 渠道未完整配置")
    else:
        raise RuntimeError(f"LLM_UNAVAILABLE: 未知渠道 {channel}")

    read = float(timeout_s)
    idle = read
    total = read
    if stream:
        idle = float(s.llm_stream_idle_timeout_s)
        total = float(s.llm_stream_total_timeout_s)
    connect = float(s.llm_connect_timeout_s)
    http = _get_http_client(connect=connect, read=read, idle=idle, total=total)
    provider = OpenAIProvider(
        base_url=_normalize_base_url(base),
        api_key=key,
        http_client=http,
    )
    return OpenAIChatModel(model_name=model, provider=provider)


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


def build_deepseek_model(timeout_s: float | None = None) -> OpenAIChatModel:
    """构造 DeepSeek 模型实例（不缓存）。`timeout_s` 缺省用 LLM_READ_TIMEOUT_S。"""
    s = get_settings()
    return _channel_model(
        "deepseek",
        timeout_s=(float(timeout_s) if timeout_s is not None else float(s.llm_read_timeout_s)),
        stream=False,
    )


# FIX-16：模型对象复用。OpenAIChatModel/Provider 内部持有 httpx 连接池，
# 每次调用新建等于每请求新建连接池（无连接复用、TLS 握手开销、fd 泄漏风险）。
# 这里按"配置指纹 + 超时"缓存，配置变更（换 key/base_url/model）或换超时档时自动重建。
_model_cache: dict[str, Any] = {}


def _cache_key(*parts: Any) -> str:
    return "|".join(str(p) for p in parts)


def _default_timeout() -> float:
    return float(get_settings().llm_read_timeout_s)


def get_deepseek_model() -> OpenAIChatModel:
    """复用 DeepSeek 模型实例（连接池级复用，默认读超时）。"""
    return get_channel_model("deepseek", _default_timeout(), stream=False)


def get_litellm_model() -> OpenAIChatModel:
    """复用 LiteLLM 兼容端点模型实例。"""
    return get_channel_model("litellm", _default_timeout(), stream=False)


def get_channel_model(channel: str, timeout_s: float, *, stream: bool) -> OpenAIChatModel:
    """按渠道 + 超时缓存模型（连接池级复用）。

    超时真正写入 httpx 客户端（见 `_get_http_client`），因此不同场景（RAG 15s /
    ReAct 20s / Eval 60s）会落到各自超时档，池按档位复用。
    """
    s = get_settings()
    if channel == "deepseek":
        base = s.eval_llm_base_url or s.deepseek_base_url
        model = s.eval_llm_model or s.deepseek_model
        key = s.eval_llm_key or s.deepseek_api_key
    elif channel == "litellm":
        base = s.llm1_base_url or s.deepseek_base_url
        model = s.litellm_model
        key = s.llm1_api_key or s.deepseek_api_key
    else:
        raise RuntimeError(f"LLM_UNAVAILABLE: 未知渠道 {channel}")
    if not model or not base or not key:
        raise RuntimeError("LLM_UNAVAILABLE: 渠道未完整配置")
    ck = _cache_key(channel, base, model, (key or "")[:8], round(float(timeout_s), 3), stream)
    hit = _model_cache.get(ck)
    if hit is None:
        hit = _channel_model(channel, timeout_s=float(timeout_s), stream=stream)
        _model_cache[ck] = hit
    return hit


def reset_models() -> None:
    """测试用：清空模型缓存（配置变更后也应由调用方触发）。"""
    _model_cache.clear()
    _http_client_cache.clear()


async def aclose() -> None:
    """关闭缓存的模型客户端与 httpx 连接池（app/main.py lifespan shutdown 调用）。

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
    for client in list(_http_client_cache.values()):
        try:
            await client.aclose()
        except Exception:
            pass
    _model_cache.clear()
    _http_client_cache.clear()


def build_litellm_model(timeout_s: float | None = None) -> OpenAIChatModel:
    """LiteLLM 兼容端点（同 OpenAI 协议）。`timeout_s` 缺省用 LLM_READ_TIMEOUT_S。"""
    s = get_settings()
    return _channel_model(
        "litellm",
        timeout_s=(float(timeout_s) if timeout_s is not None else float(s.llm_read_timeout_s)),
        stream=False,
    )


def _settings_dict(*, json_mode: bool = False, temperature: float | None = None,
                   max_tokens: int | None = None, timeout_s: float | None = None) -> dict[str, Any]:
    s = get_settings()
    out: dict[str, Any] = {"timeout": float(timeout_s) if timeout_s is not None
                           else float(s.llm_read_timeout_s)}
    out["temperature"] = s.llm_temperature if temperature is None else temperature
    if max_tokens is not None:
        out["max_tokens"] = max_tokens
    if json_mode:
        # OpenAI 兼容渠道的 JSON 模式
        out["extra_body"] = {"response_format": {"type": "json_object"}}
    return out


def _is_retryable(exc: BaseException) -> bool:
    """是否值得重试：连接错误 / 超时 / 429 / 5xx；4xx（除 429）、JSON、守卫违规不重试。"""
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(exc, "status", None)
    if isinstance(status, int):
        return status == 429 or status >= 500
    name = type(exc).__name__.lower()
    if "timeout" in name or "connect" in name or "readtimeout" in name or "pooltimeout" in name:
        return True
    # httpx 超时/连接异常常以 httpx.*Error 形式抛出
    if type(exc).__module__.startswith("httpx"):
        return True
    return False


def _error_kind(exc: BaseException) -> str:
    """结构化错误分类：timeout / connect / rate_limit / server / client / other。"""
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if isinstance(status, int):
        if status == 429:
            return "rate_limit"
        if status >= 500:
            return "server"
        if status in (400, 401, 403, 404):
            return "client"
        return f"http_{status}"
    name = type(exc).__name__.lower()
    if "timeout" in name:
        return "timeout"
    if "connect" in name:
        return "connect"
    return "other"


def _count_attempt(*, anon: bool, user_id: int | None) -> None:
    """每次真实 provider 调用计数一次（失败重试也计，防刷）。

    评测隔离模式（`EVAL_ISOLATE_BUDGET=true`）下不计数（本层与 `record_llm_call`
    双重把关，覆盖直接调用 `record_llm_call` 的路径），避免污染生产/本地共享预算。
    """
    if get_settings().eval_isolate_budget:
        return
    record_llm_call(anon=anon, user_id=user_id)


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
                         temperature: float | None, max_tokens: int | None,
                         timeout_s: float) -> tuple[str, Usage]:
    """单渠道一次调用（含信号量）。失败原样抛出，由 complete() 决定重试/熔断/回退。

    超时真正由 httpx 客户端（按 `timeout_s` 建连/读）强制，外层 `asyncio.wait_for`
    作为该次尝试的硬上限，二者配合避免半开请求与连接泄漏。
    """
    agent = Agent(  # type: ignore[call-overload]
        # FIX-20：同上——model 为 Any 时无法匹配 pydantic-ai 的重载。
        model,
        output_type=str,
        retries=0,
        model_settings=_settings_dict(json_mode=json_mode, temperature=temperature,
                                      max_tokens=max_tokens, timeout_s=timeout_s),
    )
    async with _gate._semaphore():
        result = await asyncio.wait_for(
            agent.run(messages[-1]["content"] if messages else ""),
            timeout=float(timeout_s),
        )
    text = result.output if isinstance(result.output, str) else str(result.output)
    usage = _usage_of(result) or _estimate_usage(messages, text)
    return text, usage


async def run_extract(prompt: str) -> Any:
    """结构化抽取出口（Agent 路径）。

    必须走本函数而不是直接用 get_extract_agent().run()：Agent 是 pydantic-ai 的对象，
    不经过 complete() 的护栏，若调用方直接 run 就绕过了熔断与并发信号量
    （坏 key/限流期间仍会持续打网络，等于护栏失效）。本函数把 Agent 调用
    纳入同一套 LlmGate，语义与 complete() 对齐（半开探测、滑动窗口熔断）。
    """
    if not _gate._allow():
        raise RuntimeError("LLM_UNAVAILABLE: circuit open")

    try:
        agent = get_extract_agent()
    except Exception as exc:
        raise RuntimeError(f"LLM_UNAVAILABLE: {exc}") from exc

    try:
        async with _gate._semaphore():
            result = await agent.run(prompt)
        _gate.record_success()
        return result
    except Exception as exc:
        # 只有"服务端侧问题"才熔断；schema 校验失败等属内容问题，不熔断
        if _gate.should_break(exc):
            _gate.record_failure()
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
    """真实 LLM 调用成功后计数（FIX-08：计费口径归位到调用点，而非消息入口）。

    Task 2：评测隔离模式（`EVAL_ISOLATE_BUDGET=true`）下**不计数**，避免评测污染
    生产/本地共享的 Redis 日预算键（`*:llm:*`）。每次真实 provider 调用计一次，
    失败重试也计（防刷）。
    """
    if get_settings().eval_isolate_budget:
        return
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
    timeout_s: float | None = None,
    anon: bool = True,
    user_id: int | None = None,
) -> tuple[str, Usage]:
    """通用文本出口。返回 (text, usage)。全部渠道失败抛 RuntimeError(LLM_UNAVAILABLE)。

    统一在此实现重试/退避/熔断/降级链，所有调用方共享，禁止各自散落 sleep/retry：
    - 超时按 `timeout_s` 落到 httpx 客户端（建连/读）并由外层硬上限兜底；
    - 仅连接/超时/429/5xx 重试，指数退避 + 抖动；4xx/JSON/守卫不重试；
    - 重试整体受场景超时上限约束（RAG 不拖过 15s）；
    - 每次真实 provider 调用计一次 budget（失败重试也计，防刷），评测隔离模式不计数；
    - 降级链：主渠道 → 次渠道（litellm，若配）→ 调用方降级。
    """
    s = get_settings()
    timeout_s = float(timeout_s) if timeout_s is not None else float(s.llm_read_timeout_s)
    if not _gate._allow():
        raise RuntimeError("LLM_UNAVAILABLE: circuit open")

    max_retries = int(s.llm_max_retries)
    base = float(s.llm_retry_base_s)
    jitter = float(s.llm_retry_jitter_s)
    deadline = _now_mono() + timeout_s

    def _retry_delay(attempt: int) -> float:
        return base * (2 ** attempt) + random.uniform(0.0, jitter)

    channels: list[str] = ["deepseek"]
    if s.litellm_model:
        channels.append("litellm")

    last_exc: Exception | None = None
    for channel in channels:
        attempt = 0
        while attempt <= max_retries:
            remaining = deadline - _now_mono()
            if remaining <= 0:
                break
            try:
                model = get_channel_model(channel, timeout_s, stream=False)
                _count_attempt(anon=anon, user_id=user_id)
                # 传输层超时已由 httpx 客户端强制；这里再用 asyncio.wait_for 做该次尝试的
                # 硬上限（防止异常实现不遵守 client timeout 时挂死），两者配合。
                attempt_timeout = min(timeout_s, remaining)
                text, usage = await asyncio.wait_for(
                    _complete_once(
                        model, messages, json_mode=json_mode, temperature=temperature,
                        max_tokens=max_tokens, timeout_s=attempt_timeout,
                    ),
                    timeout=attempt_timeout,
                )
                _gate.record_success()
                logger.info("llm_call", extra={"extra_fields": {
                    "llm_attempt": attempt, "llm_retry_count": attempt, "llm_timeout": False,
                    "llm_error_kind": "none", "llm_latency_ms": round(_now_mono() - (deadline - timeout_s), 3),
                    "model": getattr(model, "model_name", None), "channel": channel,
                }})
                return text, usage
            except Exception as exc:
                kind = _error_kind(exc)
                last_exc = exc
                logger.warning("llm_attempt_failed", extra={"extra_fields": {
                    "llm_attempt": attempt, "llm_retry_count": attempt, "llm_timeout": kind == "timeout",
                    "llm_error_kind": kind, "channel": channel, "err": str(exc)[:160],
                }})
                if _gate.should_break(exc):
                    _gate.record_failure()
                if not _is_retryable(exc) or attempt >= max_retries:
                    break
                delay = _retry_delay(attempt)
                if deadline - _now_mono() - delay <= 0:
                    break  # 剩余预算不够退避，不再重试（不拖过场景上限）
                await asyncio.sleep(delay)
                attempt += 1

    raise RuntimeError(f"LLM_UNAVAILABLE: {last_exc}") from last_exc


def _now_mono() -> float:
    return time.monotonic()


# ---------------- 真 token 流式（Task 3，STREAM_TOKENS 灰度默认关） ----------------

async def _stream_once(model: Any, messages: list[dict], *, temperature: float | None,
                       max_tokens: int | None, on_usage: Any = None,
                       timeout_s: float) -> AsyncIterator[str]:
    """单渠道一次流式调用（含信号量）。逐片产出文本增量；结束时回调 on_usage(Usage)。

    与 `_complete_once` 同口径：复用同一个 LlmGate 信号量，prompt 取最后一条用户消息。
    超时落到 httpx 客户端（空闲读 `LLM_STREAM_IDLE_TIMEOUT_S`），整条流再受
    `asyncio.timeout` 总长上限约束。异常原样抛出，由 `stream_complete` 决定熔断/回退。
    """
    agent = Agent(  # type: ignore[call-overload]
        model,
        output_type=str,
        retries=0,
        model_settings=_settings_dict(json_mode=False, temperature=temperature,
                                      max_tokens=max_tokens, timeout_s=timeout_s),
    )
    prompt = messages[-1]["content"] if messages else ""
    async with _gate._semaphore():
        async with asyncio.timeout(float(timeout_s)):
            async for chunk in _consume_stream(agent, prompt, on_usage):
                yield chunk


async def _consume_stream(agent: Any, prompt: str, on_usage: Any) -> AsyncIterator[str]:
    async with agent.run_stream(prompt) as result:
        parts: list[str] = []
        async for chunk in result.stream_text(delta=True, debounce_by=None):
            if not chunk:
                continue
            parts.append(chunk)
            yield chunk
        usage = _usage_of(result) or _estimate_usage([{"role": "user", "content": prompt}], "".join(parts))
        if on_usage is not None:
            try:
                on_usage(usage)
            except Exception:
                pass


async def stream_complete(
    messages: list[dict],
    *,
    temperature: float | None = None,
    max_tokens: int | None = None,
    on_usage: Any = None,
    anon: bool = True,
    user_id: int | None = None,
) -> AsyncIterator[str]:
    """真 token 流式出口：逐片 yield 文本增量（`str`）。

    降级语义与 `complete` 一致：
    - 渠道失败/熔断/空流 → 抛 RuntimeError(LLM_UNAVAILABLE)，调用方回退到完整生成；
    - 只要已经向调用方 yield 过内容，中途失败**不再**自动换渠道重试（否则会重复输出），
      而是抛出异常，由调用方决定如何纠正（如用完整答案 replace）；
    - 熔断、并发信号量、超时、usage 记账与 `complete` 共用同一套 LlmGate。
    """
    s = get_settings()
    if not _gate._allow():
        raise RuntimeError("LLM_UNAVAILABLE: circuit open")
    timeout_s = float(s.llm_stream_total_timeout_s)

    channels: list[str] = ["deepseek"]
    if s.litellm_model:
        channels.append("litellm")

    last_exc: Exception | None = None
    for channel in channels:
        yielded_any = False
        try:
            model = get_channel_model(channel, timeout_s, stream=True)
            _count_attempt(anon=anon, user_id=user_id)
            async for chunk in _stream_once(model, messages, temperature=temperature,
                                            max_tokens=max_tokens, on_usage=on_usage, timeout_s=timeout_s):
                yielded_any = True
                yield chunk
            if not yielded_any:
                raise RuntimeError("empty stream")
            _gate.record_success()
            return
        except Exception as exc:
            last_exc = exc
            logger.warning("llm stream channel failed",
                           extra={"extra_fields": {"channel": channel, "err": str(exc)[:160]}})
            if _gate.should_break(exc):
                _gate.record_failure()
            if yielded_any:
                raise RuntimeError(f"LLM_UNAVAILABLE: {exc}") from exc

    raise RuntimeError(f"LLM_UNAVAILABLE: {last_exc}") from last_exc
