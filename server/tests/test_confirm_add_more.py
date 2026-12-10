"""确认卡「还要补充」链路（语义归一提示词 任务 #10 补充件）。

修复的三个实测缺陷：
1. 点「还要补充」按钮后无任何引导文案（前端 await:add_more 无渲染）→ 看起来卡死；
2. 补充文本「我还想去芦笛景区」被当普通文本抽取 → must_visit 全库无写入点
   → 什么都没落 → 原卡原样重弹（死循环感）；
3. 补充意图存在但点位没认出 → 静默重弹同一张卡，没有任何解释。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")


from app.agent import fsm as fsm_mod  # noqa: E402
from app.agent.fsm import AgentFSM, _find_supplement_pois  # noqa: E402


class _Q:
    def __init__(self, pois: list) -> None:
        self._pois = pois

    def filter(self, *a, **k):  # noqa: ANN002, ANN003
        return self

    def all(self):
        return self._pois


class _DB:
    def __init__(self, pois: list) -> None:
        self._pois = pois

    def query(self, _m):
        return _Q(self._pois)


def _poi(pid: int, name: str) -> types.SimpleNamespace:
    return types.SimpleNamespace(id=pid, name_zh=name, category="scenic", status="active")


# ---------------- 1. 点位识别 ----------------


def test_supplement_tokens_match_ledger_names() -> None:
    """「我还想去芦笛景区。」→ 剥意愿词/标点/通用后缀后命中台账全名。"""
    pois = [_poi(7, "桂林市芦笛景区"), _poi(8, "桂林市芦笛岩")]
    hits = _find_supplement_pois(_DB(pois), "我还想去芦笛景区。", ["桂林市"])
    assert [h[0] for h in hits] == [7], f"应命中芦笛景区 id=7，实际 {hits}"


def test_supplement_generic_suffix_never_matches_everything() -> None:
    """「想去景区」这类通用地名不能把全库都锁成必去。"""
    pois = [_poi(i, f"桂林市某某{i}景区") for i in range(3)]
    assert _find_supplement_pois(_DB(pois), "还想加几个景区", ["桂林市"]) == []


def test_supplement_none_db_returns_empty() -> None:
    assert _find_supplement_pois(None, "我还想去芦笛景区", None) == []


# ---------------- 2. 按钮分支：引导话术 + 切换 add_more ----------------


class _Conv:
    def __init__(self, slots: dict) -> None:
        self.id = 1
        self.user_id = None
        self.guest_id = "g"
        self.title = "x"
        self.ask_round = 0
        self.slots = slots
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


_COMPLETE = {
    "locale": "zh-CN", "destination": ["桂林市"], "days": 3,
    "party": {"adults": 1, "elders": 0, "children": 0},
    "origin": {"name": "象山酒店", "name_zh": "象山酒店", "lat": 25.24, "lng": 110.28, "poi_id": None},
    "start_date": "2026-12-12", "start_time": "10:00",
    "lodging_area": "桂林市区", "meal_pref": ["light"],
    "_confirmed": ["destination", "origin", "days", "party", "start_date",
                   "start_time", "lodging_area", "meal_pref"],
    "_awaiting_ask": "confirm",
}


def test_add_more_button_gives_guidance_and_switches_await() -> None:
    conv = _Conv(dict(_COMPLETE))
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = asyncio.run(_collect(fsm._apply_choice_and_continue(
        {"slot": "confirm", "value": {"__add_more__": True}})))
    texts = [e["data"].get("text") for e in events if e["event"] == "explain_delta"]
    assert any("补充" in t and "生成" in t for t in texts), f"应给引导话术，实际 {texts}"
    assert conv.slots.get("_awaiting_ask") == "add_more", "必须切换到 add_more 等待态"


# ---------------- 3. 补充文本 → must_visit + 更新后的卡（不原样重弹） ----------------


def test_supplement_text_locks_must_visit(monkeypatch) -> None:
    conv = _Conv(dict(_COMPLETE, _awaiting_ask="add_more"))
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    monkeypatch.setattr(fsm_mod, "_find_supplement_pois", lambda db, t, cities: [(42, "芦笛景区")])

    async def no_solve(self, force=False):  # noqa: ANN001
        # 与真实 _confirm_or_add 一致：出卡时持久化等待项
        self._save_awaiting_ask("confirm")
        yield self._ev("slots", {"slots": conv.slots, "missing": [], "assumed": []})
        yield self._ev("ask", self._confirm_ask_payload())

    monkeypatch.setattr(AgentFSM, "_continue_after_slots", no_solve)
    events = asyncio.run(_collect(fsm.run({"text": "我还想去芦笛景区"})))

    assert conv.slots.get("must_visit") == [42], "补充的景点必须锁进 must_visit"
    assert "must_visit" in (conv.slots.get("_confirmed") or [])
    echoes = [e["data"].get("text") for e in events if e["event"] == "explain_delta"]
    assert any("芦笛景区" in t for t in echoes), f"应回显加入结果，实际 {echoes}"
    assert any(e["event"] == "ask" and e["data"].get("slot") == "confirm" for e in events), \
        "补充后应重出确认卡（内容已更新）"
    assert conv.slots.get("_awaiting_ask") == "confirm"


def test_supplement_intent_without_match_gets_guidance_not_repop(monkeypatch) -> None:
    """有补充意图但点位没认出 → 引导话术，不静默重弹原卡。"""
    conv = _Conv(dict(_COMPLETE, _awaiting_ask="add_more"))
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    monkeypatch.setattr(fsm_mod, "_find_supplement_pois", lambda db, t, cities: [])

    repop = {"called": False}

    async def guard(self, force=False):  # noqa: ANN001
        repop["called"] = True
        return
        yield  # pragma: no cover

    monkeypatch.setattr(AgentFSM, "_continue_after_slots", guard)
    events = asyncio.run(_collect(fsm.run({"text": "我还想去那个特别美的山"})))

    assert not repop["called"], "没认出点位时不得重出确认卡"
    assert conv.slots.get("must_visit") in ([], None)
    texts = [e["data"].get("text") for e in events if e["event"] == "explain_delta"]
    assert any("没认出" in t for t in texts), f"应给引导，实际 {texts}"


def test_generate_still_works_from_add_more_state(monkeypatch) -> None:
    """补充态下「就按这个生成」→ 确认生成，不落 must_visit。"""
    conv = _Conv(dict(_COMPLETE, _awaiting_ask="add_more"))
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    forced = {"value": None}

    async def fake(self, force=False):  # noqa: ANN001
        forced["value"] = force
        return
        yield  # pragma: no cover

    monkeypatch.setattr(AgentFSM, "_continue_after_slots", fake)
    events = asyncio.run(_collect(fsm.run({"text": "就按这个生成"})))
    assert forced["value"] is True, "补充态下确认生成必须 force"
    assert not any(e["event"] == "explain_delta" for e in events)


async def _collect(agen):
    return [e async for e in agen]


def test_supplement_text_json_safe() -> None:
    """补充回显含中文顿号与括号，能被 json 序列化（SSE 管道前提）。"""
    ok = fsm_mod.templates.render("confirm.supplement.ok", "zh-CN", names="芦笛景区、七星景区")
    assert "芦笛景区" in ok
    json.dumps(ok)
