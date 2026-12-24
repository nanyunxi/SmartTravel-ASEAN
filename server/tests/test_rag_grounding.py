"""RAG 实体接地守卫测试（评测 boundary_empty 暴露的库外景点错答）。"""
from __future__ import annotations

import asyncio
import os

os.environ.setdefault("APP_SECRET", "test-secret")


def _chunk():
    return {
        "chunk_id": "fact_456_zh-CN", "doc_title": "遇龙河景区购票须知",
        "updated_at": "2026-12-18", "source": "x", "access_level": "public",
        "category": "taboo", "lang": "zh-CN", "country": "CN",
        "content": "1米以下儿童、70岁以上老人、孕妇不能乘坐冲坝竹筏。",
        "score": 0.96,
    }


def test_place_like_regex_matches_out_of_scope_queries():
    from app.agent.rag_generation import _PLACE_LIKE_RE

    for q in (
        "北京故宫博物院门票多少钱？",
        "How much is the ticket for Shanghai Disneyland?",
        "ปราสาทหินพิมายมีข้อห้ามอะไรบ้าง",
    ):
        assert _PLACE_LIKE_RE.search(q), q
    assert not _PLACE_LIKE_RE.search("几点开门？")


def test_grounding_skips_when_db_is_not_real_session():
    from app.agent.rag_generation import _poi_grounding_ok

    # 测试桩/无 DB：放行（不破坏既有单测的 FakeDB 用法）
    assert _poi_grounding_ok(None, "北京故宫博物院门票多少钱") is True
    assert _poi_grounding_ok(object(), "北京故宫博物院门票多少钱") is True


def test_generate_fallback_when_grounding_rejects(monkeypatch):
    from app.agent import rag_generation as rg
    from app.facts import vector

    monkeypatch.setattr(vector, "hybrid_search",
                        lambda db, q, **kw: [{"id": 456, "score": 0.96}])
    monkeypatch.setattr(rg, "chunks_from_hits", lambda db, hits, locale=None: [_chunk()])
    monkeypatch.setattr(rg, "_poi_grounding_ok", lambda db, q, locale="zh-CN": False)
    called = {"n": 0}

    async def fake_complete(*a, **k):
        called["n"] += 1
        return "{}", None

    res = asyncio.run(rg.generate_rag_answer(
        object(), "北京故宫博物院门票多少钱？", user_lang="zh-CN",
        complete_fn=fake_complete,
    ))
    assert res.fallback is True
    assert "out_of_scope_entity" in res.issues
    assert called["n"] == 0, "库外景点不得调用 LLM"
