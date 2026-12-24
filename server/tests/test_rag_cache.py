"""Task 2：embedding 缓存 + 高频检索结果缓存 测试。

覆盖：命中不重复调用 embedder；locale/过滤参数/as_of/top_n 不串；
开关关闭行为不变；缓存开关结果一致；结果缓存 TTL 不超过当天结束。
"""
from __future__ import annotations

import os
from datetime import date
from types import SimpleNamespace

os.environ.setdefault("APP_SECRET", "test-secret")

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_kv():
    from app.core import kv

    kv.reset_local()
    client = kv._client()
    if client is not None:
        for pattern in ("rag:emb:v1:*", "rag:hits:v1:*"):
            try:
                keys = client.keys(pattern)
                if keys:
                    client.delete(*keys)
            except Exception:
                pass
    yield
    kv.reset_local()


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _FakeDBExecute:
    def execute(self, *a, **k):
        return _Rows([(1, "zh-CN", "ticket", "text", 0.9)])


def _fact(**kw):
    base = dict(
        id=1, fact_key="poi:1:ticket", category="ticket", poi_id=1,
        question="测试门票多少钱", answer_text="门票 60 元", source_quote="门票 60 元",
        fetched_at=None, valid_until=None, status="active", verified_level="A",
        constraint_grade="reference", conflict_group=None, locale="zh-CN",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _fake_hybrid_db(rows):
    class Q:
        def filter(self, *a, **k):
            return self

        def all(self):
            return rows
    return SimpleNamespace(query=lambda *a, **k: Q())


def test_embed_cache_hit_avoids_embedder_call(monkeypatch) -> None:
    from app.core.config import get_settings
    from app.facts import vector

    monkeypatch.setattr(get_settings(), "rag_embed_cache_enabled", True)
    calls = {"n": 0}

    class FakeEmb:
        def embed(self, texts):
            calls["n"] += 1
            return [[0.1, 0.2, 0.3]]

    monkeypatch.setattr(vector, "_get_embedder", lambda *a, **k: FakeEmb())
    db = _FakeDBExecute()
    vector.vector_recall(db, "测试门票多少钱", top_n=20, locale="zh-CN")
    vector.vector_recall(db, "测试门票多少钱", top_n=20, locale="zh-CN")
    assert calls["n"] == 1, "同 query+locale+模型 命中缓存，不再调用 embedder"

    # 不同 locale → 不串缓存
    vector.vector_recall(db, "测试门票多少钱", top_n=20, locale="en")
    assert calls["n"] == 2

    # 关闭开关 → 不走缓存，重新调用
    monkeypatch.setattr(get_settings(), "rag_embed_cache_enabled", False)
    vector.vector_recall(db, "测试门票多少钱", top_n=20, locale="zh-CN")
    assert calls["n"] == 3


def test_embed_cache_normalizes_whitespace(monkeypatch) -> None:
    from app.core.config import get_settings
    from app.facts import vector

    monkeypatch.setattr(get_settings(), "rag_embed_cache_enabled", True)
    calls = {"n": 0}

    class FakeEmb:
        def embed(self, texts):
            calls["n"] += 1
            return [[0.1, 0.2]]

    monkeypatch.setattr(vector, "_get_embedder", lambda *a, **k: FakeEmb())
    db = _FakeDBExecute()
    vector.vector_recall(db, "测试 门票", top_n=20, locale="zh-CN")
    vector.vector_recall(db, "测试   门票", top_n=20, locale="zh-CN")
    assert calls["n"] == 1


def _setup_hybrid(monkeypatch, rows):
    from app.facts import vector

    calls = {"n": 0}

    def fake_recall(db, query, **kw):
        calls["n"] += 1
        return [{"fact_id": 1, "score": 0.9, "locale": kw.get("locale") or "zh-CN"}]

    monkeypatch.setattr(vector, "vector_recall", fake_recall)
    monkeypatch.setattr(vector, "_extract_poi_ids", lambda db, q: [])
    monkeypatch.setattr(vector, "_extract_category", lambda q: None)
    return calls


def test_result_cache_key_isolates_params_and_switch(monkeypatch) -> None:
    from app.core.config import get_settings
    from app.facts import vector

    monkeypatch.setattr(get_settings(), "rag_result_cache_enabled", True)
    monkeypatch.setattr(get_settings(), "rag_embed_cache_enabled", False)
    rows = [_fact()]
    calls = _setup_hybrid(monkeypatch, rows)
    db = _fake_hybrid_db(rows)

    vector.hybrid_search(db, "测试门票多少钱", top_n=20, limit=5, locale="zh-CN",
                         valid_only=True, max_age_months=24)
    vector.hybrid_search(db, "测试门票多少钱", top_n=20, limit=5, locale="zh-CN",
                         valid_only=True, max_age_months=24)
    assert calls["n"] == 1, "同参数命中结果缓存"

    # 各维度不串
    vector.hybrid_search(db, "测试门票多少钱", top_n=20, limit=5, locale="zh-CN",
                         valid_only=False, max_age_months=24)
    vector.hybrid_search(db, "测试门票多少钱", top_n=20, limit=5, locale="zh-CN",
                         valid_only=True, max_age_months=12)
    vector.hybrid_search(db, "测试门票多少钱", top_n=20, limit=5, locale="en",
                         valid_only=True, max_age_months=24)
    vector.hybrid_search(db, "测试门票多少钱", top_n=30, limit=5, locale="zh-CN",
                         valid_only=True, max_age_months=24)
    vector.hybrid_search(db, "测试门票多少钱", top_n=20, limit=5, locale="zh-CN",
                         valid_only=True, max_age_months=24, as_of=date(2020, 1, 1))
    assert calls["n"] == 6

    # 关闭开关 → 重新调用
    monkeypatch.setattr(get_settings(), "rag_result_cache_enabled", False)
    vector.hybrid_search(db, "测试门票多少钱", top_n=20, limit=5, locale="zh-CN",
                         valid_only=True, max_age_months=24)
    assert calls["n"] == 7


def test_result_cache_results_identical_to_uncached(monkeypatch) -> None:
    from app.core.config import get_settings
    from app.facts import vector

    monkeypatch.setattr(get_settings(), "rag_embed_cache_enabled", False)
    rows = [_fact()]
    _setup_hybrid(monkeypatch, rows)
    db = _fake_hybrid_db(rows)

    monkeypatch.setattr(get_settings(), "rag_result_cache_enabled", False)
    off = vector.hybrid_search(db, "测试门票多少钱", top_n=20, limit=5, locale="zh-CN",
                               valid_only=True, max_age_months=24)
    monkeypatch.setattr(get_settings(), "rag_result_cache_enabled", True)
    on1 = vector.hybrid_search(db, "测试门票多少钱", top_n=20, limit=5, locale="zh-CN",
                               valid_only=True, max_age_months=24)
    on2 = vector.hybrid_search(db, "测试门票多少钱", top_n=20, limit=5, locale="zh-CN",
                               valid_only=True, max_age_months=24)
    assert off == on1 == on2


def test_result_cache_ttl_not_past_today(monkeypatch) -> None:
    from app.core import kv
    from app.core.config import get_settings
    from app.facts import vector

    monkeypatch.setattr(get_settings(), "rag_result_cache_enabled", True)
    monkeypatch.setattr(get_settings(), "rag_embed_cache_enabled", False)
    rows = [_fact()]
    _setup_hybrid(monkeypatch, rows)
    db = _fake_hybrid_db(rows)

    captured = {}
    real_set = kv.set_ex

    def spy_set(key, value, ttl_s, *a, **k):
        captured["ttl"] = ttl_s
        return real_set(key, value, ttl_s, *a, **k)

    monkeypatch.setattr(kv, "set_ex", spy_set)
    vector.hybrid_search(db, "测试门票多少钱", top_n=20, limit=5, locale="zh-CN",
                         valid_only=True, max_age_months=24)
    assert 1 <= captured.get("ttl", 0) <= 86400, "结果缓存 TTL 不得超过一天"
