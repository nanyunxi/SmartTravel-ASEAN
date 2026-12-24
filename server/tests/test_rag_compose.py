"""Task 4：不变量收回代码 —— citations 自动填充 / intent 代码判定 / 置信度夹取 / 确定性拼装。"""
from __future__ import annotations

import asyncio
import json
import os

os.environ.setdefault("APP_SECRET", "test-secret")

import pytest  # noqa: E402


def _chunk(**kw):
    base = {
        "chunk_id": "fact_456_zh-CN",
        "doc_title": "遇龙河景区购票须知",
        "updated_at": "2026-12-18",
        "source": "https://example.com",
        "access_level": "public",
        "category": "taboo",
        "lang": "zh-CN",
        "country": "CN",
        "content": "1米以下儿童、70岁以上老人、孕妇不能乘坐冲坝竹筏",
        "score": 0.83,
        "conflict_group": None,
        "translations": {},
    }
    base.update(kw)
    return base


def _chunk_en():
    return _chunk(
        chunk_id="fact_456_en", lang="en",
        translations={
            "en": {"quote": "Children under 1m, seniors over 70 and pregnant women cannot ride the raft."},
            "vi-VN": {"quote": "Trẻ em dưới 1m, người cao tuổi trên 70 tuổi và phụ nữ mang thai không được đi bè."},
            "th-TH": {"quote": "เด็กสูงต่ำกว่า 1 เมตร ผู้สูงอายุกว่า 70 ปี และหญิงตั้งครรภ์ไม่สามารถขึ้นแพได้"},
        },
    )


def _good_obj(**kw):
    base = {
        "answer": "1米以下儿童、70岁以上老人、孕妇不能乘坐冲坝竹筏。[来源: 遇龙河景区购票须知]",
        "intent_type": "可回答",
        "confidence": 0.9,
        "citations": [{"chunk_id": "fact_456_zh-CN", "doc_title": "遇龙河景区购票须知",
                       "used_fact": "限乘人群"}],
        "missing_info": [],
        "follow_up_suggestions": [],
    }
    base.update(kw)
    return base


def _run_generate(monkeypatch, chunks, complete_fn, locale="zh-CN"):
    from app.agent import rag_generation as rg
    from app.facts import vector

    monkeypatch.setattr(vector, "hybrid_search",
                        lambda db, q, **kw: [{"id": 456, "score": 0.83}])
    monkeypatch.setattr(rg, "chunks_from_hits",
                        lambda db, hits, locale=None: list(chunks))
    return asyncio.run(rg.generate_rag_answer(None, "遇龙河竹筏", user_lang=locale,
                                              complete_fn=complete_fn))


# ------------------------------------------------------------------ compose 直接
def test_compose_deterministic_zh_numbers_have_context():
    from app.agent.rag_compose import compose_deterministic

    chunks = [_chunk()]
    out = compose_deterministic(chunks, "zh-CN")
    assert out["intent_type"] == "可回答"
    assert out["confidence"] == pytest.approx(0.85)
    assert "1米以下儿童" in out["answer"]
    assert "[来源: 遇龙河景区购票须知]" in out["answer"]
    assert out["citations"][0]["chunk_id"] == "fact_456_zh-CN"
    # 数字守卫：答案里的数字都来自 chunk 原文
    from app.validator.answer_guards import check_numbers

    ctx = "\n".join(c["content"] + " " + c.get("updated_at", "") for c in chunks)
    assert check_numbers(out["answer"], ctx) == []


@pytest.mark.parametrize("locale", ["zh-CN", "en", "vi-VN", "th-TH"])
def test_compose_deterministic_passes_guards_four_locales(locale):
    from app.agent.rag_compose import compose_deterministic
    from app.agent.rag_generation import validate_rag_output

    chunks = [_chunk_en()]
    out = compose_deterministic(chunks, locale)
    assert out["answer"].strip()
    assert validate_rag_output(out, chunks, access_level="public", user_lang=locale) == []


def test_compose_deterministic_conflict_two_sides():
    from app.agent.rag_compose import compose_deterministic
    from app.agent.rag_generation import validate_rag_output

    c1 = _chunk(chunk_id="fact_a_zh-CN", content="门票 60 元", conflict_group="g1",
                doc_title="来源A")
    c2 = _chunk(chunk_id="fact_b_zh-CN", content="门票 80 元", conflict_group="g1",
                doc_title="来源B")
    out = compose_deterministic([c1, c2], "zh-CN")
    assert out["intent_type"] == "部分可回答"
    assert len(out["citations"]) == 2
    assert "60" in out["answer"] and "80" in out["answer"]
    assert validate_rag_output(out, [c1, c2], access_level="public", user_lang="zh-CN") == []


# ------------------------------------------------------------------ 触发时机
def test_llm_timeout_goes_deterministic(monkeypatch):
    async def fake_complete(messages, **kw):
        raise RuntimeError("LLM_UNAVAILABLE: timeout")

    res = _run_generate(monkeypatch, [_chunk()], fake_complete)
    assert res.fallback is False, "LLM 超时应走确定性拼装而非兜底"
    assert res.answer_source == "deterministic_rag"
    assert "1米以下儿童" in res.answer
    assert res.intent_type == "可回答"
    assert res.citations[0]["chunk_id"] == "fact_456_zh-CN"


def test_number_violation_goes_deterministic(monkeypatch):
    """模型给出无出处数字 → 先走确定性拼装。"""
    obj = _good_obj(answer="门票 100 元，1米以下儿童不能坐。[来源: 遇龙河景区购票须知]")

    async def fake_complete(messages, **kw):
        return json.dumps(obj, ensure_ascii=False)

    res = _run_generate(monkeypatch, [_chunk()], fake_complete)
    assert res.answer_source == "deterministic_rag"
    assert "100" not in res.answer
    assert "1米以下儿童" in res.answer


def test_normal_llm_uses_rag(monkeypatch):
    async def fake_complete(messages, **kw):
        return json.dumps(_good_obj(), ensure_ascii=False)

    res = _run_generate(monkeypatch, [_chunk()], fake_complete)
    assert res.answer_source == "rag"
    assert res.fallback is False
    assert "1米以下儿童" in res.answer


def test_json_parse_failure_goes_deterministic(monkeypatch):
    async def fake_complete(messages, **kw):
        return "not json"

    res = _run_generate(monkeypatch, [_chunk()], fake_complete)
    assert res.answer_source == "deterministic_rag"


# ------------------------------------------------------------------ citations 自动填充
def test_citations_autofilled_from_chunk_id():
    from app.agent.rag_generation import _to_result

    obj = _good_obj(citations=[{"chunk_id": "fact_456_zh-CN", "doc_title": "模型写错的标题",
                                "used_fact": ""}])
    r = _to_result(obj, [_chunk()])
    assert r.citations[0]["doc_title"] == "遇龙河景区购票须知", "doc_title 由代码纠正"
    assert r.citations[0]["used_fact"]
    # answer 正文的来源标注也被纠正，不会因模型写错标题而失败
    assert "[来源: 遇龙河景区购票须知]" in r.answer
    assert "模型写错的标题" not in r.answer


def test_answer_source_tag_corrected_not_failed():
    from app.agent.rag_generation import _to_result, validate_rag_output

    obj = _good_obj(answer="1米以下儿童不能坐。[来源: 错误标题]")
    r = _to_result(obj, [_chunk()])
    assert "错误标题" not in r.answer
    assert validate_rag_output(_good_obj(answer=r.answer), [_chunk()],
                               access_level="public", user_lang="zh-CN") == []


def test_hallucinated_chunk_id_blocked():
    from app.agent.rag_generation import validate_rag_output

    obj = _good_obj(citations=[{"chunk_id": "fact_999_zh-CN", "doc_title": "遇龙河景区购票须知"}])
    issues = validate_rag_output(obj, [_chunk()], access_level="public", user_lang="zh-CN")
    assert any("citation" in i for i in issues), issues


# ------------------------------------------------------------------ intent / 置信度
def test_intent_code_determined_and_confidence_clamped():
    from app.agent.rag_generation import _to_result

    obj = _good_obj(intent_type="信息不足", confidence=0.99)
    r = _to_result(obj, [_chunk()])
    assert r.intent_type == "可回答", "有检索命中时代码判定为可回答，压过模型"
    assert r.confidence == pytest.approx(0.99), "可回答区间上限 1.0，0.99 保留"

    obj2 = _good_obj(intent_type="可回答", confidence=0.2)
    r2 = _to_result(obj2, [_chunk()])
    assert r2.confidence == pytest.approx(0.8), "可回答区间下限 0.8，0.2 被夹取到 0.8"


def test_intent_partial_when_conflict():
    from app.agent.rag_generation import decide_intent

    c1 = _chunk(chunk_id="fact_a_zh-CN", conflict_group="g1")
    c2 = _chunk(chunk_id="fact_b_zh-CN", conflict_group="g1")
    assert decide_intent([c1, c2]) == "部分可回答"
    assert decide_intent([_chunk()]) == "可回答"
    assert decide_intent([]) == "信息不足"


def test_clamp_confidence_bands():
    from app.agent.rag_compose import clamp_confidence

    assert clamp_confidence("可回答", 0.2) == pytest.approx(0.8)
    assert clamp_confidence("可回答", 0.95) == pytest.approx(0.95)
    assert clamp_confidence("部分可回答", 0.9) == pytest.approx(0.79)
    assert clamp_confidence("部分可回答", 0.1) == pytest.approx(0.5)
    assert clamp_confidence("信息不足", 0.9) == pytest.approx(0.3)


def test_compose_localized_date_and_conflict_tail_no_chinese():
    """12-24 Task 3：非中文答案的更新日期本地化；冲突尾句不再夹带中文。"""
    from app.agent.rag_compose import compose_deterministic

    ch = _chunk_en()
    out_zh = compose_deterministic([ch], "zh-CN")
    assert "2026 年 12 月" in out_zh["answer"]
    out_en = compose_deterministic([ch], "en")
    assert "December 2026" in out_en["answer"]
    assert "年" not in out_en["answer"]
    out_vi = compose_deterministic([ch], "vi-VN")
    assert "tháng 12 năm 2026" in out_vi["answer"]
    out_th = compose_deterministic([ch], "th-TH")
    assert "ธันวาคม 2026" in out_th["answer"]
    # 非中文引用的 used_fact 用目标语 quote，而非中文原文
    assert "Children under 1m" in out_en["citations"][0]["used_fact"]
    assert "Trẻ em" in out_vi["citations"][0]["used_fact"]

    c1 = _chunk(chunk_id="fact_a_en", content="Ticket 60 yuan", conflict_group="g1",
                doc_title="A", lang="en")
    c2 = _chunk(chunk_id="fact_b_en", content="Ticket 80 yuan", conflict_group="g1",
                doc_title="B", lang="en")
    out_c = compose_deterministic([c1, c2], "en")
    assert "存在不同说法" not in out_c["answer"]
    assert "60" in out_c["answer"] and "80" in out_c["answer"]


def test_rag_generation_does_not_enable_token_stream(monkeypatch):
    """12-24 Task 4：RAG 生成需完整 JSON 过守卫，不启用 token 流式。"""
    calls = []

    async def fake_complete(messages, **kw):
        calls.append(kw)
        return json.dumps({"answer": "1米以下儿童不能坐。[来源: 遇龙河景区购票须知]",
                           "intent_type": "可回答", "confidence": 0.9,
                           "citations": [{"chunk_id": "fact_456_zh-CN",
                                          "doc_title": "遇龙河景区购票须知",
                                          "used_fact": "限乘人群"}],
                           "missing_info": [], "follow_up_suggestions": []},
                          ensure_ascii=False)

    res = _run_generate(monkeypatch, [_chunk()], fake_complete)
    assert calls and calls[0].get("json_mode") is True
    assert not calls[0].get("stream")
    assert res.answer_source == "rag"


def test_rag_llm_timeout_is_total_budget_not_per_attempt(monkeypatch):
    """12-24 Task 4：JSON 重试不得把 RAG LLM 等待叠加成 2×RAG_LLM_TIMEOUT_S。"""
    import time as _time

    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "rag_llm_timeout_s", 0.5)
    calls = {"n": 0, "timeouts": []}

    async def fake_complete(messages, **kw):
        calls["n"] += 1
        calls["timeouts"].append(kw.get("timeout_s"))
        await asyncio.sleep(min(0.3, float(kw.get("timeout_s") or 0.3)))
        return "still not json"

    t0 = _time.monotonic()
    res = _run_generate(monkeypatch, [_chunk()], fake_complete)
    elapsed = _time.monotonic() - t0
    assert res.answer_source == "deterministic_rag"
    assert elapsed < 0.8, f"总耗时 {elapsed:.2f}s 超过预算上限"
    assert calls["n"] <= 2
    assert calls["timeouts"][0] <= 0.5
    if calls["n"] == 2:
        assert calls["timeouts"][1] <= 0.25, "第二次尝试只能用剩余预算"
