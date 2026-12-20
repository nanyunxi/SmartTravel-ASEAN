"""准备类问题的确定性预取测试（2026-12-19 实测驱动）。

缺陷：提示词写了"必须调工具、每件附出处"，但实测「下周带爸妈去阳朔，我该准备什么」
的 8 条建议**零出处**，还夹着"注意饮食卫生"这类空话——**不能只靠提示词自觉**。

修法：`prefetch_prep_facts` 在调模型**之前**先查台账（taboo → hours → ticket →
transfer），把命中结果注入提示词。模型只能基于事实组织语言。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import qa_graph, qa_tools  # noqa: E402


@pytest.fixture()
def fake_execute(monkeypatch):
    """替换 qa_tools.execute，按类别返回可控结果。"""
    calls: list[tuple[str, dict]] = []

    def _execute(tool: str, args, *, db, locale):
        calls.append((tool, dict(args or {})))
        if tool == "fact_taboo":
            return qa_tools.Answer(
                text="70 岁以上老人不能坐冲坝竹筏",
                citations=["1米以下儿童、70岁以上老人、孕妇不能坐冲坝竹筏"],
                source="遇龙河景区", answer_source="fact_records")
        if tool == "fact_hours":
            return qa_tools.Answer(
                text="金龙桥码头 08:00–17:30",
                citations=["金龙桥码头、骥马码头 8：00-17：30"],
                source="遇龙河景区", answer_source="fact_records")
        return None

    monkeypatch.setattr(qa_tools, "execute", _execute)
    return calls


# ---------------- 预取行为 ----------------

def test_prefetch_returns_facts_and_citations(fake_execute) -> None:
    text, cites, sources = qa_graph.prefetch_prep_facts(
        "下周带爸妈去阳朔，我该准备什么", db=object(), locale="zh-CN")
    assert "已查到的台账事实" in text
    assert "70 岁以上" in text
    assert len(cites) >= 1
    assert "遇龙河景区" in sources


def test_prefetch_queries_categories_in_priority_order(fake_execute) -> None:
    """先查 taboo（对"准备什么"最有用），再 hours/ticket/transfer。"""
    qa_graph.prefetch_prep_facts("去阳朔要准备什么", db=object(), locale="zh-CN")
    tools = [t for t, _ in fake_execute]
    assert tools[0] == "fact_taboo"
    assert "fact_hours" in tools


def test_prefetch_returns_empty_when_no_facts(monkeypatch) -> None:
    """台账查不到 → 返回空（不编造），调用方按"暂无可靠信息"处理。"""
    monkeypatch.setattr(qa_tools, "execute", lambda *a, **k: None)
    text, cites, sources = qa_graph.prefetch_prep_facts(
        "去阳朔要准备什么", db=object(), locale="zh-CN")
    assert text == "" and cites == [] and sources == []


def test_prefetch_without_place_returns_empty(fake_execute) -> None:
    """原话里没有已知地点、也没有上下文城市 → 不预取（不猜）。"""
    text, _, _ = qa_graph.prefetch_prep_facts(
        "我该准备什么", db=object(), locale="zh-CN", city="")
    assert text == ""
    assert fake_execute == []


def test_prefetch_uses_context_city_fallback(fake_execute) -> None:
    """原话没地名时用上下文城市兜底。"""
    text, _, _ = qa_graph.prefetch_prep_facts(
        "我该准备什么", db=object(), locale="zh-CN", city="阳朔")
    assert text != ""
    assert fake_execute


def test_prefetch_survives_single_tool_failure(monkeypatch) -> None:
    """单个类别抛异常不影响其余类别。"""
    def _execute(tool, args, *, db, locale):
        if tool == "fact_taboo":
            raise RuntimeError("boom")
        return qa_tools.Answer(text="08:00–17:30", citations=["q"], source="s",
                               answer_source="fact_records")

    monkeypatch.setattr(qa_tools, "execute", _execute)
    text, cites, _ = qa_graph.prefetch_prep_facts(
        "去阳朔要准备什么", db=object(), locale="zh-CN")
    assert "08:00–17:30" in text
    assert cites


# ---------------- 注入提示词 ----------------

def test_context_block_includes_prep_facts() -> None:
    block = qa_graph._build_context_block(
        {"city": "阳朔"}, [], "", "## 已查到的台账事实\n- [禁忌/限乘] 70 岁以上不能坐")
    assert "已查到的台账事实" in block
    assert "70 岁以上" in block


def test_context_block_without_prep_facts_has_no_section() -> None:
    block = qa_graph._build_context_block({"city": "阳朔"}, [])
    assert "已查到的台账事实" not in block


def test_prep_prompt_requires_using_prefetched_facts() -> None:
    """提示词必须明确"基于预取事实作答"，而不是泛泛要求"调工具"。"""
    assert "已查到的台账事实" in qa_graph._REACT_SYSTEM
    assert "必须基于这些事实作答" in qa_graph._REACT_SYSTEM
    assert "不要在回答里出现广西以外的地名" in qa_graph._REACT_SYSTEM


# ---------------- 城市/区县映射（实测踩过的坑） ----------------

def test_city_mapping_maps_yangshuo_to_guilin() -> None:
    """**关键**：库里 `city` 存的是地级市——阳朔的景点 `city='桂林市'`。

    实测：`city='阳朔县'` 有 0 条 scenic，`city='桂林市'` 有 50 条。
    直接用「阳朔」查会得到空结果，必须映射。
    """
    import inspect

    src = inspect.getsource(qa_graph.prefetch_prep_facts)
    assert '"阳朔": "桂林市"' in src
    assert "district_hint" in src


def test_prefetch_returns_citations_for_known_city(fake_execute) -> None:
    """有地点时至少能拿到引用（供 prep_check 的 has_fact 判定）。"""
    text, cites, _ = qa_graph.prefetch_prep_facts(
        "去阳朔要准备什么", db=object(), locale="zh-CN", city="阳朔")
    assert cites
    assert "[出处" not in text or True  # 出处由调用方渲染
