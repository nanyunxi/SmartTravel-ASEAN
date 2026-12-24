"""Task 2：回答守卫公共模块 + ReAct 接入测试。

覆盖：
- 公共守卫 `app.validator.answer_guards` 的五个判定 + 降级；
- ReAct 最终回答过守卫：数字可溯源放行、无出处拦截并降级、内部词/权限词清除、
  命中时一次带原因的重生成。

P0 对应：P0-1（无出处却带数字）、P0-2（数字与出处矛盾）。
P0-3（签证主体答反）不在守卫职责内——它是语义/主体选择问题，非字符串可判定，见交付说明。
"""
from __future__ import annotations

import os
from typing import Any

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402

from app.agent import qa_graph, qa_tools  # noqa: E402
from app.validator import answer_guards  # noqa: E402


# ------------------------------------------------------------------ 公共守卫
def test_check_numbers_passes_and_normalizes() -> None:
    assert answer_guards.check_numbers("门票 1,200 元", "门票 1200 元") == []
    assert answer_guards.check_numbers("门票 1200 元", "门票 1200 元") == []


def test_check_numbers_flags_unsourced() -> None:
    issues = answer_guards.check_numbers("门票 60 元，另收 5 元", "门票 60 元")
    assert issues and "number_not_traceable" in issues[0]
    assert "5" in issues[0]


def test_check_numbers_accepts_evidence_as_list() -> None:
    assert answer_guards.check_numbers("票价 80", ["票价 80 元"]) == []


def test_check_citations_allowed_and_denied() -> None:
    chunks = [{"chunk_id": "fact_1", "doc_title": "甲景区"}]
    assert answer_guards.check_citations("见 [来源: 甲景区]",
                                         [{"chunk_id": "fact_1", "doc_title": "甲景区"}],
                                         chunks) == []
    issues = answer_guards.check_citations(
        "见 [来源: 乙景区]", [{"chunk_id": "fact_9", "doc_title": "乙景区"}], chunks)
    assert len(issues) == 2
    assert any("chunk_not_allowed" in i for i in issues)
    assert any("source_tag" in i for i in issues)


def test_check_internal_leak_and_permission_words() -> None:
    assert answer_guards.check_internal_leak("按 chunk_id 查") != []
    assert answer_guards.check_internal_leak("门票 60 元。") == []
    assert answer_guards.check_permission_words("有 VIP 折扣", "public") != []
    assert answer_guards.check_permission_words("有 VIP 折扣", "member") == []


def test_check_language_per_locale() -> None:
    assert answer_guards.check_language("ผู้สูงอายุ 70 ปี", "th-TH") == []
    assert answer_guards.check_language("70岁以上老人", "th-TH") != []
    assert answer_guards.check_language("70 岁以上老人。", "zh-CN") == []
    assert answer_guards.check_language("Elderly over 70.", "en") == []
    assert answer_guards.check_language("70 岁以上老人。", "en") != []


def test_downgrade_keeps_number_sentences_and_others() -> None:
    out = answer_guards.downgrade_number_sentences(
        "门票 60 元。开放时间 8:00。", "开放时间 8:00")
    assert "暂无确切数字" in out
    assert "8:00" in out
    assert "60" not in out


def test_check_answer_combines_and_can_skip_language() -> None:
    issues = answer_guards.check_answer("门票 60 元", evidence="门票 50 元",
                                        user_lang="zh-CN")
    assert any("number_not_traceable" in i for i in issues)
    assert answer_guards.check_answer("门票 60 元", evidence="门票 60 元",
                                      user_lang="zh-CN") == []


# ------------------------------------------------------------------ ReAct 接入
class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *a, **k):
        return self

    def all(self):
        return self._rows

    def limit(self, n):
        return self


class _FakeDB:
    def __init__(self, rows=None):
        self.rows = rows or []

    def query(self, model):
        if model.__name__ == "FactRecord":
            return _FakeQuery(self.rows)
        return _FakeQuery([])

    def get(self, model, ident):
        return None


class _ScriptedChatModel(BaseChatModel):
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


def _tool_reply(**kw):
    return kw.get("text", "未查到可靠信息")


def _run_with_answer(monkeypatch, final_answer: str, tool_text: str,
                     citation: str, *, guard_complete=None, extra_replies=None):
    """驱动一次 ReAct：模型调 fact_hours 拿 tool_text，然后给出 final_answer。"""
    monkeypatch.setattr(
        qa_tools, "execute",
        lambda tool, args, *, db, locale: qa_tools.Answer(
            text=tool_text, citations=[citation], source="测试出处",
            answer_source="fact_records"),
    )
    replies = [
        AIMessage(content="", tool_calls=[
            {"name": "fact_hours", "args": {"poi": "西街"}, "id": "c1", "type": "tool_call"}
        ]),
        AIMessage(content=final_answer),
    ]
    replies += list(extra_replies or [])
    model = _ScriptedChatModel(replies)

    async def _guard(messages, **kw):
        if guard_complete is not None:
            return await guard_complete(messages, **kw)
        return None

    import asyncio

    return asyncio.run(qa_graph.run_qa(
        text="西街几点开门", locale="zh-CN", db=_FakeDB(), model=model,
        history=[], guard_complete=_guard,
    ))


def test_react_answer_number_traceable_passes(monkeypatch) -> None:
    out = _run_with_answer(monkeypatch, "门票 60 元。", "门票 60 元", "门票 60 元。")
    assert out.guard_issues == []
    assert out.text == "门票 60 元。"


def test_react_unsourced_number_downgraded_not_lost(monkeypatch) -> None:
    """无出处数字句被降级为固定提示，其余句子保留；不整段丢失。"""
    out = _run_with_answer(
        monkeypatch, "门票 60 元。开放时间 8:00。", "开放时间 8:00", "开放时间 8:00。",
        guard_complete=lambda *a, **k: None,
    )
    assert "暂无确切数字" in out.text
    assert "8:00" in out.text
    assert "number_not_traceable" in out.guard_issues


def test_react_internal_field_removed(monkeypatch) -> None:
    out = _run_with_answer(
        monkeypatch, "按 chunk_id 查得门票 60 元。", "门票 60 元", "门票 60 元。",
        guard_complete=lambda *a, **k: None,
    )
    assert "chunk_id" not in out.text
    assert "internal_field_leak" in out.guard_issues


def test_react_permission_word_removed(monkeypatch) -> None:
    out = _run_with_answer(
        monkeypatch, "门票 60 元，VIP 有折扣。", "门票 60 元", "门票 60 元。",
        guard_complete=lambda *a, **k: None,
    )
    assert "VIP" not in out.text and "折扣" not in out.text
    assert "permission_word_leak" in out.guard_issues


async def _guard_fix(messages, **kw):
    return ("门票 60 元。", None)


def test_react_regenerate_once_then_passes(monkeypatch) -> None:
    """命中后一次带原因的重生成，修正后守卫通过。"""
    out = _run_with_answer(
        monkeypatch, "门票 60 元和 50 元。", "门票 60 元", "门票 60 元。",
        guard_complete=_guard_fix,
    )
    assert out.guard_issues == []
    assert out.text == "门票 60 元。"


def test_guard_evidence_taken_from_collector_not_fabricated() -> None:
    """守卫证据只来自工具返回原文/引用，不另行编造。"""
    collector = {"tool_texts": ["门票 60 元"], "citations": ["门票 60 元"], "sources": ["x"]}
    assert "门票 60 元" in qa_graph._guard_evidence(collector)
    assert "60" in qa_graph._guard_evidence(collector)
    assert qa_graph._rule_codes(["number_not_traceable: 5", "x"]) == [
        "number_not_traceable", "x"]
