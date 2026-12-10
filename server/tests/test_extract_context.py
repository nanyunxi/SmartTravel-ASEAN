"""抽取上下文限定单测（app/agent/context_builder.py）。

用户诉求：不要无限塞历史、不要因上下文变长而更慢、只给模型必要状态、不被旧信息污染。

本文件锁定的硬规则：
1. 完整历史不进 prompt；
2. 本轮输入永不截断；P0 自身超预算时返回 used_fallback 由调用方走规则；
3. confirmed / assumed 分开标注；
4. pending_ask 只留 1 个；
5. memory ≤2 条且每条 ≤120 字，且过滤行程参数摘要；
6. 上一轮短答最多 1 条；
7. 裁剪顺序 P6→P5→P4→P3，P0/P1/P2 永不裁；
8. CompressionService 仍未启用（含源码守卫）。
"""
from __future__ import annotations

import inspect
import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.agent import context_builder as cb
from app.agent.context_builder import (
    SEC_ACTIVE,
    SEC_ASSUMED,
    SEC_CONFIRMED,
    SEC_FACT,
    SEC_MEMORY,
    SEC_PENDING,
    SEC_PREV,
    SEC_USER_INPUT,
    build_extract_prompt,
)
from app.schemas.slots import SlotsIn

ORIGIN = {"name": "桂林", "name_zh": "桂林", "lat": 25.27, "lng": 110.29, "poi_id": 1}


class _Conv:
    """会话桩件：只有上下文构造器真正会读的字段。"""

    def __init__(self, slots=None, *, conv_id: int = 1, user_id: int | None = 1) -> None:
        self.id = conv_id
        self.user_id = user_id
        self.guest_id = None
        self.title = "x"
        self.ask_round = 0
        self.slots = slots if slots is not None else {"locale": "zh-CN"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


class _FakeMessage:
    def __init__(self, content: dict) -> None:
        self.content_json = content


class _FakeQuery:
    """只实现 `filter().order_by().limit().all()` 这条链。

    `_FakeDB` 收到的列表按「新 → 旧」传入，与 `order_by(Message.id.desc())` 一致。
    """

    def __init__(self, texts: list[str]) -> None:
        self._texts = texts

    def filter(self, *_a, **_kw):  # noqa: ANN001, ANN201
        return self

    def order_by(self, *_a, **_kw):  # noqa: ANN001, ANN201
        return self

    def limit(self, n: int):  # noqa: ANN201
        self._texts = self._texts[:n]
        return self

    def all(self):  # noqa: ANN201
        return [_FakeMessage({"text": t}) for t in self._texts]


class _FakeDB:
    """最小 DB 桩件：只支持「最近用户消息」查询。"""

    def __init__(self, user_texts: list[str] | None = None) -> None:
        self.user_texts = list(user_texts or [])

    def query(self, *_a, **_kw):  # noqa: ANN001, ANN201
        return _FakeQuery(self.user_texts)

    def get(self, *_a, **_kw):  # noqa: ANN001, ANN201
        return None


class _FakeMemory:
    """记忆桩件：recall 返回预置条目，用来验证条数/长度/过滤规则。"""

    def __init__(self, items: list[dict]) -> None:
        self.items = items
        self.calls: list[int | None] = []

    def recall(self, db, user_id, keywords=None, limit=None):  # noqa: ANN001, ANN201
        self.calls.append(limit)
        return self.items[: (limit or len(self.items))]


def _build(**over):
    """带默认值的构造调用，测试只覆盖关心的参数。"""
    kwargs = {
        "db": None,
        "conv": _Conv(),
        "base_slots": SlotsIn(locale="zh-CN"),
        "text": "我想去阳朔玩两天",
        "pending_ask": None,
        "locale": "zh-CN",
        "memory_service": None,
    }
    kwargs.update(over)
    return build_extract_prompt(**kwargs)


# ---------------- 1. 完整历史不进 prompt ----------------


def test_full_history_never_enters_prompt() -> None:
    """10 条 user/assistant 历史不得出现在 prompt 里（历史只取「上一轮短答」）。"""
    history = [f"这是第{i}轮很长的历史消息，包含大量与本次抽取无关的闲聊内容，绝不能进上下文。" for i in range(10)]
    db = _FakeDB(history)
    bundle = _build(db=db, conv=_Conv({"locale": "zh-CN"}), text="我想去阳朔玩两天")

    for item in history:
        assert item not in bundle.prompt, "完整历史被注入抽取 prompt"
    # 连「历史」这个词都不该出现（避免误导模型去回忆）
    assert "历史对话" not in bundle.prompt
    assert "assistant" not in bundle.prompt


# ---------------- 2. 本轮输入完整保留 ----------------


def test_current_input_never_truncated() -> None:
    """当前输入超过预算时仍完整保留，低优先级段全部被裁。"""
    long_text = "我想去阳朔玩两天" + "，还想去遇龙河漂流" * 300
    assert len(long_text) > 2500

    db = _FakeDB(["上一轮短答"])
    memory = _FakeMemory([{"content_md": "用户忌口：不吃辣", "tags": ["diet"], "note": "仅作参考"}])
    bundle = _build(
        db=db,
        conv=_Conv({"locale": "zh-CN", "lodging_area": "阳朔县",
                    "_trip_decision": {"target": "阳朔", "source_message_id": 3}}),
        text=long_text,
        pending_ask="days",
        memory_service=memory,
    )

    assert long_text in bundle.prompt, "本轮用户输入被截断"
    assert SEC_USER_INPUT in bundle.included_sections
    # 低优先级段被裁（P6/P5/P4/P3）
    assert bundle.omitted_sections, "超预算却没有任何段被裁"
    for dropped in bundle.omitted_sections:
        assert dropped not in (SEC_USER_INPUT, SEC_PENDING, SEC_CONFIRMED, SEC_ASSUMED)


def test_p0_alone_over_budget_falls_back() -> None:
    """P0 本身超预算：不静默截断，标记 used_fallback 让调用方走规则抽取。"""
    huge = "阳" * 3000
    bundle = _build(text=huge)
    assert bundle.used_fallback is True
    assert huge in bundle.prompt  # 仍然不截断用户话


# ---------------- 3. confirmed 与 assumed 分开 ----------------


def test_confirmed_and_assumed_are_separated() -> None:
    """confirmed 段不含 start_time，assumed 段含 start_time。"""
    conv = _Conv({
        "locale": "zh-CN",
        "days": 2,
        "origin": ORIGIN,
        "start_time": "09:00",
        "_confirmed": ["days", "origin"],
        "_assumed": ["start_time"],
    })
    slots = SlotsIn(days=2, origin=ORIGIN, locale="zh-CN", start_time="09:00")
    bundle = _build(conv=conv, base_slots=slots)

    confirmed_part = _section_text(bundle.prompt, "【当前已确认槽位】")
    assumed_part = _section_text(bundle.prompt, "【默认假设（非用户确认）】")
    assert "days" in confirmed_part and "origin" in confirmed_part
    assert "start_time" not in confirmed_part, "默认假设混进了「已确认」"
    assert "start_time" in assumed_part


def test_unconfirmed_slot_is_not_listed_as_confirmed() -> None:
    """值存在但未确认（不在 _confirmed 里）不得出现在「已确认」段。"""
    conv = _Conv({"locale": "zh-CN", "days": 3, "budget_cny": 800,
                  "_confirmed": ["days"], "_assumed": []})
    slots = SlotsIn(days=3, budget_cny=800, locale="zh-CN")
    bundle = _build(conv=conv, base_slots=slots)

    confirmed_part = _section_text(bundle.prompt, "【当前已确认槽位】")
    assert "budget_cny" not in confirmed_part


# ---------------- 4. pending_ask 只有一个 ----------------


def test_pending_ask_only_one() -> None:
    """只出现当前等待的那一个字段，不并列 days/party。"""
    conv = _Conv({"locale": "zh-CN", "days": 2,
                  "party": {"adults": 2, "elders": 0, "children": 0},
                  "_confirmed": ["days", "party"], "_awaiting_ask": "start_time"})
    slots = SlotsIn(days=2, party={"adults": 2}, locale="zh-CN")
    bundle = _build(conv=conv, base_slots=slots, pending_ask="start_time")

    pending_part = _section_text(bundle.prompt, "【当前等待回答的问题】")
    assert "start_time" in pending_part
    assert "days" not in pending_part
    assert "party" not in pending_part
    # 只给问句 key，不给选项列表
    assert "ask.start_time" in pending_part
    assert "options" not in bundle.prompt


# ---------------- 5. memory 最多 2 条、每条 ≤120 字 ----------------


def test_memory_capped_at_two_items_and_120_chars() -> None:
    """5 条长记忆 → prompt 里只有 2 条，且每条 ≤120 字。"""
    items = [
        {"content_md": "用户忌口：" + "不吃辣" * 60, "tags": ["diet"], "note": "仅作参考"},
        {"content_md": "用户兴趣：" + "喜欢自然风光" * 40, "tags": ["interests"], "note": "仅作参考"},
        {"content_md": "节奏偏好：" + "轻松" * 80, "tags": ["rhythm"], "note": "仅作参考"},
        {"content_md": "住宿偏好：" + "住阳朔县城" * 40, "tags": ["lodging"], "note": "仅作参考"},
        {"content_md": "强度偏好：" + "强度弱" * 60, "tags": ["strength"], "note": "仅作参考"},
    ]
    memory = _FakeMemory(items)
    bundle = _build(db=_FakeDB([]), memory_service=memory, conv=_Conv({"locale": "zh-CN"}))

    memory_part = _section_text(bundle.prompt, "【历史偏好参考（仅作参考，不作为行程事实）】")
    lines = [ln for ln in memory_part.splitlines() if ln.strip().startswith("-")]
    assert len(lines) == 2, f"记忆条数应 ≤2，实际 {len(lines)}"
    for line in lines:
        body = line.lstrip("- ").strip()
        assert len(body) <= 120, f"单条记忆超长：{len(body)}"


def test_memory_skips_trip_parameter_summary() -> None:
    """chat.py 落库的行程参数摘要（出发地/天数/同行）不得进抽取上下文。"""
    items = [
        {"content_md": "出发地：桂林；天数：2；同行：成人2/老人1/儿童0；预算：300元", "tags": []},
        {"content_md": "用户忌口：不吃辣", "tags": ["diet"]},
    ]
    memory = _FakeMemory(items)
    bundle = _build(db=_FakeDB([]), memory_service=memory, conv=_Conv({"locale": "zh-CN"}))

    memory_part = _section_text(bundle.prompt, "【历史偏好参考（仅作参考，不作为行程事实）】")
    assert "出发地：" not in memory_part, "旧行程参数被当成偏好注入"
    assert "不吃辣" in memory_part


def test_memory_disabled_by_config(monkeypatch) -> None:
    """`TRAVEL_EXTRACT_MEMORY_MAX_ITEMS=0` 时整段不出现。"""
    monkeypatch.setattr(cb, "_limits", lambda: (2500, 0, 1))
    memory = _FakeMemory([{"content_md": "用户忌口：不吃辣", "tags": ["diet"]}])
    bundle = _build(db=_FakeDB([]), memory_service=memory)
    assert SEC_MEMORY not in bundle.included_sections
    assert memory.calls == []


# ---------------- 6. 上一轮短答最多 1 条 ----------------


def test_previous_short_answer_only_latest() -> None:
    """3 轮短答历史，只注入最近 1 条。"""
    # 桩件按 `.order_by(Message.id.desc())` 的语义：列表本身就是「新 → 旧」
    db = _FakeDB(["4个人", "阳朔县", "两天"])
    bundle = _build(db=db, text="早上9点", pending_ask="start_time")

    prev_part = _section_text(bundle.prompt, "【上一轮用户短答】")
    assert prev_part.count("上一轮用户短答") == 1
    assert "4个人" in prev_part
    assert "阳朔县" not in prev_part
    assert "两天" not in prev_part


def test_previous_answer_skipped_when_not_answering_ask() -> None:
    """当前轮不是在回答追问时，不注入上一轮短答（避免无谓的旧信息）。"""
    db = _FakeDB(["两天", "阳朔县"])
    bundle = _build(db=db, text="帮我重新排一下三天的行程", pending_ask=None)
    assert SEC_PREV not in bundle.included_sections


def test_previous_answer_skipped_when_too_long() -> None:
    """上一轮不是短答（>24 字）时不注入。"""
    db = _FakeDB(["我想从桂林出发去阳朔玩两天，还想顺便去兴坪古镇看看漓江"])
    bundle = _build(db=db, text="9点", pending_ask="start_time")
    assert SEC_PREV not in bundle.included_sections


def test_previous_answer_skips_current_message() -> None:
    """当前轮消息已先落库：按文本相等跳过，不能把本轮当成「上一轮」。"""
    db = _FakeDB(["9点", "两天"])
    bundle = _build(db=db, text="9点", pending_ask="start_time")
    prev_part = _section_text(bundle.prompt, "【上一轮用户短答】")
    assert "两天" in prev_part
    assert "上一轮用户短答：9点" not in prev_part

# ---------------- 7. 预算裁剪顺序 ----------------


def test_budget_trims_low_priority_first(monkeypatch) -> None:
    """超预算时先裁 P6→P5→P4→P3，P0/P1/P2 一个都不裁。"""
    conv = _Conv({
        "locale": "zh-CN", "days": 2, "origin": ORIGIN,
        "lodging_area": "阳朔县",
        "_confirmed": ["days", "origin"],
        "_assumed": ["start_time"],
        "_trip_decision": {"target": "阳朔", "source_message_id": 9},
    })
    slots = SlotsIn(days=2, origin=ORIGIN, locale="zh-CN")
    db = _FakeDB(["阳朔县"])
    memory = _FakeMemory([{"content_md": "用户忌口：不吃辣", "tags": ["diet"]}])

    def _run(budget: int):
        monkeypatch.setattr(cb, "_limits", lambda: (budget, 2, 1))
        return _build(
            db=db, conv=conv, base_slots=slots, text="第2天能改成遇龙河吗",
            pending_ask="start_time", memory_service=memory,
        )

    # 先量出「全段都在」时的长度，再把预算收紧 1 个字符：必然先裁最低优先级的 P5
    full = _run(10_000)
    assert set(full.included_sections) >= {SEC_PREV, SEC_MEMORY}
    bundle = _run(full.estimated_chars - 1)

    assert bundle.estimated_chars <= full.estimated_chars - 1
    assert bundle.omitted_sections == (SEC_MEMORY,), bundle.omitted_sections
    assert SEC_MEMORY not in bundle.included_sections
    # P0/P1/P2/P3 都还在；P0 原文完整
    for kept in (SEC_USER_INPUT, SEC_PENDING, SEC_CONFIRMED, SEC_ASSUMED, SEC_ACTIVE, SEC_PREV):
        assert kept in bundle.included_sections
    assert "第2天能改成遇龙河吗" in bundle.prompt
    assert bundle.used_fallback is False


def test_drop_order_is_deterministic() -> None:
    """裁剪顺序固定：事实引用 → 记忆 → 上一轮短答 → 活动对象。"""
    assert cb.DROP_ORDER == (SEC_FACT, SEC_MEMORY, SEC_PREV, SEC_ACTIVE)
    assert cb.MANDATORY == frozenset({SEC_USER_INPUT, SEC_PENDING, SEC_CONFIRMED, SEC_ASSUMED})


def test_sections_never_exceed_default_budget() -> None:
    """默认配置下，正常输入构造出的 prompt 一定 ≤2500 字符。"""
    conv = _Conv({
        "locale": "zh-CN", "days": 2, "origin": ORIGIN,
        "_confirmed": ["days", "origin", "party", "budget_cny", "start_date"],
        "_assumed": ["start_time", "rhythm"],
    })
    slots = SlotsIn(days=2, origin=ORIGIN, budget_cny=300,
                    party={"adults": 2, "elders": 1, "children": 0},
                    locale="zh-CN", start_date="2026-12-12")
    memory = _FakeMemory([{"content_md": "用户忌口：" + "不吃辣" * 50, "tags": ["diet"]}])
    bundle = _build(conv=conv, base_slots=slots, text="还有老人，预算三百", memory_service=memory)
    assert bundle.estimated_chars <= 2500


# ---------------- 8. 压缩服务仍未启用 ----------------


def test_context_builder_does_not_import_compression() -> None:
    """源码守卫：context_builder.py 不 import CompressionService。

    用 AST 检查 import 语句而不是字符串包含——docstring 里说明「为什么不启用它」
    是允许的（那正是本任务的决策依据），真正的红线是**接线**。
    """
    import ast
    import pathlib

    # 读文件而不是 inspect.getsource：全量跑时其他用例会 monkeypatch 模块，
    # `inspect.getsource` 依赖 __code__.co_firstlineno，被 patch 后可能取到
    # 相邻方法甚至别的模块的源码（实测：单独跑通过、全量跑假失败）。
    src_path = pathlib.Path(cb.__file__)
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported.update(alias.name for alias in node.names)
    assert not any("compression" in name.lower() for name in imported), imported
    assert "CompressionService" not in {n.split(".")[-1] for n in imported}


def test_fsm_source_guard_still_holds() -> None:
    """fsm.py 仍不实例化 CompressionService（沿用 test_p19 的源码守卫口径）。"""
    from app.agent.fsm import AgentFSM

    src = inspect.getsource(AgentFSM)
    assert "CompressionService" not in src


def test_fsm_calls_context_builder() -> None:
    """fsm.py 的抽取确实走 context builder，而不是手写拼接。"""
    from app.agent import fsm as fsm_mod

    src = inspect.getsource(fsm_mod._extract_with_llm)
    assert "build_extract_prompt(" in src
    assert "run_extract(bundle.prompt)" in src
    # 旧的「手写偏好 + 已确认槽位」拼接已移除
    assert "_recall_memory()" not in src
    assert "_known_slots_text()" not in src


# ---------------- 辅助 ----------------


def _section_text(prompt: str, header: str) -> str:
    """取出某一段的正文（到下一个【 之前）。"""
    start = prompt.find(header)
    if start < 0:
        return ""
    body_start = start + len(header)
    next_header = prompt.find("\n\n【", body_start)
    body = prompt[body_start: next_header if next_header > 0 else len(prompt)]
    return body.strip()


def test_section_helper_works() -> None:
    """自检：辅助函数本身可靠，避免断言因空串而假通过。"""
    prompt = "前缀\n\n【A】\n内容A\n\n【B】\n内容B"
    assert "内容A" in _section_text(prompt, "【A】")
    assert "内容B" not in _section_text(prompt, "【A】")


@pytest.mark.parametrize("locale", ["zh-CN", "en", "vi-VN", "th-TH"])
def test_locale_does_not_break_builder(locale: str) -> None:
    """四种界面语言下构造器都能工作（prompt 骨架固定中文，槽位值原样）。"""
    bundle = _build(locale=locale, base_slots=SlotsIn(locale=locale))  # type: ignore[arg-type]
    assert SEC_USER_INPUT in bundle.included_sections
    assert bundle.estimated_chars > 0
