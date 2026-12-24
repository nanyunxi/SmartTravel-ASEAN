"""Task 3：三类边界端到端 fixture（SQLite 内存 DB）：冲突组 / 过期 / 权限。

不是「库内无数据 → 跳过」：用 SQLite 真实建表 + ORM 写入 FactRecord/FactSource，
通过真实 hybrid_search → chunks_from_hits → render_chunks/prompt → validate_rag_output /
generate_rag_answer 链路验证。
"""
from __future__ import annotations

import asyncio
import os
from datetime import date, datetime, timezone

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402


@pytest.fixture
def sqlite_db(monkeypatch):
    """SQLite 内存 DB：建 FactSource + FactRecord 两张表并种入 fixture。"""
    from sqlalchemy import Integer
    from sqlalchemy.schema import DefaultClause

    from app.models import FactRecord, FactSource

    for table in (FactSource.__table__, FactRecord.__table__):
        for col in table.columns:
            kind = type(col.type).__name__
            if kind in ("JSONB", "ARRAY"):
                from sqlalchemy import JSON

                col.type = JSON()
            if col.primary_key and kind == "BigInteger":
                col.type = Integer()
            if col.server_default is not None:
                from sqlalchemy import text as _sa_text

                col.server_default = DefaultClause(
                    _sa_text("(strftime('%Y-%m-%dT%H:%M:%f', 'now') || '+00:00')"))

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    FactSource.__table__.create(engine)
    FactRecord.__table__.create(engine)
    S = sessionmaker(bind=engine, expire_on_commit=False)
    s = S()
    now = datetime.now(timezone.utc)
    s.add_all([
        FactSource(id=1, title="来源A", publisher="测试", url=None,
                   source_type="official", fetched_at=now),
        FactSource(id=2, title="来源B", publisher="测试", url=None,
                   source_type="official", fetched_at=now),
    ])
    def _rec(**kw):
        base = dict(
            category="ticket", poi_id=None, question="测试景区门票多少钱？",
            answer_text="门票 60 元", answer_value={}, source_id=1,
            source_quote="门票 60 元", locator="正文", fetched_at=now,
            valid_until=date(2030, 1, 1), review_due_at=None, status="active",
            conflict_group=None, verified_level="A", constraint_grade="reference",
            search_tokens="", translations={},
        )
        base.update(kw)
        return FactRecord(**base)
    s.add_all([
        _rec(id=101, fact_key="test:conflict:a", answer_text="门票 60 元",
             source_quote="门票 60 元", source_id=1, conflict_group="g-test"),
        _rec(id=102, fact_key="test:conflict:b", answer_text="门票 80 元",
             source_quote="门票 80 元", source_id=2, conflict_group="g-test"),
        _rec(id=103, fact_key="test:expired", answer_text="过期门票 50 元",
             source_quote="过期门票 50 元", valid_until=date(2020, 1, 1)),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


def _no_poi(monkeypatch):
    from app.facts import vector

    monkeypatch.setattr(vector, "_extract_poi_ids", lambda db, q: [])


# ------------------------------------------------------------------ 冲突组
def test_conflict_group_both_chunks_enter_prompt(sqlite_db, monkeypatch) -> None:
    from app.agent import rag_generation as rg
    from app.facts import vector

    _no_poi(monkeypatch)
    monkeypatch.setattr(vector, "vector_recall", lambda db, q, **kw: [
        {"fact_id": 101, "score": 0.93, "locale": "zh-CN"},
        {"fact_id": 102, "score": 0.91, "locale": "zh-CN"},
    ])
    hits = vector.hybrid_search(sqlite_db, "测试景区门票多少钱？",
                                top_n=20, limit=5, locale="zh-CN")
    assert {h["id"] for h in hits} == {101, 102}, "同 conflict_group 两条都应进入召回"

    chunks = rg.chunks_from_hits(sqlite_db, hits, locale="zh-CN")
    assert len(chunks) == 2
    assert {c.get("conflict_group") for c in chunks} == {"g-test"}
    rendered = rg.render_chunks(chunks)
    assert "门票 60 元" in rendered and "门票 80 元" in rendered
    assert "来源A" in rendered and "来源B" in rendered

    prompt = rg.render_prompt(rg.load_system_template(), {
        "today": "2026-12-22", "user_id": "1", "access_level": "public",
        "user_lang": "zh-CN", "user_preferences": "无", "query": "测试景区门票多少钱？",
        "retrieved_chunks": rendered,
    })
    assert "门票 60 元" in prompt and "门票 80 元" in prompt, "两条冲突事实都要进提示词"


def test_conflict_validator_accepts_both_sides_rejects_single_conclusion(sqlite_db, monkeypatch) -> None:
    from app.agent import rag_generation as rg
    from app.facts import vector

    _no_poi(monkeypatch)
    monkeypatch.setattr(vector, "vector_recall", lambda db, q, **kw: [
        {"fact_id": 101, "score": 0.93, "locale": "zh-CN"},
        {"fact_id": 102, "score": 0.91, "locale": "zh-CN"},
    ])
    hits = vector.hybrid_search(sqlite_db, "测试景区门票多少钱？", top_n=20, limit=5, locale="zh-CN")
    chunks = rg.chunks_from_hits(sqlite_db, hits, locale="zh-CN")
    cids = [c["chunk_id"] for c in chunks]

    good = {
        "answer": "关于门票目前有两种说法：门票 60 元 [来源: 来源A]；门票 80 元 [来源: 来源B]。"
                  "两处存在不同说法，建议出行前向官方确认。",
        "intent_type": "部分可回答", "confidence": 0.6,
        "citations": [{"chunk_id": cids[0], "doc_title": "来源A", "used_fact": "门票 60 元"},
                      {"chunk_id": cids[1], "doc_title": "来源B", "used_fact": "门票 80 元"}],
        "missing_info": ["以哪一来源为准"], "follow_up_suggestions": [],
    }
    assert rg.validate_rag_output(good, chunks) == []

    bad_single = dict(good)
    bad_single["answer"] = "门票 60 元 [来源: 来源A]"
    bad_single["intent_type"] = "可回答"
    bad_single["confidence"] = 0.9
    bad_single["citations"] = [good["citations"][0]]
    issues = rg.validate_rag_output(bad_single, chunks)
    assert any("conflict" in i for i in issues), issues
    assert any("conflict_unresolved" in i for i in issues)
    assert any("conflict_not_disclosed" in i for i in issues)


# ------------------------------------------------------------------ valid_until 过期
def test_expired_valid_only_filtered_and_generate_fallbacks(sqlite_db, monkeypatch) -> None:
    from app.agent import rag_generation as rg
    from app.facts import vector

    _no_poi(monkeypatch)
    monkeypatch.setattr(vector, "vector_recall", lambda db, q, **kw: [
        {"fact_id": 103, "score": 0.95, "locale": "zh-CN"},
    ])
    called = {"n": 0}

    async def fake_llm(*a, **k):
        called["n"] += 1
        return "{}", None

    res = asyncio.run(rg.generate_rag_answer(
        sqlite_db, "过期门票多少钱？", user_lang="zh-CN", complete_fn=fake_llm))
    assert res.fallback is True
    assert called["n"] == 0, "过期事实被 valid_only 过滤后不得调用 LLM"
    assert "过期门票 50 元" not in (res.answer or "")


def test_expired_default_valid_only_false_still_returns_old_path(sqlite_db, monkeypatch) -> None:
    """不回归：valid_only=False（旧链路默认）仍能取到过期事实。"""
    from app.facts import vector

    _no_poi(monkeypatch)
    monkeypatch.setattr(vector, "vector_recall", lambda db, q, **kw: [
        {"fact_id": 103, "score": 0.95, "locale": "zh-CN"},
    ])
    hits = vector.hybrid_search(sqlite_db, "过期门票多少钱？", top_n=20, limit=5,
                                locale="zh-CN", valid_only=False)
    assert [h["id"] for h in hits] == [103]


# ------------------------------------------------------------------ 权限
def test_public_user_vip_member_chunks_not_rendered(sqlite_db, monkeypatch) -> None:
    from app.agent import rag_generation as rg
    from app.facts import vector

    monkeypatch.setattr(vector, "hybrid_search", lambda db, q, **kw: [
        {"id": 1, "score": 0.95}, {"id": 2, "score": 0.9}, {"id": 3, "score": 0.9},
    ])
    public_chunk = {
        "chunk_id": "fact_1_zh-CN", "doc_title": "公开来源", "updated_at": "2026-12-18",
        "source": "x", "access_level": "public", "category": "ticket", "lang": "zh-CN",
        "country": "CN", "content": "门票 60 元", "score": 0.95,
    }
    vip_chunk = {**public_chunk, "chunk_id": "fact_2_zh-CN", "doc_title": "VIP内部资料",
                 "access_level": "vip", "content": "VIP 内部价 5 折 30 元"}
    member_chunk = {**public_chunk, "chunk_id": "fact_3_zh-CN", "doc_title": "会员资料",
                    "access_level": "member", "content": "会员价 40 元"}
    monkeypatch.setattr(rg, "chunks_from_hits",
                        lambda db, hits, locale=None: [public_chunk, vip_chunk, member_chunk])
    captured = {"prompt": ""}

    async def fake_llm(messages, **kw):
        captured["prompt"] = messages[-1]["content"]
        return (
            '{"answer": "门票 60 元 [来源: 公开来源]", "intent_type": "可回答",'
            ' "confidence": 0.9, "citations": [{"chunk_id": "fact_1_zh-CN",'
            ' "doc_title": "公开来源", "used_fact": "门票 60 元"}],'
            ' "missing_info": [], "follow_up_suggestions": []}',
            None,
        )

    res = asyncio.run(rg.generate_rag_answer(
        sqlite_db, "门票多少钱", user_lang="zh-CN",
        access_level="public", complete_fn=fake_llm))
    assert res.fallback is False
    assert "VIP 内部价 5 折 30 元" not in captured["prompt"]
    assert "会员价 40 元" not in captured["prompt"]
    assert "VIP内部资料" not in captured["prompt"]
    assert "fact_2_zh-CN" not in captured["prompt"] and "fact_3_zh-CN" not in captured["prompt"]
    assert [c["chunk_id"] for c in res.citations] == ["fact_1_zh-CN"]


def test_validator_rejects_vip_words_for_public() -> None:
    from app.agent import rag_generation as rg

    chunk = {"chunk_id": "fact_1_zh-CN", "doc_title": "公开来源", "updated_at": "2026-12-18",
             "content": "门票 60 元", "access_level": "public", "conflict_group": None}
    obj = {"answer": "门票 60 元，VIP 会员有内部价折扣。[来源: 公开来源]",
           "intent_type": "可回答", "confidence": 0.9,
           "citations": [{"chunk_id": "fact_1_zh-CN", "doc_title": "公开来源", "used_fact": "门票"}],
           "missing_info": [], "follow_up_suggestions": []}
    issues = rg.validate_rag_output(obj, [chunk], access_level="public", user_lang="zh-CN")
    assert any("权限" in i or "permission" in i for i in issues), issues
