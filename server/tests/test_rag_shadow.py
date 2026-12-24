"""Task 3：RAG 过滤传参、`rag_call` 埋点、影子对比测试。"""
from __future__ import annotations

import os
from typing import Any

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402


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
    def __init__(self, rows=None, sources=None):
        self.rows = rows or []
        self.sources = sources or []

    def query(self, model):
        return _FakeQuery(self.rows if model.__name__ == "FactRecord" else self.sources)

    def get(self, model, ident):
        return None


def _chunk():
    return {
        "chunk_id": "fact_1_zh-CN", "doc_title": "测试景区", "updated_at": "2026-12-01",
        "source": "x", "access_level": "public", "category": "hours", "lang": "zh-CN",
        "country": "CN", "content": "08:00-17:00", "score": 0.85,
    }


# ------------------------------------------------------------------ 过滤传参
def test_generate_rag_answer_passes_filter_params(monkeypatch) -> None:
    """RAG 调 hybrid_search 时必须传 valid_only=True 与配置的 max_age_months。"""
    from app.agent import rag_generation as rg
    from app.facts import vector

    captured: dict[str, Any] = {}

    def fake_hybrid(db, q, **kw):
        captured.update(kw)
        return []  # 空检索 → 直接兜底，不调 LLM

    monkeypatch.setattr(vector, "hybrid_search", fake_hybrid)
    monkeypatch.setattr(rg, "chunks_from_hits", lambda db, hits, locale=None: [])

    import asyncio

    res = asyncio.run(rg.generate_rag_answer(_FakeDB(), "测试", complete_fn=lambda *a, **k: None))
    assert res.fallback is True
    assert captured.get("valid_only") is True
    assert captured.get("max_age_months") == 24


def test_rag_call_log_has_required_fields(monkeypatch, caplog) -> None:
    """每次 RAG 调用（含兜底）都记 `rag_call`，字段齐全且不记录原文。"""
    from app.agent import rag_generation as rg
    from app.facts import vector

    monkeypatch.setattr(vector, "hybrid_search", lambda db, q, **kw: [])
    monkeypatch.setattr(rg, "chunks_from_hits", lambda db, hits, locale=None: [])

    import asyncio

    with caplog.at_level("INFO", logger="zhiyou.agent.rag_generation"):
        asyncio.run(rg.generate_rag_answer(
            _FakeDB(), "西街门票多少钱", user_lang="zh-CN", complete_fn=lambda *a, **k: None))
    calls = [r for r in caplog.records if r.message == "rag_call"]
    assert calls, "应记录 rag_call"
    fields = getattr(calls[0], "extra_fields", None) or {}
    assert fields.get("route") == "rag"
    assert fields.get("locale") == "zh-CN"
    assert fields.get("country") == "CN"
    assert "retrieval_hit" in fields and "top_score" in fields
    assert "chunks" in fields and "intent_type" in fields and "confidence" in fields
    assert "fallback" in fields and "guard_issues" in fields and "llm_retry" in fields
    assert "latency_ms" in fields and "query_len" in fields and "query_hash" in fields
    # 不记录用户原文
    assert "西街门票多少钱" not in (calls[0].getMessage() or "")


# ------------------------------------------------------------------ 影子
def test_should_shadow_ratio_bounds() -> None:
    from app.agent.rag_shadow import should_shadow

    assert should_shadow("任意问题", 0) is False
    assert should_shadow("任意问题", 0.0) is False
    assert should_shadow("任意问题", 1.0) is True
    assert should_shadow("任意问题", 2.0) is True


def test_should_shadow_is_deterministic() -> None:
    from app.agent.rag_shadow import should_shadow

    q = "遇龙河竹筏哪些人不能坐"
    assert should_shadow(q, 0.5) == should_shadow(q, 0.5)


def test_compare_answers_metrics() -> None:
    from app.agent.rag_shadow import compare_answers

    diff = compare_answers(
        "门票 60 元，08:00 开门",
        "门票 60 元，开放时间 08:00。",
        rag_citations=[{"chunk_id": "fact_1", "doc_title": "x"}],
    )
    assert diff["citation_hit"] is True
    assert diff["intent_match"] is True
    assert diff["number_conflict"] == 0
    assert 0.0 <= diff["conclusion_match"] <= 1.0


async def _fake_rag(db, query, **kw):
    class _R:
        answer = "门票 60 元。"
        fallback = False
        intent_type = "可回答"
        citations = [{"chunk_id": "fact_1", "doc_title": "x"}]

    return _R()


@pytest.mark.asyncio
async def test_shadow_compare_runs_and_logs(monkeypatch, caplog) -> None:
    from app.agent import rag_shadow

    with caplog.at_level("INFO", logger="zhiyou.agent.rag_shadow"):
        diff = await rag_shadow.shadow_compare(
            _FakeDB(), "门票多少钱", "zh-CN", "门票 60 元。",
            ratio=1.0, rag_fn=_fake_rag,
        )
    assert diff is not None
    assert diff["route"] == "shadow"
    assert diff["citation_hit"] is True
    assert any(r.message == "rag_shadow_diff" for r in caplog.records)


@pytest.mark.asyncio
async def test_shadow_compare_off_ratio_returns_none(monkeypatch) -> None:
    from app.agent import rag_shadow

    called = {"n": 0}

    async def boom(db, query, **kw):
        called["n"] += 1
        raise AssertionError("不应被调用")

    diff = await rag_shadow.shadow_compare(
        _FakeDB(), "门票多少钱", "zh-CN", "门票 60 元。",
        ratio=0.0, rag_fn=boom,
    )
    assert diff is None
    assert called["n"] == 0, "比例为 0 时不得跑 RAG"


@pytest.mark.asyncio
async def test_shadow_failure_does_not_raise(monkeypatch) -> None:
    """影子内部异常必须静默吞掉，返回 None，不阻断主流程。"""
    from app.agent import rag_shadow

    async def boom(db, query, **kw):
        raise RuntimeError("检索/LLM 崩了")

    diff = await rag_shadow.shadow_compare(
        _FakeDB(), "门票多少钱", "zh-CN", "门票 60 元。",
        ratio=1.0, rag_fn=boom,
    )
    assert diff is None
