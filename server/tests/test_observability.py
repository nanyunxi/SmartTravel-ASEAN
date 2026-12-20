"""可观测与回归测试（产品化改造 任务6）。

要求：
- 每条记忆写入/召回/反馈校准落 `runner.trace`；
- 问答轨 trace 记录读了哪条记忆、用了哪个工具；
- trace 不记 prompt 全文 / 用户原文（防泄露、防膨胀）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.agent.runner import _MAX_TRACE_FIELDS, _MAX_TRACE_STR, RunTrace, ToolResult, _compact  # noqa: E402

# ---------------- trace 记录 data ----------------

def test_record_tool_keeps_data() -> None:
    """任务6 核心：工具调用的 data 不再被丢弃（否则记忆/追问/闸门无法观测）。"""
    trace = RunTrace()
    trace.record_tool(ToolResult(name="memory_written", status="ok",
                                 data={"ids": [1, 2], "slot": "rhythm"}))
    step = trace.steps[-1]
    assert step["kind"] == "tool"
    assert step["name"] == "memory_written"
    assert step["data"] == {"ids": [1, 2], "slot": "rhythm"}


def test_record_tool_without_data_unchanged() -> None:
    """没有 data 时保持原样（向后兼容既有断言）。"""
    trace = RunTrace()
    trace.record_tool(ToolResult(name="search_facts", status="ok"))
    assert trace.steps[-1] == {"kind": "tool", "name": "search_facts", "status": "ok"}


def test_record_tool_compacts_large_data() -> None:
    """超长/超多字段被压缩，防止 trace 无界膨胀。"""
    trace = RunTrace()
    big = {f"k{i}": "x" * 500 for i in range(50)}
    trace.record_tool(ToolResult(name="t", status="ok", data=big))
    data = trace.steps[-1]["data"]
    assert len(data) <= _MAX_TRACE_FIELDS
    assert all(len(v) <= _MAX_TRACE_STR for v in data.values())


# ---------------- _compact 行为 ----------------

def test_compact_truncates_long_string() -> None:
    assert len(_compact("a" * 500)) == _MAX_TRACE_STR


def test_compact_limits_dict_fields() -> None:
    out = _compact({f"k{i}": i for i in range(20)})
    assert len(out) == _MAX_TRACE_FIELDS


def test_compact_limits_list_items() -> None:
    out = _compact(list(range(20)))
    assert len(out) == _MAX_TRACE_FIELDS


def test_compact_preserves_scalars() -> None:
    assert _compact(1) == 1
    assert _compact(1.5) == 1.5
    assert _compact(True) is True
    assert _compact(None) is None


def test_compact_stringifies_unknown() -> None:
    class Weird:
        def __str__(self):
            return "weird"

    assert _compact(Weird()) == "weird"


def test_compact_nested_one_level() -> None:
    out = _compact({"a": {"b": 1}, "c": [1, 2]})
    assert out == {"a": {"b": 1}, "c": [1, 2]}


# ---------------- 不泄露原文 ----------------

def test_trace_does_not_carry_user_text() -> None:
    """trace 只留结构化摘要：即使 data 里混进长文本，也会被截断。"""
    trace = RunTrace()
    long_text = "用户原话" * 200
    trace.record_tool(ToolResult(name="qa", status="ok",
                                 data={"preview": long_text, "count": 1}))
    step = trace.steps[-1]
    assert len(step["data"]["preview"]) <= _MAX_TRACE_STR
    assert step["data"]["count"] == 1


def test_trace_steps_accumulate() -> None:
    trace = RunTrace()
    trace.record_llm("deepseek", "glm-4-flash", 100, "extract")
    trace.record_tool(ToolResult(name="memory_written", status="ok", data={"ids": [1]}))
    trace.record_tool(ToolResult(name="clarify_ask", status="ok",
                                 data={"slot": "start_date", "reason": "missing_date"}))
    assert len(trace.steps) == 3
    assert trace.token_total == 100
    kinds = [s["kind"] for s in trace.steps]
    assert kinds == ["llm", "tool", "tool"]


def test_trace_records_clarify_and_confirm() -> None:
    """追问判定与确认闸门都要可观测（任务6 要求的能力覆盖）。"""
    trace = RunTrace()
    for name, data in (
        ("clarify_ask", {"slot": "strength", "reason": "missing_ability"}),
        ("clarify_inferred", {"slot": "rhythm", "from": "memory"}),
        ("confirm_replan", {"change": {"type": "add_poi"}, "day_index": 1}),
        ("memory_suggestion", {"value": "偏好慢节奏", "evidence": 2}),
    ):
        trace.record_tool(ToolResult(name=name, status="ok", data=data))
    names = [s["name"] for s in trace.steps]
    assert "clarify_ask" in names
    assert "clarify_inferred" in names
    assert "confirm_replan" in names
    assert "memory_suggestion" in names
