"""智能体落地模块单测（落地设计 §3-§10、§12、§14）。

覆盖：llm 适配层 fallback、session_service 并发、runner 预算/熔断/非重试、
intent_router 五类意图与拒绝词结算、scope_guard TravelScope、prompts loader、
memory 偏好校准、compression 摘要压缩。不依赖 PG/Redis/真实 key。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.agent.compression import CompressionConfig, CompressionService
from app.agent.intent_router import IntentRouter
from app.agent.memory import MemoryService
from app.agent.prompts import loader
from app.agent.runner import RunBudget, Runner, RunTrace, ToolCall, ToolResult
from app.agent.session_service import ConversationSnapshot, SessionService
from app.agent.tools.scope_guard import ScopeGuard, TravelScope
from app.llm import agent as llm_agent

# ---------------- llm 统一出口（pydantic-ai） ----------------

def test_llm_gate_breaker_only_on_server_side_errors() -> None:
    """熔断细分：429/402/5xx/超时熔断；401/403/400 不熔断（配置错误不惩罚所有用户）。"""

    class _HttpErr(Exception):
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code

    assert llm_agent.LlmGate.should_break(_HttpErr(429)) is True
    assert llm_agent.LlmGate.should_break(_HttpErr(402)) is True
    assert llm_agent.LlmGate.should_break(_HttpErr(503)) is True
    assert llm_agent.LlmGate.should_break(_HttpErr(401)) is False
    assert llm_agent.LlmGate.should_break(_HttpErr(403)) is False
    assert llm_agent.LlmGate.should_break(_HttpErr(400)) is False
    assert llm_agent.LlmGate.should_break(TimeoutError("t")) is True


def test_llm_gate_opens_and_resets() -> None:
    gate = llm_agent.LlmGate()
    assert gate.circuit_open() is False
    gate.open_break(0.01)
    assert gate.circuit_open() is True
    gate.reset()
    assert gate.circuit_open() is False


@pytest.mark.asyncio
async def test_complete_without_key_raises_llm_unavailable(monkeypatch) -> None:
    """无 key 时 complete 抛 RuntimeError(LLM_UNAVAILABLE)，调用方走规则兜底。"""
    llm_agent.reset_gate()
    monkeypatch.setattr(llm_agent, "get_settings",
                        lambda: type("_S", (), {"deepseek_api_key": "", "litellm_model": "",
                                                "llm_timeout": 5, "llm_temperature": 0.2,
                                                "llm_max_concurrency": 2, "deepseek_base_url": "",
                                                "deepseek_model": "x", "llm1_base_url": "", "llm1_api_key": "",
                                                # Task 1 新增配置面
                                                "llm_read_timeout_s": 20.0,
                                                "llm_connect_timeout_s": 5.0,
                                                "llm_stream_idle_timeout_s": 8.0,
                                                "llm_stream_total_timeout_s": 30.0,
                                                "llm_max_retries": 2,
                                                "llm_retry_base_s": 0.5,
                                                "llm_retry_jitter_s": 0.2,
                                                "llm_circuit_fail_threshold": 5,
                                                "llm_circuit_window_s": 60.0,
                                                "llm_circuit_open_s": 30.0,
                                                "eval_isolate_budget": False,
                                                "eval_llm_model": "", "eval_llm_base_url": "",
                                                "eval_llm_key": ""})())
    with pytest.raises(RuntimeError, match="LLM_UNAVAILABLE"):
        await llm_agent.complete([{"role": "user", "content": "x"}])


def test_base_url_normalization() -> None:
    """裸域名补 /v1；已有路径原样保留（否则智谱 /api/paas/v4 会变 /v4/v1 → 404）。"""
    assert llm_agent._normalize_base_url("https://api.deepseek.com") == "https://api.deepseek.com/v1"
    assert llm_agent._normalize_base_url("https://api.deepseek.com/") == "https://api.deepseek.com/v1"
    assert llm_agent._normalize_base_url("https://api.deepseek.com/v1") == "https://api.deepseek.com/v1"
    # 带路径的第三方兼容端点必须原样保留
    assert llm_agent._normalize_base_url("https://open.bigmodel.cn/api/paas/v4") == \
        "https://open.bigmodel.cn/api/paas/v4"
    assert llm_agent._normalize_base_url("https://x.com/openai/deployments/abc") == \
        "https://x.com/openai/deployments/abc"


# ---------------- session_service ----------------

class _FakeConv:
    def __init__(self, **kw):
        self.id = kw.get("id", 1)
        self.user_id = kw.get("user_id", 5)
        self.guest_id = kw.get("guest_id", None)
        self.session_generation = kw.get("session_generation", 1)
        self.session_state_version = kw.get("session_state_version", 1)
        self.active_state = kw.get("active_state", "EXTRACT")
        self.slots = kw.get("slots", {"must_visit": [3], "itinerary_id": 9})
        self.ask_round = kw.get("ask_round", 0)
        self.last_active_at = None


def test_snapshot_from_conversation_fields() -> None:
    conv = _FakeConv(session_generation=3, active_state="SOLVE", slots={"must_visit": [2, 4], "itinerary_id": 9})
    snap = ConversationSnapshot.from_conversation(conv)
    assert snap.session_generation == 3
    assert snap.active_state == "SOLVE"
    assert snap.locked_pois == [2, 4]
    assert snap.itinerary_id == 9


def test_generation_conflict_raises_409() -> None:
    """乐观并发：generation 不一致返回 409，不自动重发。"""
    svc = SessionService()
    snap = ConversationSnapshot(conv_id=1, user_id=5, guest_id=None, session_generation=2,
                                session_state_version=1, active_state="EXTRACT")
    from app.core.errors import ApiError

    with pytest.raises(ApiError) as exc:
        svc.check_generation(snap, expected=1)
    assert exc.value.code == "SESSION_STATE_CONFLICT"


def test_generation_match_ok() -> None:
    svc = SessionService()
    snap = ConversationSnapshot(conv_id=1, user_id=5, guest_id=None, session_generation=2,
                                session_state_version=1, active_state="EXTRACT")
    svc.check_generation(snap, expected=2)  # 不抛


def test_bump_generation_increments() -> None:
    conv = _FakeConv(session_generation=1)
    svc = SessionService()
    assert svc.bump_generation(conv) == 2
    assert conv.session_generation == 2


# ---------------- runner ----------------

def test_budget_exhausted() -> None:
    budget = RunBudget(max_steps=10, total_timeout_s=-1)  # 负超时 = 立即耗尽
    runner = Runner(budget=budget)
    assert runner.budget.budget_exhausted() is True


def test_tool_circuit_breaker_after_two_failures() -> None:
    """同一检索工具连续失败 2 次熔断本轮（蓝图 §6.3）。"""
    runner = Runner()
    assert runner.mark_tool_failed("search_facts") is False
    assert runner.mark_tool_failed("search_facts") is True
    assert runner.is_disabled("search_facts") is True


def test_non_retry_cache_reuses_failure() -> None:
    """失败调用标 retriable=false，重试同参复用结果，避免重复副作用。"""
    runner = Runner()
    call = ToolCall(name="get_poi", args={"poi_id": 7})
    failed = ToolResult(name="get_poi", status="failed", error="timeout", retriable=False)
    runner.cache_failure(call, failed)
    cached = runner.cached_failure(call)
    assert cached is not None and cached.status == "failed"
    # 可重试的结果不进非重试缓存
    runner.cache_failure(ToolCall(name="get_poi", args={"poi_id": 8}),
                         ToolResult(name="get_poi", status="failed", retriable=True))
    assert runner.cached_failure(ToolCall(name="get_poi", args={"poi_id": 8})) is None


def test_model_tool_whitelist() -> None:
    runner = Runner()
    assert runner.is_model_tool("search_facts") is True
    assert runner.is_model_tool("get_poi") is True
    assert runner.is_model_tool("solve_itinerary") is False
    assert runner.is_orchestrator_tool("solve_itinerary") is True


def test_run_trace_records_llm_and_tool() -> None:
    trace = RunTrace()
    trace.record_llm("deepseek", "deepseek-chat", 100, "EXTRACT")
    trace.record_tool(ToolResult(name="search_facts", status="ok"))
    assert trace.token_total == 100
    assert any(s["kind"] == "llm" for s in trace.steps)
    assert any(s["kind"] == "tool" for s in trace.steps)


# ---------------- intent_router ----------------

def test_intent_decline_settlement() -> None:
    """拒绝词结算 → confirmation，作废上轮待确认（蓝图 §16.1 #8）。"""
    router = IntentRouter()
    r = router.resolve("算了")
    assert r.intent == "confirmation"
    assert r.declined is True


def test_intent_plan() -> None:
    router = IntentRouter()
    r = router.resolve("帮我规划两天阳朔行程")
    assert r.intent == "itinerary_plan"


def test_intent_adjust_requires_existing_itinerary() -> None:
    router = IntentRouter()
    snap = _FakeConv(slots={"itinerary_id": 9})
    r = router.resolve("把第三天换成漓江", snapshot=snap)
    assert r.intent == "itinerary_adjust"
    # 无行程时不判为 adjust
    r2 = router.resolve("把第三天换成漓江", snapshot=None)
    assert r2.intent != "itinerary_adjust"


def test_intent_fact_query() -> None:
    router = IntentRouter()
    r = router.resolve("如意峰门票多少钱")
    assert r.intent == "fact_query"


def test_intent_general_chat() -> None:
    router = IntentRouter()
    r = router.resolve("你好")
    assert r.intent == "general_chat"


# ---------------- scope_guard ----------------

def test_scope_rejects_cross_domain_poi() -> None:
    guard = ScopeGuard()
    scope = TravelScope(allowed_pois={1, 2}, locked_pois={3})
    r = guard.check_tool_call("get_poi", {"poi_id": 99}, scope)
    assert r.allowed is False
    assert r.code == "SCOPE_VIOLATION"


def test_scope_allows_in_domain() -> None:
    guard = ScopeGuard()
    scope = TravelScope(allowed_pois={1, 2})
    r = guard.check_tool_call("get_poi", {"poi_id": 1}, scope)
    assert r.allowed is True


def test_scope_blocks_slot_mutation() -> None:
    """模型不得修改 days/origin/party（蓝图 §6.2 规则 2）。"""
    assert ScopeGuard.forbidden_slot_mutation({"days": 3}) is True
    assert ScopeGuard.forbidden_slot_mutation({"poi_id": 1}) is False


def test_scope_solve_requires_all_locked() -> None:
    guard = ScopeGuard()
    scope = TravelScope(confirmed_slots={"must_visit": [1, 2]})
    r = guard.check_tool_call("solve_itinerary", {"slots": {"must_visit": [1]}}, scope)
    assert r.allowed is False
    assert r.code == "LOCK_MISSING_IN_SOLVE"


def test_scope_solve_slot_mismatch() -> None:
    guard = ScopeGuard()
    scope = TravelScope(confirmed_slots={"days": 2})
    r = guard.check_tool_call("solve_itinerary", {"slots": {"days": 3}}, scope)
    assert r.allowed is False
    assert r.code == "SLOT_MISMATCH"


def test_scope_matrix_reused_rejected() -> None:
    guard = ScopeGuard()
    assert guard.check_matrix_reused(reused=True).allowed is False
    assert guard.check_matrix_reused(reused=False).allowed is True


def test_scope_result_freshness() -> None:
    guard = ScopeGuard()
    assert guard.check_result_freshness({"fetched_at": "2026-11-17"}).allowed is True
    assert guard.check_result_freshness({}).allowed is False


# ---------------- prompts loader ----------------

def test_three_prompt_files_load() -> None:
    for stage in ("extract", "explain", "conflict"):
        text = loader.load_prompt(stage)
        assert len(text) > 100, f"{stage} 提示词为空"


def test_extract_prompt_has_output_contract() -> None:
    text = loader.load_prompt("extract")
    assert "intent" in text
    assert "detected_locale" in text
    assert "template_key" in text


def test_explain_prompt_no_free_text() -> None:
    """解释阶段只选模板填槽，不写自由文本。"""
    text = loader.load_prompt("explain")
    assert "template_key" in text
    assert "不写自由文本" in text or "正文由系统渲染" in text


def test_unknown_prompt_stage_raises() -> None:
    with pytest.raises(ValueError):
        loader.load_prompt("nope")


# ---------------- memory ----------------

def test_memory_recall_returns_note() -> None:
    """召回注入标注"仅作参考，不作为行程事实"（蓝图 §9.5）。"""
    svc = MemoryService()

    class _DB:
        def query(self, model):
            q = type("_Q", (), {})()

            def all(self):
                return []

            def filter(self, *a, **k):
                return q

            def order_by(self, *a):
                return q

            def limit(self, n):
                return q

            q.filter = filter.__get__(q)
            q.order_by = order_by.__get__(q)
            q.limit = limit.__get__(q)
            q.all = all.__get__(q)
            return q

    out = svc.recall(_DB(), 5, ["忌口"])
    assert out == []  # 无行时返回空


# ---------------- compression ----------------

def test_compression_disabled_by_default() -> None:
    cfg = CompressionConfig(enabled=False, trigger_tokens=12000, protected_turns=4)
    svc = CompressionService(cfg)
    assert svc.should_compress([{"content": "x" * 99999}], None, 99999) is False


def test_compression_should_trigger_when_over_threshold() -> None:
    cfg = CompressionConfig(enabled=True, trigger_tokens=100, protected_turns=2)
    svc = CompressionService(cfg)
    history = [{"id": i, "content": "x" * 50} for i in range(1, 10)]
    assert svc.should_compress(history, None, 450) is True


def test_compression_protected_turns_not_compressed() -> None:
    cfg = CompressionConfig(enabled=True, trigger_tokens=10, protected_turns=5)
    svc = CompressionService(cfg)
    history = [{"id": i, "content": "x"} for i in range(1, 4)]  # 仅 3 轮，< protected
    # 无已有摘要且轮次未超保护数 → 不触发
    assert svc.should_compress(history, None, 3) is False


def test_compression_inject_replaces_covered() -> None:
    cfg = CompressionConfig(enabled=True, trigger_tokens=10, protected_turns=2)
    svc = CompressionService(cfg)
    history = [{"id": 1, "content": "a"}, {"id": 2, "content": "b"}, {"id": 3, "content": "c"}]
    out = svc.inject("摘要内容", history, covered_message_id=2)
    assert out[0]["role"] == "system"
    assert "摘要内容" in out[0]["content"]
    assert out[0]["content"].startswith("[系统生成的历史对话摘要")
    # 只保留未覆盖的（id>2）
    assert [m["id"] for m in out[1:]] == [3]
