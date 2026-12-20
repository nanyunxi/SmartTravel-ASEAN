"""结构化记忆测试（产品化改造 任务1）。

覆盖：
- 四类记忆（explicit_pref / constraint / rejected / goal）落库与召回；
- 证据链（source_message_id / stated_or_inferred）；
- 明说 vs 推断的可信度差异（推断 ≤0.7，不得与用户表态等价）；
- 老数据兼容（kind='preference' → explicit_pref）；
- supersede 取代链；
- 从原话确定性抽取（不调 LLM）；
- 召回最多 2 条、每条 ≤120 字。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import memory_tools as mt  # noqa: E402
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
    """最小 Session 桩：支持 add/flush/get/query。"""

    def __init__(self, user=None, memories=None):
        self.user = user
        self.memories = list(memories or [])
        self.added: list = []
        self._next = 100

    def get(self, model, pk):
        if model is User and self.user is not None and pk == self.user.id:
            return self.user
        if model is UserMemory:
            return next((m for m in self.memories if m.id == pk), None)
        return None

    def add(self, obj):
        self.added.append(obj)
        if isinstance(obj, UserMemory):
            self._next += 1
            obj.id = self._next
            self.memories.append(obj)

    def flush(self):
        pass

    def query(self, model):
        if model is UserMemory:
            return _FakeQuery(list(self.memories))
        return _FakeQuery([])


def _user(memory_enabled=True, uid=1) -> User:
    return User(id=uid, email="a@b.c", password_hash="x", role="user", locale="zh-CN",
                memory_enabled=memory_enabled)


def _mem(uid=1, kind="explicit_pref", value="不吃辣", scope="diet",
         conf=1.0, stated="stated", days=7, superseded=None, mid=1) -> UserMemory:
    payload = {"scope": scope, "value": value, "stated_or_inferred": stated}
    if superseded is not None:
        payload["superseded_by"] = superseded
    return UserMemory(
        id=mid, user_id=uid, kind=kind,
        content_md=json.dumps(payload, ensure_ascii=False),
        tags=[scope] if scope else [],
        evidence_message_ids=[42],
        confidence=conf,
        expires_at=datetime.now(timezone.utc) + timedelta(days=days),
    )


# ---------------- 写入 ----------------

def test_save_memory_writes_structured_payload() -> None:
    db = _FakeDB(user=_user())
    mid = mt.save_memory(db, 1, kind=mt.KIND_CONSTRAINT, value="同行有老人",
                         scope="party", source_message_id=42)
    assert mid is not None
    row = db.memories[-1]
    data = json.loads(row.content_md)
    assert data["value"] == "同行有老人"
    assert data["scope"] == "party"
    assert data["stated_or_inferred"] == "stated"
    assert row.evidence_message_ids == [42]
    assert float(row.confidence) == 1.0


def test_save_memory_inferred_capped_at_07() -> None:
    """推断项可信度封顶 0.7——不得与用户明说等价。"""
    db = _FakeDB(user=_user())
    mt.save_memory(db, 1, kind=mt.KIND_EXPLICIT_PREF, value="可能喜欢安静",
                   stated_or_inferred="inferred", confidence=0.99)
    assert float(db.memories[-1].confidence) == pytest.approx(0.7)


def test_save_memory_rejects_unknown_kind() -> None:
    db = _FakeDB(user=_user())
    assert mt.save_memory(db, 1, kind="not_a_kind", value="x") is None


def test_save_memory_skips_when_memory_disabled() -> None:
    db = _FakeDB(user=_user(memory_enabled=False))
    assert mt.save_memory(db, 1, kind=mt.KIND_GOAL, value="轻松看山水") is None


def test_save_memory_skips_anonymous() -> None:
    db = _FakeDB(user=_user())
    assert mt.save_memory(db, None, kind=mt.KIND_GOAL, value="x") is None


def test_save_memory_skips_empty_value() -> None:
    db = _FakeDB(user=_user())
    assert mt.save_memory(db, 1, kind=mt.KIND_GOAL, value="   ") is None


# ---------------- 召回 ----------------

def test_recall_returns_structured_items() -> None:
    db = _FakeDB(user=_user(), memories=[_mem(value="不吃辣", scope="diet")])
    items = mt.recall_memories(db, 1)
    assert len(items) == 1
    assert items[0].kind == mt.KIND_EXPLICIT_PREF
    assert items[0].value == "不吃辣"
    assert items[0].source_message_id == 42
    assert "仅作参考" in items[0].as_dict()["note"]


def test_recall_stated_before_inferred() -> None:
    """明说优先于推断（同置信度时）。"""
    db = _FakeDB(user=_user(), memories=[
        _mem(mid=1, value="推断的", stated="inferred", conf=0.7),
        _mem(mid=2, value="明说的", stated="stated", conf=0.7),
    ])
    items = mt.recall_memories(db, 1)
    assert items[0].value == "明说的"


def test_recall_excludes_superseded() -> None:
    db = _FakeDB(user=_user(), memories=[
        _mem(mid=1, value="旧的", superseded=2),
        _mem(mid=2, value="新的"),
    ])
    items = mt.recall_memories(db, 1)
    assert [i.value for i in items] == ["新的"]


def test_recall_filters_by_kind() -> None:
    db = _FakeDB(user=_user(), memories=[
        _mem(mid=1, kind=mt.KIND_CONSTRAINT, value="老人"),
        _mem(mid=2, kind=mt.KIND_EXPLICIT_PREF, value="不吃辣"),
    ])
    items = mt.recall_memories(db, 1, kinds=[mt.KIND_CONSTRAINT])
    assert [i.value for i in items] == ["老人"]


def test_recall_filters_by_scope() -> None:
    db = _FakeDB(user=_user(), memories=[
        _mem(mid=1, value="不吃辣", scope="diet"),
        _mem(mid=2, value="慢节奏", scope="rhythm"),
    ])
    items = mt.recall_memories(db, 1, scope="rhythm")
    assert [i.value for i in items] == ["慢节奏"]


def test_recall_limit_default_two() -> None:
    """召回默认最多 2 条（产品化提示词要求）。"""
    db = _FakeDB(user=_user(), memories=[_mem(mid=i, value=f"偏好{i}") for i in range(1, 6)])
    assert len(mt.recall_memories(db, 1)) == 2


def test_render_memory_clipped_to_120_chars() -> None:
    long_value = "很长的偏好" * 50
    db = _FakeDB(user=_user(), memories=[_mem(value=long_value)])
    text = mt.render_memories(mt.recall_memories(db, 1))
    assert len(text) <= mt.MAX_RECALL_CHARS + 20  # 含 [偏好] 前缀


# ---------------- 老数据兼容 ----------------

def test_legacy_preference_kind_reads_as_explicit_pref() -> None:
    """老行 kind='preference' + 纯文本 content_md → 按 explicit_pref 读出。"""
    row = UserMemory(
        id=9, user_id=1, kind="preference", content_md="出发地：桂林；天数：3",
        tags=[], evidence_message_ids=[], confidence=1.0,
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )
    db = _FakeDB(user=_user(), memories=[row])
    items = mt.recall_memories(db, 1)
    assert len(items) == 1
    assert items[0].kind == mt.KIND_EXPLICIT_PREF
    assert "桂林" in items[0].value


# ---------------- supersede ----------------

def test_supersede_marks_old_row() -> None:
    db = _FakeDB(user=_user(), memories=[_mem(mid=1, value="旧偏好")])
    assert mt.supersede(db, 1, 2) is True
    data = json.loads(db.memories[0].content_md)
    assert data["superseded_by"] == 2
    # 取代后不再被召回
    assert mt.recall_memories(db, 1) == []


# ---------------- 从原话抽取 ----------------

@pytest.mark.parametrize("text,kind,value_part", [
    ("我不吃辣，别推荐川菜", mt.KIND_EXPLICIT_PREF, "不吃辣"),
    ("这次带爸妈一起去", mt.KIND_CONSTRAINT, "老人"),
    ("行程太赶了", mt.KIND_REJECTED, "紧凑"),
    ("预算有点紧", mt.KIND_CONSTRAINT, "预算敏感"),
    ("想慢节奏玩", mt.KIND_EXPLICIT_PREF, "慢节奏"),
])
def test_extract_memories_from_text(text, kind, value_part) -> None:
    got = mt.extract_memories(text)
    assert any(c["kind"] == kind and value_part in c["value"] for c in got), got


def test_extract_memories_empty_for_neutral_text() -> None:
    """中性文本不产生记忆（宁可少记，不记错）。"""
    assert mt.extract_memories("帮我看看明天天气") == []


def test_extract_memories_dedup() -> None:
    """同句重复表达同一偏好只记一条。"""
    got = mt.extract_memories("不吃辣，真的不吃辣")
    assert sum(1 for c in got if c["value"] == "不吃辣") == 1


def test_save_from_text_writes_and_returns_ids() -> None:
    db = _FakeDB(user=_user())
    ids = mt.save_from_text(db, 1, "带老人去，不吃辣", source_message_id=42)
    assert len(ids) >= 2
    values = [json.loads(m.content_md)["value"] for m in db.memories]
    assert any("老人" in v for v in values)
    assert any("不吃辣" in v for v in values)


# ---------------- 疑问句防误写（2026-12-20 改进） ----------------

@pytest.mark.parametrize("text", [
    "有没有不吃辣的餐厅？",
    "哪里可以吃素",
    "带老人去桂林合适吗",
    "Does the hotel have vegetarian options?",
])
def test_extract_memories_skips_questions(text) -> None:
    """提问 ≠ 偏好表态：「有没有不吃辣的餐厅？」不能被记成「不吃辣」。"""
    assert mt.extract_memories(text) == []


def test_assertion_with_question_mark_still_recorded() -> None:
    """带第一人称明确表态的句子，即使有问号也照记（如「我不吃辣，有推荐吗？」）。"""
    got = mt.extract_memories("我不吃辣，有推荐吗？")
    assert any(c["value"] == "不吃辣" for c in got), got


# ---------------- 多语言抽取（en / vi-VN / th-TH） ----------------

@pytest.mark.parametrize("text,value_part", [
    ("I don't eat spicy food", "不吃辣"),
    ("We're traveling with my elderly parents", "老人"),
    ("I'm vegetarian", "素食"),
    ("Tôi không ăn cay", "不吃辣"),
    ("Đi với bố mẹ, đi chậm rãi", "老人"),
    ("ไม่กินเผ็ด", "不吃辣"),
    ("พาเด็กๆ ไปเที่ยว", "儿童"),
])
def test_extract_memories_multilingual(text, value_part) -> None:
    """四语用户都可能用母语表态；value 统一用中文规范词。"""
    got = mt.extract_memories(text)
    assert any(value_part in c["value"] for c in got), got


# ---------------- 去重 / 互斥取代（2026-12-20 改进） ----------------

def test_save_memory_dedupes_same_value() -> None:
    """同一偏好重复说只留一行，刷新过期与证据，不刷重复项。"""
    db = _FakeDB(user=_user())
    id1 = mt.save_memory(db, 1, kind=mt.KIND_EXPLICIT_PREF, value="不吃辣",
                         scope="diet", source_message_id=42)
    id2 = mt.save_memory(db, 1, kind=mt.KIND_EXPLICIT_PREF, value="不吃辣",
                         scope="diet", source_message_id=43)
    assert id1 == id2
    assert len(db.memories) == 1
    row = db.memories[0]
    assert 42 in (row.evidence_message_ids or [])
    assert 43 in (row.evidence_message_ids or [])


def test_save_memory_supersedes_conflicting_rhythm() -> None:
    """节律互斥：先说慢节奏后说紧凑 → 旧行被取代，不会两条并存自相矛盾。"""
    db = _FakeDB(user=_user())
    old = mt.save_memory(db, 1, kind=mt.KIND_EXPLICIT_PREF, value="偏好慢节奏", scope="rhythm")
    new = mt.save_memory(db, 1, kind=mt.KIND_EXPLICIT_PREF, value="偏好紧凑", scope="rhythm")
    assert old is not None and new is not None and new != old
    old_row = next(m for m in db.memories if m.id == old)
    assert json.loads(old_row.content_md)["superseded_by"] == new
    items = mt.recall_memories(db, 1)
    assert [i.value for i in items] == ["偏好紧凑"]


def test_non_exclusive_scope_coexists() -> None:
    """饮食类可并存：不吃辣 + 不吃海鲜 是两条独立约束。"""
    db = _FakeDB(user=_user())
    mt.save_memory(db, 1, kind=mt.KIND_EXPLICIT_PREF, value="不吃辣", scope="diet")
    mt.save_memory(db, 1, kind=mt.KIND_EXPLICIT_PREF, value="不吃海鲜", scope="diet")
    items = mt.recall_memories(db, 1)
    assert {i.value for i in items} == {"不吃辣", "不吃海鲜"}


# ---------------- 召回优先级：约束不能被 2 条上限挤掉 ----------------

def test_recall_prioritizes_constraints_over_prefs() -> None:
    db = _FakeDB(user=_user(), memories=[
        _mem(mid=1, kind=mt.KIND_CONSTRAINT, value="同行有老人，行动能力受限", scope="party"),
        _mem(mid=2, kind=mt.KIND_EXPLICIT_PREF, value="不吃辣", scope="diet"),
    ])
    items = mt.recall_memories(db, 1, limit=1)
    assert items[0].value == "同行有老人，行动能力受限"
