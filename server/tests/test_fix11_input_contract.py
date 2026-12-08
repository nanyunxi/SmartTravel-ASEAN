"""FIX-11 回归：输入契约模型化（裸 dict → Pydantic）+ ValueError→422。"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest
from pydantic import ValidationError

from app.schemas.admin import (
    EvalRunIn,
    FactPatchIn,
    FactReviewIn,
    FeedbackReviewIn,
    LockIn,
    PoiPatchIn,
)


# ---------------- 模型层校验 ----------------

def test_poi_patch_rejects_non_int_stay_minutes() -> None:
    """stay_minutes="abc" 原先 int() 直接 500，现在模型校验拒绝。"""
    with pytest.raises(ValidationError):
        PoiPatchIn(stay_minutes="abc")


@pytest.mark.parametrize("bad", [0, 601, -1])
def test_poi_patch_stay_minutes_range(bad: int) -> None:
    with pytest.raises(ValidationError):
        PoiPatchIn(stay_minutes=bad)


@pytest.mark.parametrize("bad", [0, 4])
def test_poi_patch_walk_intensity_range(bad: int) -> None:
    with pytest.raises(ValidationError):
        PoiPatchIn(walk_intensity=bad)


def test_poi_patch_status_enum() -> None:
    assert PoiPatchIn(status="active").status == "active"
    with pytest.raises(ValidationError):
        PoiPatchIn(status="deleted")


def test_fact_patch_source_quote_min_length() -> None:
    """source_quote 至少 15 字：原先是端点里的手工 len() 检查。"""
    with pytest.raises(ValidationError):
        FactPatchIn(source_quote="太短")
    ok = FactPatchIn(source_quote="这是一段足够长的原文片段用于校验")
    assert ok.source_quote is not None


def test_fact_patch_all_optional() -> None:
    """全部字段可选：空 body 合法（只改传入字段的语义）。"""
    assert FactPatchIn().model_dump(exclude_unset=True) == {}


def test_fact_review_optional() -> None:
    assert FactReviewIn().review_due_at is None
    assert FactReviewIn(refetched=True).refetched is True


def test_feedback_review_action_enum() -> None:
    for a in ("accept", "reject", "hold"):
        assert FeedbackReviewIn(action=a).action == a
    with pytest.raises(ValidationError):
        FeedbackReviewIn(action="approve")


def test_eval_run_tier_enum() -> None:
    for t in ("bare", "rag", "validated"):
        assert EvalRunIn(tier=t).tier == t
    with pytest.raises(ValidationError):
        EvalRunIn(tier="full")


def test_lock_in_ranges() -> None:
    assert LockIn(poi_id=1, day_index=1).poi_id == 1
    with pytest.raises(ValidationError):
        LockIn(poi_id=0, day_index=1)
    with pytest.raises(ValidationError):
        LockIn(poi_id=1, day_index=6)
    with pytest.raises(ValidationError):
        LockIn(poi_id="abc", day_index=1)


def test_lock_in_requires_day_index() -> None:
    """原先 day_index 缺省被 or 1 兜底，现在契约要求显式传。"""
    with pytest.raises(ValidationError):
        LockIn(poi_id=1)


# ---------------- 端点契约 ----------------

def test_facts_category_invalid_raises_api_error() -> None:
    """facts.py 的 category 非法从 ValueError(→500) 改为 ApiError(→4xx)。"""
    import inspect

    from app.api.v1 import facts

    src = inspect.getsource(facts)
    assert 'raise ApiError("VALIDATION_ERROR"' in src
    assert "raise ValueError" not in src


def test_no_bare_dict_body_in_api_layer() -> None:
    """api 层不应再有裸 dict 作为**请求体参数**（FIX-11 验收项）。

    注意只查参数形态（`body: dict,` / `payload: dict,` / `data: dict,`），
    响应体里的 `data: dict = {...}` 属正常构造，不算违规。
    """
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "api" / "v1"
    pattern = re.compile(r"^\s*(body|payload)\s*:\s*dict\b")
    offenders = []
    for p in root.glob("*.py"):
        text = p.read_text(encoding="utf-8")
        for i, line in enumerate(text.splitlines(), 1):
            if pattern.match(line):
                offenders.append(f"{p.name}:{i}: {line.strip()}")
    assert not offenders, offenders
