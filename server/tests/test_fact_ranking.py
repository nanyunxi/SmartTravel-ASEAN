"""问答轨任务 3：台账打分 / 阈值 / 去重 / 缓存单测。"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from app.core import kv  # noqa: E402
from app.facts import cached, search  # noqa: E402
from app.facts.search import rank_facts  # noqa: E402


def _rec(**kw):
    from types import SimpleNamespace

    v = dict(
        id=1, fact_key="poi:xishihours", category="hours", poi_id=None,
        question="西街开放时间", answer_text="全天开放", answer_value={},
        source_id=1, source_quote="西街全天开放。", fetched_at=datetime.now(timezone.utc),
        valid_until=None, status="active", conflict_group=None,
        verified_level="A", constraint_grade="reference", search_tokens="西街 开放",
        translations={},
    )
    v.update(kw)
    return SimpleNamespace(**v)


def test_hard_filter_status_expired_blocked() -> None:
    rows = [
        _rec(id=1, status="review"),
        _rec(id=2, valid_until=date(2000, 1, 1)),
        _rec(id=3, constraint_grade="blocked"),
        _rec(id=4, verified_level="A"),
    ]
    result = rank_facts(rows, "西街")
    assert [r[0].id for r in result] == [4]


def test_score_threshold_no_fuzzy_only() -> None:
    # 只在 answer_text 里模糊出现、fact_key/question/search_tokens 全不匹配 → 0.2 < 0.4，剔除。
    rec = _rec(fact_key="poi:other", question="其他景点", search_tokens="其他",
               answer_text="西街附近", source_quote="西街附近")
    assert rank_facts([rec], "西街") == []


def test_exact_match_scores_1() -> None:
    rows = [_rec()]
    result = rank_facts(rows, "西街")
    assert len(result) == 1
    assert result[0][1] == 1.0


def test_conflict_group_keeps_highest_verified_level() -> None:
    old = datetime.now(timezone.utc) - timedelta(days=10)
    rows = [
        _rec(id=1, conflict_group="g1", verified_level="B", fetched_at=old),
        _rec(id=2, conflict_group="g1", verified_level="A", fetched_at=old),
        _rec(id=3, conflict_group="g1", verified_level="C", fetched_at=datetime.now(timezone.utc)),
    ]
    result = rank_facts(rows, "西街")
    assert len(result) == 1
    assert result[0][0].id == 2, "冲突组只留最高等级 A，即使 C 更新"


def test_same_level_keeps_freshest() -> None:
    old = datetime.now(timezone.utc) - timedelta(days=10)
    rows = [
        _rec(id=1, conflict_group="g1", verified_level="A", fetched_at=old),
        _rec(id=2, conflict_group="g1", verified_level="A", fetched_at=datetime.now(timezone.utc)),
    ]
    result = rank_facts(rows, "西街")
    assert result[0][0].id == 2


def test_tokenize_without_jieba() -> None:
    # 项目有 jieba 时返回多个 token；无 jieba 时退化为整串。两者都非空即可。
    assert search.tokenize("西街开放时间")


def test_answer_cache_key_has_no_conversation() -> None:
    key = cached.answer_key("zh-CN", "西街几点开门", "3:2026-01-01")
    assert key.startswith("qa:v1:zh-CN:")
    assert "conversation" not in key
    assert "slots" not in key


def test_answer_cache_hit() -> None:
    kv.reset_local()
    client = kv._client()
    if client is not None:
        keys = client.keys("qa:v1:*")
        if keys:
            client.delete(*keys)
    payload = {"text": "x", "citations": ["q"], "answer_source": "fact_records"}
    result, hit = cached.cached_answer(
        None, locale="zh-CN", question="测试缓存", producer=lambda: payload  # type: ignore[arg-type]
    )
    assert hit is False
    result2, hit2 = cached.cached_answer(
        None, locale="zh-CN", question="测试缓存", producer=lambda: None  # type: ignore[arg-type]
    )
    assert hit2 is True
    assert result2["cache_hit"] is True
    if client is not None:
        keys = client.keys("qa:v1:*")
        if keys:
            client.delete(*keys)
    kv.reset_local()
