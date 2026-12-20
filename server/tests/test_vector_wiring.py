"""向量召回接入测试（2026-12-19 接入 + 收敛护栏）。

背景：`app/facts/vector.py` 已实现两段式（向量召回 → rank_facts 精排），
但 `qa_tools` 从未调用它——功能是孤岛。

接入原则（**不能破坏现有精确检索**）：
- POI 名能解析时，**永远走精确过滤**（比向量可靠）；
- 只有解析不到（典型：跨语言）时才用向量兜底；
- 向量结果必须**收敛到同一 POI** 才采纳——实测越南语问「西街门票」，
  Top5 全是南宁/北海景区（分数 0.82–0.84 且差距 <0.02），
  直接作答会让用户以为西街门票 65 元。
"""
from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")


from app.agent import qa_tools  # noqa: E402


def _fact(fid: int, poi_id: int | None, category: str = "ticket", text: str = "门票 60 元"):
    return SimpleNamespace(
        id=fid, poi_id=poi_id, category=category, answer_text=text,
        source_quote="原文出处", status="active", constraint_grade="reference",
        verified_level="A", conflict_group=None, fetched_at=None,
        valid_until=None,
        # `ledger.citation_payload` / `rank_facts` 会读到这些字段
        question="门票多少钱", fact_key=f"poi:{poi_id}:ticket",
        answer_value={}, source_id=1, locator="正文",
        search_tokens="", translations={},
    )


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *a, **k):
        return self

    def all(self):
        return self._rows


class _FakeDB:
    def __init__(self, rows):
        self.rows = rows

    def query(self, model):
        return _FakeQuery(self.rows)


# ---------------- 收敛护栏 ----------------

def test_converged_results_accepted(monkeypatch) -> None:
    """Top 结果集中在同一 POI → 采纳。

    2026-12-20：`_vector_fallback` 改为复用 `vector.hybrid_search`
    （它返回 `{id, score, …}`，不再是 `{fact_id}`），mock 同步更新。
    """
    rows = [_fact(1, 7), _fact(2, 7), _fact(3, 7)]
    monkeypatch.setattr(
        "app.facts.vector.hybrid_search",
        lambda db, q, **k: [{"id": i, "score": 0.9 - i * 0.01} for i in (1, 2, 3)])
    out = qa_tools._vector_fallback(_FakeDB(rows), "门票多少", "vi-VN", "ticket")
    assert len(out) >= 2
    assert {r.poi_id for r, _ in out} == {7}


def test_scattered_results_rejected(monkeypatch) -> None:
    """**核心断言**：结果分散在多个 POI 且未收敛 → 返回空（宁可查不到不答错）。"""
    rows = [_fact(1, 11), _fact(2, 22), _fact(3, 33)]
    monkeypatch.setattr(
        "app.facts.vector.hybrid_search",
        lambda db, q, **k: [{"id": i, "score": 0.84 - i * 0.001} for i in (1, 2, 3)])
    out = qa_tools._vector_fallback(_FakeDB(rows), "Vé vào Tây Ngang", "vi-VN", "ticket")
    assert out == []


def test_vector_unavailable_returns_empty(monkeypatch) -> None:
    monkeypatch.setattr("app.facts.vector.hybrid_search", lambda db, q, **k: [])
    assert qa_tools._vector_fallback(_FakeDB([]), "x", "vi-VN", "ticket") == []


def test_vector_exception_swallowed(monkeypatch) -> None:
    """向量层异常不能让问答轨崩。"""
    def _boom(db, q, **k):
        raise RuntimeError("model crashed")

    monkeypatch.setattr("app.facts.vector.hybrid_search", _boom)
    assert qa_tools._vector_fallback(_FakeDB([]), "x", "vi-VN", "ticket") == []


def test_category_filter_applied(monkeypatch) -> None:
    """只采纳该 category 的事实（问票价不该答出禁忌）。"""
    rows = [_fact(1, 7, category="ticket")]

    def _recall(db, q, **k):
        return [{"id": 1, "score": 0.9}]

    monkeypatch.setattr("app.facts.vector.hybrid_search", _recall)
    out = qa_tools._vector_fallback(_FakeDB(rows), "门票", "vi-VN", "ticket")
    assert all(r.category == "ticket" for r, _ in out)


# ---------------- 精确路径优先 ----------------

def test_exact_path_preferred_over_vector(monkeypatch) -> None:
    """POI 名能解析时**不走向量**——精确过滤永远比语义相似可靠。"""
    called = {"vector": False}

    def _recall(db, q, **k):
        called["vector"] = True
        return []

    monkeypatch.setattr("app.facts.vector.hybrid_search", _recall)
    monkeypatch.setattr(qa_tools, "_resolve_poi_id", lambda db, hint, kw: 1)
    monkeypatch.setattr(qa_tools.search_mod, "rank_facts",
                        lambda rows, kw, min_score=0.0: [(_fact(1, 1), 1.0)])
    # 绕过答案缓存与出处渲染（这两个不是本测试的关注点）
    monkeypatch.setattr(
        qa_tools.cached_facts, "cached_answer",
        lambda db, *, locale, question, producer: (producer(), False))
    monkeypatch.setattr(
        qa_tools.ledger, "citation_payload",
        lambda db, facts, locale: [{"source_title": "官网"}])
    db = _FakeDB([_fact(1, 1)])
    ans = qa_tools._answer_by_fact(db, "fact_ticket", {"poi": "西街"}, "zh-CN")
    assert called["vector"] is False, "解析到 POI 时不应调向量"
    assert ans is not None


def test_vector_used_when_poi_unresolved(monkeypatch) -> None:
    """解析不到 POI（跨语言）时才走向量。"""
    called = {"vector": False}

    def _recall(db, q, **k):
        called["vector"] = True
        return [{"id": 1, "score": 0.9}, {"id": 2, "score": 0.89}]

    monkeypatch.setattr("app.facts.vector.hybrid_search", _recall)
    monkeypatch.setattr(qa_tools, "_resolve_poi_id", lambda db, hint, kw: None)
    monkeypatch.setattr(
        qa_tools.cached_facts, "cached_answer",
        lambda db, *, locale, question, producer: (producer(), False))
    monkeypatch.setattr(
        qa_tools.ledger, "citation_payload",
        lambda db, facts, locale: [{"source_title": "官网"}])
    rows = [_fact(1, 7), _fact(2, 7)]
    db = _FakeDB(rows)
    qa_tools._answer_by_fact(db, "fact_ticket", {"poi": "Vé vào"}, "vi-VN")
    assert called["vector"] is True
