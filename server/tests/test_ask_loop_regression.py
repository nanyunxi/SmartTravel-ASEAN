"""追问死循环回归（截图现场）。

用户反馈截图里发生的事：
1. 问句显示成 `09:00`——`ask.start_time` 的文案被误写成时间值，不是问句；
2. 同一个「09:00」被连问两遍；
3. 用户答「是的」，仍被再问一遍；
4. 底部一直挂「等待你的选择」。

根因（三个独立的确定性缺陷，与"模型笨"无关）：
- `web/src/locales/*.ts` 的 `ask.start_time` 写成了 `'09:00'` / `'Leave at 09:00'`；
- 附加追问（start_time 等）没有「同意」语义：`is_agreement` 不存在，
  用户回「是的」既抽不出字段、也没有可点的跳过按钮 → missing 里仍有该项；
- `self.conv.slots = slots.model_dump()` 会整体替换字典，把 `_assumed` /
  `_ask_counts` 等 `_` 前缀的保留键冲掉 → 已经采用过默认值的项又被判成缺失
  → 与下一个附加项交替反复追问（start_time ↔ lodging_area 死循环）。

本文件守住这三条。
"""
from __future__ import annotations

import os
import pathlib
import re

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest

from app.agent import slot_policy
from app.agent.fsm import AgentFSM
from app.schemas.slots import SlotsIn

WEB_LOCALES = pathlib.Path(__file__).resolve().parents[2] / "web" / "src" / "locales"


class _Conv:
    def __init__(self) -> None:
        self.id = 1
        self.user_id = 1
        self.guest_id = None
        self.title = "x"
        self.ask_round = 0
        self.slots = {"locale": "zh-CN", "start_date": "2026-12-11"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


async def _no_llm(text, base, locale):  # noqa: ANN001, ANN202
    return None


async def _run(fsm: AgentFSM, payload: dict) -> list[dict]:
    return [ev async for ev in fsm.run(payload)]


def _ask_slots(events: list[dict]) -> list[str]:
    return [e["data"]["slot"] for e in events if e["event"] == "ask"]


# ---------------- 1. 问句必须是问句，不能是时间值 ----------------


@pytest.mark.parametrize("locale_file", ["zh-CN.ts", "en.ts", "vi-VN.ts", "th-TH.ts"])
def test_ask_start_time_is_a_question_not_a_value(locale_file: str) -> None:
    """`ask.start_time` 必须是问句（截图里显示成 `09:00` 就是这条挂了）。"""
    path = WEB_LOCALES / locale_file
    if not path.exists():
        pytest.skip(f"{locale_file} 不存在")
    src = path.read_text(encoding="utf-8")
    # 只取 ask 段里的 start_time（slot 段里也有一个 start_time，那是字段标签）
    ask_block = re.search(r"\n  ask:\s*\{", src)
    assert ask_block is not None, f"{locale_file}: 找不到 ask 段"
    tail = src[ask_block.start():]
    m = re.search(r"\bstart_time:\s*'([^']*)'", tail)
    assert m is not None, f"{locale_file}: ask 段缺 start_time 文案"
    text = m.group(1)
    assert not re.fullmatch(r"[\d:：\s]+", text), f"{locale_file}: ask.start_time 是时间值不是问句：{text!r}"
    assert "09:00" not in text, f"{locale_file}: ask.start_time 里写死了 09:00：{text!r}"


# ---------------- 2. 「同意」语义 ----------------


@pytest.mark.parametrize("text", [
    "是的", "好的", "可以", "行", "对", "嗯", "先用默认", "用默认", "就这样", "没有了", "不补充",
    "yes", "ok", "sure", "default",
    "vâng", "được", "ừ",
    "ใช่", "ได้", "โอเค",
])
def test_is_agreement_accepts_short_confirmation(text: str) -> None:
    """短句「是的/好的/先用默认」要被识别为同意，而不是"没听懂"。"""
    assert slot_policy.is_agreement(text) is True


@pytest.mark.parametrize("text", [
    "", "   ",
    "改成三天",                 # 改需求，不是同意
    "好的那第二天改成遇龙河",     # 长句里带「好的」，但是改需求
    "预算三百还有老人",
    "我想去阳朔玩两天",
])
def test_is_agreement_rejects_real_requests(text: str) -> None:
    """真需求不能被当成"同意"（否则会被静默套默认值）。"""
    assert slot_policy.is_agreement(text) is False


# ---------------- 3. 不再重复追问同一个附加项 ----------------


@pytest.mark.asyncio
async def test_agreement_advances_instead_of_repeating(monkeypatch) -> None:
    """用户答「是的」后必须前进到下一个问题，而不是把同一句再问一遍。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)

    for text in ["一个人，明天出发，想看山水", "桂林", "3天2晚"]:
        await _run(fsm, {"text": text})

    first = await _run(fsm, {"text": "是的"})
    first_slots = _ask_slots(first)
    assert first_slots, "答「是的」后应有下一个问题"
    assert "start_time" not in first_slots, "答「是的」后不该再问 start_time"
    assert "start_time" in fsm._assumed(), "「是的」应把 start_time 记入 assumed"


@pytest.mark.asyncio
async def test_agreement_loop_terminates_at_confirm_card(monkeypatch) -> None:
    """连续答「是的」必须收敛到确认卡，不能无限循环（截图里的死循环）。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)

    for text in ["一个人，明天出发，想看山水", "桂林", "3天2晚"]:
        await _run(fsm, {"text": text})

    seen: list[str] = []
    for _ in range(8):
        events = await _run(fsm, {"text": "是的"})
        slots = _ask_slots(events)
        if "confirm" in slots:
            break
        assert slots, "既没到确认卡也没提问，链路断了"
        seen.append(slots[0])
    else:
        pytest.fail(f"连续答「是的」未收敛，追问序列：{seen}")

    # 同一个附加项不该被问两遍
    assert len(seen) == len(set(seen)), f"附加项被重复追问：{seen}"


# ---------------- 4. 保留键不被 slots.model_dump() 冲掉 ----------------


def test_save_slots_preserves_reserved_keys() -> None:
    """`_save_slots` 必须保留 `_` 前缀的会话保留键（死循环的真正根因）。"""
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)
    fsm.conv.slots = {
        "locale": "zh-CN", "days": 1,
        "_confirmed": ["days"], "_assumed": ["start_time"],
        "_awaiting_ask": "budget_cny", "_ask_counts": {"start_time": 1},
        "_trip_decision": {"target": "阳朔"},
    }
    fsm._save_slots(SlotsIn(locale="zh-CN", days=3))

    raw = fsm.conv.slots
    assert raw["days"] == 3, "业务槽位应被更新"
    assert raw["_assumed"] == ["start_time"], "_assumed 被冲掉"
    assert raw["_confirmed"] == ["days"], "_confirmed 被冲掉"
    assert raw["_awaiting_ask"] == "budget_cny", "_awaiting_ask 被冲掉"
    assert raw["_ask_counts"] == {"start_time": 1}, "_ask_counts 被冲掉"
    assert raw["_trip_decision"] == {"target": "阳朔"}, "_trip_decision 被冲掉"


def test_reserved_keys_cover_all_underscore_state() -> None:
    """保留键清单必须覆盖代码里真正用到的所有 `_` 键（防新增键时漏加）。"""
    import inspect

    from app.agent import fsm as fsm_mod

    src = inspect.getsource(fsm_mod)
    used = set(re.findall(r'raw\[\s*"(_[a-z_]+)"\s*\]', src))
    used |= set(re.findall(r'raw\.get\(\s*"(_[a-z_]+)"', src))
    missing = used - set(AgentFSM._RESERVED_KEYS)
    assert not missing, f"这些保留键没进 _RESERVED_KEYS，会被 model_dump() 冲掉：{sorted(missing)}"


@pytest.mark.asyncio
async def test_assumed_accumulates_across_turns(monkeypatch) -> None:
    """连续两轮「是的」应累积两个 assumed，而不是后一个覆盖前一个。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)
    for text in ["一个人，明天出发，想看山水", "桂林", "3天2晚"]:
        await _run(fsm, {"text": text})

    await _run(fsm, {"text": "是的"})
    first = set(fsm._assumed())
    assert first, "第一轮「是的」应记入 assumed"

    await _run(fsm, {"text": "是的"})
    second = set(fsm._assumed())
    assert first <= second, f"assumed 被覆盖：{first} -> {second}"


# ---------------- 5. 附加项问够 2 次自动采用默认值 ----------------


@pytest.mark.asyncio
async def test_extra_slot_auto_assumed_after_two_asks(monkeypatch) -> None:
    """同一个附加项问到第 3 次时必须自动采用默认值，绝不无限追问。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    fsm = AgentFSM(None, _Conv(), anon=False, user_id=1)

    await _run(fsm, {"text": "一个人，明天出发，想看山水"})
    await _run(fsm, {"text": "桂林"})
    events = await _run(fsm, {"text": "3天2晚"})
    assert _ask_slots(events) == ["start_time"]

    # 连续用无法解析的输入回答同一个问题（模拟用户乱答）
    for _ in range(2):
        await _run(fsm, {"text": "嗯嗯嗯嗯嗯嗯嗯"})

    assert "start_time" in fsm._assumed(), "问够 2 次后应自动采用默认值"
    assert slot_policy.ASSUMED_EXTRA >= {"start_time", "destination", "lodging_area", "meal_pref"}


def test_assumed_extra_excludes_hard_required() -> None:
    """硬必填（origin/days/party）不接受「是的」，必须拿到真实值。"""
    assert "origin" not in slot_policy.ASSUMED_EXTRA
    assert slot_policy.ASSUMED_EXTRA == frozenset(slot_policy.ASKABLE_EXTRA) & slot_policy.ASSUMABLE
