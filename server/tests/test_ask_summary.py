"""阶段 6：ask.summary「已了解」回显的回归。

为什么要有这条链路：多轮追问时用户每轮都像从零开始，不知道系统记住了什么。
`_slot_summary` 生成摘要、`ask["summary"]` 下发、前端 `AskCard` 渲染成一行小字。
此前这条链是**死的**——后端发了、前端类型没字段、AskCard 没 props，字段被静默丢弃。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.fsm import AgentFSM  # noqa: E402
from app.schemas.slots import SlotsIn  # noqa: E402

ORIGIN = {"name": "桂林市中心", "name_zh": "桂林市中心", "lat": 25.274, "lng": 110.296, "poi_id": None}


class _Conv:
    def __init__(self, slots=None):
        self.id = 1
        self.user_id = None
        self.guest_id = "g"
        self.title = "x"
        self.ask_round = 0
        self.slots = slots or {"locale": "zh-CN"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


def _slots(**over) -> SlotsIn:
    base = dict(locale="zh-CN", days=2, origin=ORIGIN,
                party={"adults": 2, "elders": 0, "children": 0},
                start_date="2026-12-12", start_time="09:00")
    base.update(over)
    return SlotsIn(**base)


# ---------------- 摘要内容 ----------------


def test_summary_has_core_fields() -> None:
    """基础摘要含天数、同行人、出发地。"""
    s = AgentFSM._slot_summary(_slots(), [])
    assert s["days"] == 2
    assert s["party"]["adults"] == 2
    assert s["origin"] == "桂林市中心"


def test_summary_includes_destination() -> None:
    """多城字段必须回显——否则答完城市后下一轮看不到"已经知道城市了"。"""
    s = AgentFSM._slot_summary(_slots(destination=["桂林市"], max_cities=1), [])
    assert s["destination"] == ["桂林市"]


def test_summary_includes_lodging_and_meal() -> None:
    """住宿区域与用餐偏好也要回显。"""
    s = AgentFSM._slot_summary(
        _slots(lodging_area="阳朔县", meal_pref=["local"]), []
    )
    assert s["lodging_area"] == "阳朔县"
    assert s["meal_pref"] == ["local"]


def test_summary_includes_start_time() -> None:
    """出发时间回显。"""
    s = AgentFSM._slot_summary(_slots(start_time="08:00"), [])
    assert s["start_time"] == "08:00"


def test_summary_marks_assumed() -> None:
    """assumed 字段要单独列出，前端据此加「（默认）」。"""
    s = AgentFSM._slot_summary(_slots(), ["budget_cny"])
    assert s["assumed"] == ["budget_cny"]


def test_summary_omits_empty_fields() -> None:
    """空值不放进去：否则前端会渲染出「预算：None」这类噪声。"""
    s = AgentFSM._slot_summary(
        _slots(destination=[], lodging_area=None, meal_pref=[], budget_cny=None), []
    )
    assert "destination" not in s
    assert "lodging_area" not in s
    assert "meal_pref" not in s
    assert "budget_cny" not in s


# ---------------- 事件里真的带上了 ----------------


@pytest.mark.asyncio
async def test_ask_event_carries_summary(monkeypatch) -> None:
    """追问事件要带 summary（否则前端拿不到，等于死字段）。"""
    async def _no_llm(text, base, locale):  # noqa: ANN001
        return None

    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv({
        "locale": "zh-CN", "days": 2, "origin": ORIGIN,
        "party": {"adults": 2, "elders": 0, "children": 0},
        "destination": ["桂林市"],
        "_confirmed": ["origin", "days", "party", "destination"],
    })
    fsm = AgentFSM(None, conv, anon=False, user_id=1)
    events = [ev async for ev in fsm.run({"text": "就这些", "locale": "zh-CN"})]
    asks = [e for e in events if e["event"] == "ask"]
    assert asks, "应继续追问"
    assert "summary" in asks[0]["data"], "ask 事件必须带 summary"
    summary = asks[0]["data"]["summary"]
    assert summary["days"] == 2
    assert summary["destination"] == ["桂林市"]


# ---------------- 前端接线（静态断言，前端无测试框架） ----------------


def test_frontend_receives_summary() -> None:
    """前端类型与适配层必须接收 summary，否则字段被静默丢弃。

    2026-12-20 代码分类重构：`api/types.ts` 已拆成 `api/types/` 目录
    （按领域分文件），所以这里读整个目录的拼接文本。
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[2] / "web" / "src"
    types_dir = root / "api" / "types"
    types_ts = "\n".join(
        p.read_text(encoding="utf-8") for p in sorted(types_dir.glob("*.ts"))
    )
    adapters_ts = (root / "api" / "adapters.ts").read_text(encoding="utf-8")
    ask_card = (root / "components" / "AskCard.vue").read_text(encoding="utf-8")
    chat_window = (root / "components" / "ChatWindow.vue").read_text(encoding="utf-8")

    assert "AskSummary" in types_ts, "types.ts 缺 AskSummary 类型"
    assert "summary?: AskSummary" in types_ts, "ChatMessage.ask 缺 summary 字段"
    assert "out.summary = a.summary" in adapters_ts, "adapters 未透传 summary"
    assert "summaryLine" in ask_card, "AskCard 未渲染摘要"
    assert ':summary="m.ask.summary"' in chat_window, "ChatWindow 未把 summary 传给 AskCard"
