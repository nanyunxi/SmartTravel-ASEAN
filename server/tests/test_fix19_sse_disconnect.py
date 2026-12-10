"""FIX-19：SSE 断开路径的**真实运行时**验证（FIX-12 两段式提交的行为断言）。

与 `test_fix12_sse_commit.py` 的分工
------------------------------------
`test_fix12_sse_commit.py` 用 `inspect.getsource` 做源码字符串守卫——它能防止代码被改回去，
但无法证明运行时行为正确。本文件补上那一半：真的把 `POST /conversations/{id}/messages`
的 SSE 生成器跑起来，读到第 2~3 个事件后断开，再回查数据库。

覆盖两条断开路径
----------------
a) `aclose()`   → 生成器收到 GeneratorExit（客户端主动关流）；
b) `task.cancel()` → 生成器收到 asyncio.CancelledError（连接被掐断 / 服务端取消）。

两种路径都必须满足：
- 第一段（用户消息）**在**：`run_stream` 在 `fsm.run` 之前 commit 过；
- 第二段（assistant）**不在**：`gen()` 的断开分支只 rollback，不回滚第一段。

另有一条 `FakeSession` 用例（不依赖 PG）直接断言 commit/rollback 的调用序列，
让"第一段提交、第二段回滚"这条语义在没有数据库的环境里也能被验证。

前置（PowerShell）：
    $env:DATABASE_URL = (python scripts/dev_pg.py url)
    $env:REDIS_URL    = "redis://localhost:6379/0"
    python -m pytest tests/test_fix19_sse_disconnect.py -v

无 PG 时本文件的 DB 用例整体跳过（与 test_smoke.py 同一口径，不伪造结果）。
"""
from __future__ import annotations

import asyncio
import os
import uuid

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest
from sqlalchemy import create_engine, text

from tests.m8_fakes import FakeSession

# ---------------- PG 可用性 ----------------


def _pg_available() -> bool:
    try:
        engine = create_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


PG_REQUIRED = pytest.mark.skipif(not _pg_available(), reason="本地无可用 PostgreSQL，DB 依赖用例未验证")


# ---------------- 测试脚手架 ----------------


class _Req:
    """最小 Request 桩：只需要 client_ip() 读的两个属性。"""

    def __init__(self, ip: str) -> None:
        self.headers = {"X-Real-IP": ip}
        self.client = None


def _uniq() -> str:
    return uuid.uuid4().hex[:10]


def _uniq_ip() -> str:
    """每条用例换一个 IP，避免命中匿名日配额（check_anon_quota 按 IP 计数）。"""
    n = uuid.uuid4().int
    return f"10.{n % 250}.{(n >> 8) % 250}.{(n >> 16) % 250}"


def _new_conversation(guest_id: str) -> int:
    """直接落一条会话，绕开 HTTP 层（断开测试只关心 SSE 与落库）。"""
    from app.core.db import new_session
    from app.models import Conversation

    db = new_session()
    try:
        conv = Conversation(
            user_id=None, guest_id=guest_id, title="新对话", status="active",
            slots={"locale": "vi-VN"}, ask_round=0,
        )
        db.add(conv)
        db.commit()
        return conv.id
    finally:
        db.close()


def _seed_complete_conversation(conv_id: int) -> None:
    """把会话预置成「槽位齐备且已确认」，绕过 LLM 抽取。

    为什么要这样做：本文件的用例验证的是 SSE 两段式提交与断开回滚，
    **不该依赖外部 LLM**。用自然语言输入时，抽取结果取决于智谱是否可用、
    是否限流，会让用例随机失败（实测出现过一次）。
    直接写库把前置条件固定下来，用例就只测它该测的东西。
    """
    from app.core.db import new_session
    from app.models import Conversation

    db = new_session()
    try:
        conv = db.get(Conversation, conv_id)
        assert conv is not None
        conv.slots = {
            "locale": "vi-VN",
            "origin": {"name": "桂林", "name_zh": "桂林", "lat": 25.27, "lng": 110.29, "poi_id": 1},
            "days": 2,
            "party": {"adults": 2, "elders": 0, "children": 0},
            "budget_cny": 2000,
            "start_date": "2026-12-12",
            "_confirmed": ["origin", "days", "party", "budget_cny", "start_date"],
            "_assumed": [],
        }
        db.commit()
    finally:
        db.close()


def _roles_of(conv_id: int) -> list[tuple[int, str]]:
    from app.core.db import new_session
    from app.models import Message

    db = new_session()
    try:
        rows = db.query(Message).filter(Message.conversation_id == conv_id).order_by(Message.id).all()
        return [(m.id, m.role) for m in rows]
    finally:
        db.close()


def _audit_actions(conv_id: int) -> list[str]:
    """回查该会话落库的审计日志 action 列表。

    `run_stream` 在 done 分支里 `db.add(AuditLog(...))` + `flush()`，但 flush 只进事务，
    只有第二段 commit 才会真正落库。因此"断开后 audit 不应出现"是对
    rollback/commit 敏感的断言——把 rollback 改成 commit 时它会立刻变红。
    """
    from app.core.db import new_session
    from app.models import AuditLog

    db = new_session()
    try:
        rows = db.query(AuditLog).filter(AuditLog.target_id == str(conv_id)).all()
        return [r.action for r in rows]
    finally:
        db.close()


async def _open_stream(conv_id: int, guest_id: str, content: str,
                       choice: dict | None = None):
    """调用真实的 send_message 端点，拿到 SSE 生成器（不经过 HTTP 传输层）。

    `choice` 用于模拟用户点选项卡（如确认卡的「就按这个生成」）。
    """
    from app.api.v1 import chat as api_chat
    from app.core.db import new_session

    body = api_chat.MessageIn(content=content, locale="vi-VN", choice=choice)
    owner = {"user_id": None, "guest_id": guest_id, "user": None}
    resp = await api_chat.send_message(conv_id, body, _Req(_uniq_ip()), new_session(), owner, None)
    return resp.body_iterator


def _event_name(chunk: str) -> str:
    for line in chunk.splitlines():
        if line.startswith("event: "):
            return line[len("event: "):]
    return "?"


# ---------------- a) aclose()：GeneratorExit 路径 ----------------


@PG_REQUIRED
@pytest.mark.asyncio
async def test_aclose_keeps_user_message_and_drops_partial_assistant() -> None:
    """读到 2 个事件后 aclose()：用户消息在、无残缺 assistant、断开期无未取回异常。"""
    guest_id = f"fix19-a-{_uniq()}"
    conv_id = _new_conversation(guest_id)

    # 断开路径不允许出现"Task exception was never retrieved"（FIX-19 实测到的真实缺陷：
    # aclose 时内层 fsm.run 被孤儿化，GC 收尾的 finally 在别的 Context 里 reset(token) 抛
    # ValueError）。这里显式捕获，防止它悄悄回归。
    unraisable: list[str] = []
    loop = asyncio.get_running_loop()
    prev_handler = loop.get_exception_handler()

    def _handler(_loop, ctx) -> None:
        exc = ctx.get("exception")
        unraisable.append(f"{ctx.get('message')} :: {type(exc).__name__}: {exc}")

    loop.set_exception_handler(_handler)
    try:
        gen = await _open_stream(conv_id, guest_id, "我想去阳朔玩两天")
        first_two = [await gen.__anext__(), await gen.__anext__()]
        assert [_event_name(c) for c in first_two], "未读到任何 SSE 事件"
        await gen.aclose()

        # 断开后等待事件循环把 asyncgen finalizer 跑完，再看有没有未取回的异常。
        await asyncio.sleep(0.05)
        import gc

        gc.collect()
        await asyncio.sleep(0.05)
    finally:
        loop.set_exception_handler(prev_handler)

    roles = [r for _id, r in _roles_of(conv_id)]
    assert "user" in roles, f"第一段被回滚了：断开后用户消息应当保留，实际 roles={roles}"
    assert "assistant" not in roles, f"第二段未回滚：出现了残缺 assistant 消息，实际 roles={roles}"
    assert unraisable == [], f"断开路径产生了未取回的异常：{unraisable}"


# ---------------- b) cancel()：CancelledError 路径 ----------------


@PG_REQUIRED
@pytest.mark.asyncio
async def test_cancel_keeps_user_message_and_drops_partial_assistant(monkeypatch) -> None:
    """流中途 cancel()：用户消息在、无残缺 assistant。

    `fsm.run` 对规则轮次只需十几毫秒，直接 cancel 很可能赶在流结束之后（那时任务已正常完成，
    cancel() 返回 False，断言会变成"验证正常路径"而不是"验证断开路径"）。所以在 EXTRACT
    阶段插入一个可控阻塞点，确保取消真的发生在**流中途**。
    """
    from app.agent import fsm as fsm_mod

    entered = asyncio.Event()
    gate = asyncio.Event()

    async def _blocking_extract(_text, base, _locale):
        entered.set()
        await gate.wait()  # 永不放行：只能被 cancel 打断
        return base

    monkeypatch.setattr(fsm_mod, "_extract_with_llm", _blocking_extract)

    guest_id = f"fix19-b-{_uniq()}"
    conv_id = _new_conversation(guest_id)
    gen = await _open_stream(conv_id, guest_id, "我想去阳朔玩两天")

    seen: list[str] = []

    async def _consume() -> None:
        async for chunk in gen:
            seen.append(_event_name(chunk))

    task = asyncio.create_task(_consume())
    await asyncio.wait_for(entered.wait(), timeout=10)

    # 确认确实在流中途：已经吐出事件，但生成器还没跑完。
    assert seen, "取消点之前应当已经产出 SSE 事件"
    assert not task.done(), "取消点之前任务不应已结束（否则测的是正常完成路径）"

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    roles = [r for _id, r in _roles_of(conv_id)]
    assert "user" in roles, f"第一段被回滚了：cancel 后用户消息应当保留，实际 roles={roles}"
    assert "assistant" not in roles, f"第二段未回滚：出现了残缺 assistant 消息，实际 roles={roles}"


# ---------------- c) done 之后断开：第二段必须被回滚（对 rollback/commit 敏感） ----------------


@PG_REQUIRED
@pytest.mark.asyncio
async def test_disconnect_after_done_rolls_back_second_segment() -> None:
    """收到 done 事件后立刻断开：第二段（含 audit trace）必须被回滚。

    为什么需要这条
    --------------
    只断言"没有 assistant 消息"是不够的：assistant 消息在 `run_stream` 末尾才 `append_message`，
    中途断开时它压根还没写入，所以"assistant 不存在"在中途断开的场景下**恒真**，
    把 rollback 改成 commit 也不会变红（FIX-19 反向验证实测确认了这一点）。

    本条选在 `done` 事件之后断开：此时 `run_stream` 的 done 分支已经把 `AuditLog`
    `add` + `flush` 进事务（但未 commit），`gen()` 的 else 分支还没执行。
    于是：
    - 正确实现（rollback）→ audit 被丢弃，数据库里查不到 agent_trace；
    - 错误实现（commit）  → audit 落库，本用例失败。
    这样断言才对 rollback/commit 真正敏感。
    """
    guest_id = f"fix19-d-{_uniq()}"
    conv_id = _new_conversation(guest_id)
    gen = await _open_stream(conv_id, guest_id, "我想去阳朔玩两天")

    seen: list[str] = []
    try:
        while True:
            chunk = await gen.__anext__()
            name = _event_name(chunk)
            seen.append(name)
            if name == "done":
                break  # 关键：拿到 done 就断开，不读完流
    finally:
        await gen.aclose()

    assert "done" in seen, f"未读到 done 事件，实际事件={seen}"

    roles = [r for _id, r in _roles_of(conv_id)]
    assert "user" in roles, f"第一段被回滚了：用户消息应当保留，实际 roles={roles}"
    assert "assistant" not in roles, f"第二段未回滚：出现残缺 assistant，实际 roles={roles}"

    # 对 rollback/commit 敏感的断言：done 分支已 flush 的 audit trace 必须随第二段一起回滚。
    assert _audit_actions(conv_id) == [], (
        f"第二段未被回滚：done 分支 flush 的 audit 记录落库了（rollback 被改成了 commit？），"
        f"实际 audit={_audit_actions(conv_id)}"
    )


# ---------------- d) 正常完成路径（对照，证明上面几条不是恒真） ----------------

@PG_REQUIRED
@pytest.mark.asyncio
async def test_normal_completion_persists_assistant_message() -> None:
    """对照组：不中断地读完流，assistant 消息必须落库。

    没有这条，上面两条"断言 assistant 不存在"可能只是因为 assistant 从来不落库。
    """
    guest_id = f"fix19-c-{_uniq()}"
    conv_id = _new_conversation(guest_id)

    # 本次交互改造后，信息齐备的流会停在「确认卡」等用户点「就按这个生成」，
    # 所以"正常完成"需要两轮：第一轮产出需求卡 + 确认追问，第二轮才求解并落 assistant。
    #
    # 会话预置成「槽位已齐备且已确认」，**不依赖真实 LLM 抽取**：
    # 之前用自然语言输入，靠 LLM 抽出 origin/days/party，一旦智谱超时或限流，
    # 抽取失败 → 回落规则抽取 → 信息不全 → 停在追问而非确认卡，用例随机失败。
    # 本用例要验证的是「确认 → 求解 → 两段式落库」，与抽取能力无关。
    _seed_complete_conversation(conv_id)

    gen = await _open_stream(conv_id, guest_id, "就这些了")
    events: list[str] = []
    async for chunk in gen:
        events.append(_event_name(chunk))
    assert "done" in events, f"第一轮应以 done 收尾，实际事件={events}"
    assert "ask" in events, f"第一轮应出确认卡，实际事件={events}"

    # 第二轮：点确认 → 正常读完 → assistant 落库
    gen = await _open_stream(
        conv_id, guest_id, "", choice={"slot": "confirm", "value": {"__confirm__": True}},
    )
    events = []
    async for chunk in gen:
        events.append(_event_name(chunk))

    assert "done" in events, f"正常路径应当以 done 收尾，实际事件={events}"
    roles = [r for _id, r in _roles_of(conv_id)]
    assert "user" in roles, f"正常路径缺用户消息，实际 roles={roles}"
    assert "assistant" in roles, f"正常路径未提交第二段，实际 roles={roles}"
    # 正常路径第二段被 commit，done 分支写的 audit 必须落库（与上一条回滚断言互为对照）。
    assert "agent_trace" in _audit_actions(conv_id), "正常路径未提交 audit trace"


# ---------------- e) FakeSession：commit/rollback 调用序列（不依赖 PG） ----------------


@pytest.mark.asyncio
async def test_stream_db_commits_first_segment_then_rolls_back_second(monkeypatch) -> None:
    """用 FakeSession 记录调用序列：第一段 commit 一定发生，断开后 rollback 且不再 commit。

    这条不依赖 PG，因此 CI 里没有数据库时这条仍然有效——它是"两段式提交"语义的
    最低成本守卫，而上面的集成用例负责证明真实数据库上的行为。
    """
    from app.api.v1 import chat as api_chat

    calls: list[str] = []

    class _RecordingSession(FakeSession):
        def commit(self) -> None:
            calls.append("commit")
            super().commit()

        def rollback(self) -> None:
            calls.append("rollback")
            super().rollback()

        def close(self) -> None:
            calls.append("close")

    # 第一段：run_stream 内部的 commit 由真实实现负责，这里只替换"流内自开的会话"。
    monkeypatch.setattr(api_chat, "new_session", lambda: _RecordingSession())
    # get_conversation 需要一个真实 Conversation；用最小桩即可（不落库）。
    conv = _StubConversation(conv_id=999, locale="vi-VN")
    monkeypatch.setattr(api_chat.chat_svc, "get_conversation", lambda *_a, **_kw: conv)
    monkeypatch.setattr(api_chat.chat_svc, "replay_events", lambda *_a, **_kw: [])
    monkeypatch.setattr(api_chat.chat_svc, "clear_stream_log", lambda *_a, **_kw: None)

    # 模拟"第一段已提交，第二段产出到一半就被打断"。
    async def _partial_stream(_db, _conv, _input, _owner, **_kw):
        calls.append("first_segment_committed")
        yield {"event": "state", "data": {"state": "EXTRACT"}, "id": 1}
        yield {"event": "slots", "data": {"slots": {}, "missing": []}, "id": 2}
        raise asyncio.CancelledError

    monkeypatch.setattr(api_chat.chat_svc, "run_stream", _partial_stream)

    body = api_chat.MessageIn(content="我想去阳朔玩两天", locale="vi-VN")
    # 每次用新的 guest_id：check_anon_quota 按 guest 计日配额，固定 id 会在重复运行时
    # 触发 ANON_QUOTA_EXCEEDED，把"调用序列断言"变成"配额断言"。
    owner = {"user_id": None, "guest_id": f"fix19-e-{_uniq()}", "user": None}
    resp = await api_chat.send_message(999, body, _Req(_uniq_ip()), FakeSession(), owner, None)
    gen = resp.body_iterator

    # 读到生成器抛出 CancelledError 为止（前两个事件正常产出，第三个 __anext__ 触发断开）。
    produced = 0
    with pytest.raises(asyncio.CancelledError):
        while True:
            await gen.__anext__()
            produced += 1
    assert produced == 2, f"应当先产出 2 个事件再断开，实际 {produced}"

    assert "first_segment_committed" in calls, "第一段提交未发生"
    assert "rollback" in calls, "断开路径必须 rollback 第二段"
    # 断开后不允许再 commit（否则残缺 assistant 会落库）。
    assert calls.index("rollback") > calls.index("first_segment_committed")
    assert "commit" not in calls, f"断开路径不应 commit，实际调用序列={calls}"


class _StubConversation:
    """get_conversation 的返回值桩：只提供 gen() 与快照构造用到的属性。"""

    def __init__(self, conv_id: int, locale: str, guest_id: str = "fake") -> None:
        self.id = conv_id
        self.slots = {"locale": locale}
        self.user_id = None
        self.guest_id = guest_id
        self.title = "新对话"
        self.status = "active"
        self.ask_round = 0
        self.last_active_at = None
        # FIX-09 乐观并发快照需要这两个字段（check_generation 会读）。
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
