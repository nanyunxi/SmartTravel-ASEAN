"""Task 1：`hybrid_search` 时效/国别过滤测试。

覆盖：
- `valid_only`：`valid_until` 过期剔除；**valid_until 优先于 fetched_at**；
- `max_age_months`：24 月边界（等于保留、早一天剔除）、只作用于时效敏感类别；
- 无向量时的 `search_facts` 词法回退路径同样被过滤；
- 默认参数零回归；`country` 占位行为（非 CN 只告警、不过滤）。
"""
from __future__ import annotations

import os
from datetime import date, datetime, timezone
from types import SimpleNamespace

os.environ.setdefault("APP_SECRET", "test-secret")



def _fact(**kw):
    base = dict(
        id=1, fact_key="poi:1:hours", category="hours", poi_id=1,
        question="西街开放时间", answer_text="全天开放", answer_value={},
        source_id=1, source_quote="西街全天可自由出入。", locator="正文",
        fetched_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        valid_until=None, status="active", conflict_group=None,
        verified_level="A", constraint_grade="reference",
        search_tokens="西街 开放", translations={}, locale="zh-CN",
    )
    base.update(kw)
    return SimpleNamespace(**base)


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
    def __init__(self, rows):
        self._rows = rows

    def query(self, model):
        return _FakeQuery(self._rows)


def _run(monkeypatch, rows, *, vector_rows="__auto__", **kw):
    """跑一次 `hybrid_search`。

    vector_rows="__auto__"：为每条 row 造一条对应向量召回，走**向量取数路径**；
    vector_rows=[]：走向量召回为空的 **search_facts 词法回退路径**。
    """
    from app.facts import vector

    if vector_rows == "__auto__":
        vector_rows = [{"fact_id": r.id, "score": 0.9, "locale": r.locale or "zh-CN"}
                       for r in rows]
    monkeypatch.setattr(vector, "vector_recall",
                        lambda db, q, **k: vector_rows)
    monkeypatch.setattr(vector, "_extract_poi_ids", lambda db, q: [])
    monkeypatch.setattr(vector, "_extract_category", lambda q: None)

    from app.facts import search as search_mod
    monkeypatch.setattr(search_mod, "search_facts", lambda db, **k: rows)

    return vector.hybrid_search(_FakeDB(rows), "西街几点开门", **kw)


def test_default_params_do_not_filter(monkeypatch) -> None:
    """默认参数零回归：过期/超龄记录仍然返回。"""
    rows = [
        _fact(id=1, category="hours",
              fetched_at=datetime(2020, 1, 1, tzinfo=timezone.utc)),
        _fact(id=2, category="hours", valid_until=date(2020, 1, 1)),
    ]
    out = _run(monkeypatch, rows)
    assert {h["id"] for h in out} == {1, 2}


def test_valid_only_drops_expired_valid_until(monkeypatch) -> None:
    """valid_only=True：valid_until < as_of 被剔除，未过期的保留。"""
    rows = [
        _fact(id=1, valid_until=date(2026, 1, 1)),   # 过期
        _fact(id=2, valid_until=date(2030, 1, 1)),   # 有效
        _fact(id=3, valid_until=None),               # 无有效期，保留
    ]
    out = _run(monkeypatch, rows, valid_only=True, as_of=date(2026, 6, 1))
    assert {h["id"] for h in out} == {2, 3}


def test_valid_until_takes_priority_over_fetched_at(monkeypatch) -> None:
    """valid_until 非空时优先用它判效：不因 fetched_at 很早而被额外剔除。

    记录 valid_until 是未来的、但 fetched_at 是 3 年前的，valid_only 时应当保留。
    """
    rows = [_fact(id=1, fetched_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
                  valid_until=date(2030, 1, 1))]
    out = _run(monkeypatch, rows, valid_only=True, as_of=date(2026, 6, 1))
    assert [h["id"] for h in out] == [1]


def test_max_age_months_boundary(monkeypatch) -> None:
    """24 月边界：恰好 24 个月前保留，早一天剔除。"""
    as_of = date(2026, 12, 22)
    exact = datetime(2024, 12, 22, tzinfo=timezone.utc)
    older = datetime(2024, 12, 21, tzinfo=timezone.utc)
    rows = [
        _fact(id=1, category="ticket", fetched_at=exact),
        _fact(id=2, category="ticket", fetched_at=older),
        _fact(id=3, category="hours", fetched_at=exact),
    ]
    out = _run(monkeypatch, rows, max_age_months=24, as_of=as_of)
    assert {h["id"] for h in out} == {1, 3}


def test_max_age_months_only_time_sensitive_categories(monkeypatch) -> None:
    """taboo（非时效敏感类别）不因 24 月窗口被剔除。"""
    rows = [_fact(id=1, category="taboo",
                  fetched_at=datetime(2020, 1, 1, tzinfo=timezone.utc))]
    out = _run(monkeypatch, rows, max_age_months=24, as_of=date(2026, 12, 22))
    assert [h["id"] for h in out] == [1]


def test_filter_covers_vector_path(monkeypatch) -> None:
    """向量命中路径同样被过滤（不是只过滤词法回退）。"""
    rows = [_fact(id=1, valid_until=date(2020, 1, 1)), _fact(id=2, valid_until=None)]
    recalled = [{"fact_id": 1, "score": 0.9, "locale": "zh-CN"},
                {"fact_id": 2, "score": 0.85, "locale": "zh-CN"}]
    out = _run(monkeypatch, rows, vector_rows=recalled, valid_only=True,
               as_of=date(2026, 6, 1))
    assert {h["id"] for h in out} == {2}


def test_filter_covers_lex_fallback_path() -> None:
    """无向量时的 `search_facts` 词法回退路径同样被过滤。

    `hybrid_search` 在向量路径和词法回退路径之后**统一调用 `_apply_time_filters`**，
    两条取数路径共用同一个收口。这里直接对过滤收口做行为断言（词法行 = search_facts 产物）。
    """
    from app.facts.vector import _apply_time_filters

    rows = [_fact(id=1, valid_until=date(2020, 1, 1)), _fact(id=2, valid_until=None)]
    out = _apply_time_filters(rows, valid_only=True, as_of=date(2026, 6, 1))
    assert [r.id for r in out] == [2]


def test_hybrid_search_applies_filter_to_both_paths_source() -> None:
    """接线守卫：`hybrid_search` 必须对两条取数路径统一调用 `_apply_time_filters`。"""
    import inspect

    from app.facts.vector import hybrid_search

    src = inspect.getsource(hybrid_search)
    assert "_apply_time_filters" in src, "hybrid_search 必须统一走时效过滤收口"
    # 过滤调用必须落在取数（向量 + 词法回退）之后、返回之前
    assert src.index("_apply_time_filters") > src.index("search_facts"), (
        "时效过滤必须在 search_facts 取数之后执行")


def test_country_placeholder_cn_and_none_pass_through(monkeypatch) -> None:
    """country=None / "CN" 不过滤；CN 是本库唯一国别。"""
    rows = [_fact(id=1, valid_until=None)]
    out = _run(monkeypatch, rows, country="CN")
    assert [h["id"] for h in out] == [1]
    out2 = _run(monkeypatch, rows, country=None)
    assert [h["id"] for h in out2] == [1]


def test_country_non_cn_warns_but_does_not_filter(monkeypatch, caplog) -> None:
    """country 为非 CN 时：**不假装过滤**——记 warning，数据仍返回（占位语义）。"""
    rows = [_fact(id=1, valid_until=None)]
    with caplog.at_level("WARNING"):
        out = _run(monkeypatch, rows, country="VN")
    assert [h["id"] for h in out] == [1], "占位参数不得实际过滤数据"
    assert any("country_not_implemented" in rec.message for rec in caplog.records)


def test_default_args_match_before_behavior_source() -> None:
    """接线守卫：hybrid_search 必须接受四个新参数，且默认值就是关闭态。"""
    import inspect

    from app.facts.vector import hybrid_search

    sig = inspect.signature(hybrid_search)
    assert sig.parameters["country"].default is None
    assert sig.parameters["max_age_months"].default is None
    assert sig.parameters["as_of"].default is None
    assert sig.parameters["valid_only"].default is False


def test_months_before_helper() -> None:
    """月份减法工具：跨年、月末越界均正确。"""
    from app.facts.vector import _months_before

    assert _months_before(date(2026, 12, 22), 24) == date(2024, 12, 22)
    # 3/31 往前 1 个月 → 2/28（2026 非闰年）
    assert _months_before(date(2026, 3, 31), 1) == date(2026, 2, 28)
    assert _months_before(date(2026, 1, 15), 1) == date(2025, 12, 15)
