"""反馈 → 记忆 → 建议闭环测试（产品化改造 任务5）。

三条硬要求：
1. `calibrate` 按反馈关联对象调权，一条 reject 不误伤无关记忆；
2. 累计证据才建议（单次不建议）；
3. 建议必须**用户采纳**才写记忆，系统不自动写。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import (
    memory_suggest as ms,  # noqa: E402
    memory_tools as mt,  # noqa: E402
)
from app.models import User, UserMemory  # noqa: E402


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def limit(self, n):
        self._rows = self._rows[:n]
        return self

    def all(self):
        return self._rows


class _FakeDB:
    def __init__(self, user=None, memories=None, feedbacks=None):
        self.user = user
        self.memories = list(memories or [])
        self.feedbacks = list(feedbacks or [])
        self._next = 500

    def get(self, model, pk):
        from app.models import FactFeedback

        if model is User and self.user is not None and pk == self.user.id:
            return self.user
        if model is UserMemory:
            return next((m for m in self.memories if m.id == pk), None)
        if model is FactFeedback:
            return next((f for f in self.feedbacks if f.id == pk), None)
        return None

    def add(self, obj):
        if isinstance(obj, UserMemory):
            self._next += 1
            obj.id = self._next
            self.memories.append(obj)

    def flush(self):
        pass

    def query(self, model):
        from app.models import FactFeedback

        if model is FactFeedback:
            return _FakeQuery(list(self.feedbacks))
        if model is UserMemory:
            return _FakeQuery(list(self.memories))
        return _FakeQuery([])


def _user(uid=1) -> User:
    return User(id=uid, email="a@b.c", password_hash="x", role="user",
                locale="zh-CN", memory_enabled=True)


def _fb(kind: str, uid=1, fid=1, fact_id=None, itinerary_id=None):
    return SimpleNamespace(id=fid, user_id=uid, kind=kind, fact_id=fact_id,
                           itinerary_id=itinerary_id, user_value=None,
                           created_at=datetime.now(timezone.utc))


def _mem(kind="explicit_pref", value="不吃辣", scope="diet", conf=1.0, mid=1):
    return UserMemory(
        id=mid, user_id=1, kind=kind,
        content_md=json.dumps({"scope": scope, "value": value,
                               "stated_or_inferred": "stated"}, ensure_ascii=False),
        tags=[scope], evidence_message_ids=[1], confidence=conf,
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )


# ---------------- 建议生成 ----------------

def test_no_suggestion_without_evidence() -> None:
    db = _FakeDB(user=_user(), feedbacks=[])
    assert ms.suggest_preference(db, 1) is None


def test_single_feedback_not_enough() -> None:
    """单次反馈不建议（累计才算）。"""
    db = _FakeDB(user=_user(), feedbacks=[_fb("too_packed")])
    assert ms.suggest_preference(db, 1) is None


def test_two_rejects_trigger_relaxed_suggestion() -> None:
    db = _FakeDB(user=_user(), feedbacks=[_fb("too_packed", fid=1), _fb("too_packed", fid=2)])
    s = ms.suggest_preference(db, 1)
    assert s is not None
    assert s.value == "偏好慢节奏"
    assert s.scope == "rhythm"
    assert s.evidence_count == 2


def test_two_budget_rejects_trigger_budget_suggestion() -> None:
    db = _FakeDB(user=_user(), feedbacks=[_fb("too_expensive", fid=1),
                                          _fb("too_expensive", fid=2)])
    s = ms.suggest_preference(db, 1)
    assert s is not None and s.scope == "budget"


def test_suggestion_skipped_when_already_in_memory() -> None:
    """记忆里已有该偏好 → 不重复建议。"""
    db = _FakeDB(user=_user(),
                 memories=[_mem(kind="explicit_pref", value="偏好慢节奏", scope="rhythm")],
                 feedbacks=[_fb("too_packed", fid=1), _fb("too_packed", fid=2)])
    assert ms.suggest_preference(db, 1) is None


def test_suggestion_picks_most_evidence() -> None:
    db = _FakeDB(user=_user(), feedbacks=[
        _fb("too_packed", fid=1), _fb("too_packed", fid=2), _fb("too_packed", fid=3),
        _fb("too_expensive", fid=4), _fb("too_expensive", fid=5),
    ])
    s = ms.suggest_preference(db, 1)
    assert s is not None and s.scope == "rhythm"


def test_suggest_returns_none_for_anonymous() -> None:
    db = _FakeDB(user=_user(), feedbacks=[_fb("too_packed", fid=1), _fb("too_packed", fid=2)])
    assert ms.suggest_preference(db, None) is None


def test_unknown_feedback_kind_ignored() -> None:
    db = _FakeDB(user=_user(), feedbacks=[_fb("something_else", fid=1),
                                          _fb("something_else", fid=2)])
    assert ms.suggest_preference(db, 1) is None


# ---------------- 采纳 ----------------

def test_adopt_writes_memory() -> None:
    """采纳 → 写一条记忆（这是唯一写记忆的路径）。"""
    db = _FakeDB(user=_user())
    s = ms.Suggestion(kind=mt.KIND_EXPLICIT_PREF, scope="rhythm",
                      value="偏好慢节奏", reason_key="suggest.prefer_relaxed",
                      evidence_count=2)
    mid = ms.adopt_suggestion(db, 1, s)
    assert mid is not None
    assert db.memories[-1].content_md
    data = json.loads(db.memories[-1].content_md)
    assert data["value"] == "偏好慢节奏"


def test_adopt_anonymous_returns_none() -> None:
    db = _FakeDB(user=_user())
    s = ms.Suggestion(kind=mt.KIND_EXPLICIT_PREF, scope="rhythm",
                      value="偏好慢节奏", reason_key="x", evidence_count=2)
    assert ms.adopt_suggestion(db, None, s) is None


# ---------------- 选择解析 ----------------

def test_parse_adopt_choice() -> None:
    action, value = ms.parse_suggestion_from_choice(
        {"value": {"__adopt_memory__": "偏好慢节奏"}})
    assert action == "adopt" and value == "偏好慢节奏"


def test_parse_ignore_choice() -> None:
    action, value = ms.parse_suggestion_from_choice(
        {"value": {"__ignore_memory__": "偏好慢节奏"}})
    assert action == "ignore"


def test_parse_non_suggestion_choice() -> None:
    action, _ = ms.parse_suggestion_from_choice({"slot": "days", "value": 2})
    assert action == "none"


def test_suggestion_by_value_rejects_forged() -> None:
    """按 value 反查定义：伪造的 kind/scope 不会被采信。"""
    assert ms.suggestion_by_value("偏好慢节奏") is not None
    assert ms.suggestion_by_value("我随便编的偏好") is None


# ---------------- ask payload ----------------

def test_ask_payload_shape() -> None:
    """复用 `ask` 事件：不新增 SSE 事件名。"""
    s = ms.Suggestion(kind=mt.KIND_EXPLICIT_PREF, scope="rhythm",
                      value="偏好慢节奏", reason_key="suggest.prefer_relaxed",
                      evidence_count=2)
    payload = s.as_ask_payload()
    assert payload["slot"] == "confirm_memory"
    assert payload["question_key"] == "suggest.prefer_relaxed"
    flags = [list(o["value"].keys())[0] for o in payload["options"]]
    assert "__adopt_memory__" in flags and "__ignore_memory__" in flags


def test_suggestion_roundtrip() -> None:
    s = ms.Suggestion(kind=mt.KIND_CONSTRAINT, scope="budget",
                      value="预算敏感，需要设上限", reason_key="suggest.budget_sensitive",
                      evidence_count=3)
    back = ms.load_suggestion(ms.dump_suggestion(s))
    assert back is not None
    assert back.value == s.value and back.scope == s.scope


def test_load_suggestion_bad_input() -> None:
    assert ms.load_suggestion("not json") is None
    assert ms.load_suggestion({"no_kind": 1}) is None


# ---------------- calibrate 精准化（任务5 第 1 条） ----------------

def test_calibrate_reject_does_not_touch_unrelated_memory() -> None:
    """**核心断言**：行程反馈的 reject 不误伤饮食类记忆。"""
    from app.agent.memory import MemoryService

    db = _FakeDB(user=_user(), memories=[
        _mem(mid=1, kind=mt.KIND_EXPLICIT_PREF, value="不吃辣", scope="diet", conf=1.0),
        _mem(mid=2, kind=mt.KIND_EXPLICIT_PREF, value="偏好慢节奏", scope="rhythm", conf=0.8),
    ])
    fb = _fb("too_packed", itinerary_id=9)
    db.feedbacks = [fb]
    out = MemoryService().calibrate(db, fb.id, "reject")
    # 饮食偏好（diet）不在行程反馈的调整范围 → 不动
    diet = next(m for m in db.memories if m.id == 1)
    rhythm = next(m for m in db.memories if m.id == 2)
    assert float(diet.confidence) == pytest.approx(1.0), "diet 不应被行程反馈误伤"
    assert float(rhythm.confidence) < 0.8, "rhythm 应被下调"
    assert out["memories_adjusted"] == 1
