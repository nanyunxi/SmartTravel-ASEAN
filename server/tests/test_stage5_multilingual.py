"""Stage 5：多语术语表与入境游专项工具测试。

覆盖：
- 四语术语表完整性（zh-CN / en / vi-VN / th-TH 每主题都有术语，不机翻硬凑）；
- 按语种构造检索词（目标语种术语命中）；
- 入境游工具带出处与查询时点、无结果诚实返回 None；
- 主对话 Agent 已注册 entry_guide 工具，且提示词注入当前语种术语。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import dialogue_graph, entry_guide, glossary  # noqa: E402
from app.schemas.brief import PlanningBrief  # noqa: E402
from app.schemas.slots import SlotsIn  # noqa: E402

_LOCALES = ("zh-CN", "en", "vi-VN", "th-TH")


# ---------------------------------------------------------------- 术语表

@pytest.mark.parametrize("topic", list(glossary.topics()))
@pytest.mark.parametrize("locale", _LOCALES)
def test_glossary_has_terms_for_every_topic_and_locale(topic, locale) -> None:
    """每个主题在四种语言下都有人工核对的术语，不允许缺失（否则会机翻硬凑）。"""
    terms = glossary.terms(topic, locale)
    assert terms, f"主题 {topic} 在 {locale} 下缺少术语"


def test_glossary_build_query_uses_target_locale_terms() -> None:
    q = glossary.build_query("visa", "vi-VN", "桂林")
    assert "桂林" in q
    assert any(t in q for t in glossary.terms("visa", "vi-VN"))


def test_glossary_unknown_topic_returns_empty() -> None:
    assert glossary.terms("nonexistent", "zh-CN") == []


def test_glossary_block_contains_current_locale_terms() -> None:
    block = glossary.glossary_block("th-TH")
    assert "วีซ่า" in block
    assert "การชำระเงิน" in block


# ---------------------------------------------------------------- 入境游工具

def test_entry_guide_returns_sourced_answer_with_fresh_at(monkeypatch) -> None:
    fake = [{"title": "桂林入境签证政策", "url": "https://example.com/visa",
             "snippet": "东盟游客可享免签政策。"}]
    monkeypatch.setattr(entry_guide.web_search_mod, "search", lambda query, max_results=3: fake)
    ans = entry_guide.guide("visa", city="桂林", locale="zh-CN")
    assert ans is not None
    assert "桂林入境签证政策" in ans.text
    assert any("example.com" in c for c in ans.citations)
    assert ans.fresh_at is not None
    assert ans.answer_source == "entry_guide"


def test_entry_guide_no_results_returns_none(monkeypatch) -> None:
    monkeypatch.setattr(entry_guide.web_search_mod, "search", lambda query, max_results=3: [])
    assert entry_guide.guide("visa", city="桂林", locale="zh-CN") is None


def test_entry_guide_unknown_topic_returns_none() -> None:
    assert entry_guide.guide("unknown", locale="zh-CN") is None


def test_entry_guide_execute_swallows_errors(monkeypatch) -> None:
    def boom(query, max_results=3):
        raise RuntimeError("network down")

    monkeypatch.setattr(entry_guide.web_search_mod, "search", boom)
    assert entry_guide.execute("visa", {}, locale="zh-CN") is None


# ---------------------------------------------------------------- Agent 集成

def test_dialogue_agent_registers_entry_guide_tool() -> None:
    runtime = dialogue_graph.DialogueRuntime(
        db=None, locale="zh-CN",
        brief=PlanningBrief(slots=SlotsIn(locale="zh-CN"), language="zh-CN"),
    )
    names = {t.name for t in dialogue_graph._make_dialogue_tools(runtime)}
    assert "entry_guide" in names
    assert {"submit_brief", "ask_slot", "update_brief",
            "get_conversation_state", "get_last_plan"} <= names
    # 8 个只读事实工具也必须在（复用 qa_tools，不另造）
    assert {"fact_hours", "fact_ticket", "fact_taboo", "fact_transfer",
            "weather", "recommend_pois", "poi_search", "web_search"} <= names


def test_dialogue_system_prompt_injects_locale_glossary() -> None:
    runtime = dialogue_graph.DialogueRuntime(
        db=None, locale="vi-VN",
        brief=PlanningBrief(slots=SlotsIn(locale="vi-VN"), language="vi-VN"),
    )
    prompt = dialogue_graph._system_prompt(runtime)
    assert "thị thực" in prompt          # 越南语签证术语
    assert "thanh toán" in prompt        # 越南语支付术语
    assert "入境游主题查询指引" in prompt
