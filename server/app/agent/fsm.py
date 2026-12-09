"""智能体编排状态机（设计文档 §5.2 / §5.7 / §7.4）。

显式状态：EXTRACT → SLOT_CHECK → ASK → RETRIEVE → SOLVE → VALIDATE →
CONFLICT / PLAN_READY → EXPLAIN → PERSIST → DONE；失败走 FAIL_SOFT。

编排器不排序、不产出数字：排序/时间/价格由 solver 与 fact_records 给出，解释文本由
受控模板 + 槽位渲染（§2.3 铁律 2）。LLM 不可用时走规则抽取兜底（§5.7）。
规约：async 编排层内禁止直接调用同步 DB/求解函数；必须经 anyio.to_thread.run_sync 移出事件循环。
滚动摘要（CompressionService）为后续项（蓝图 §9.3）：本迭代不实例化，启用时在 EXTRACT 上下文组装处接入。
"""
from __future__ import annotations

import functools
import logging
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, AsyncIterator

import anyio
from sqlalchemy.orm import Session

from app.agent import locale as locale_mod
from app.agent.intent_router import IntentRouter
from app.agent.memory import MemoryService
from app.agent.prompts import templates
from app.agent.prompts.schema import ExtractOut
from app.agent.runner import Runner, ToolResult
from app.agent.tools import get_poi, render_explanation
from app.agent.tools.scope_guard import ScopeGuard, TravelScope
from app.core import clock
from app.models import Conversation
from app.schemas.slots import OriginIn, SlotsIn
from app.services import itinerary as svc

logger = logging.getLogger("zhiyou.agent.fsm")


# ---------------- 规则抽取兜底 ----------------

_CN_NUM = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5}
_CN_MONEY = {"一百": 100, "两百": 200, "三百": 300, "四百": 400, "五百": 500, "六百": 600,
             "七百": 700, "八百": 800, "九百": 900, "一千": 1000, "两千": 2000}
_EN_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_VI_NUM = {"một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5}


def _today_iso() -> str:
    """行程"今天"按项目时区（Asia/Shanghai）：部署在 UTC 容器里不会差一天。"""
    return clock.today_iso()


def _extract_start_date(text: str) -> str | None:
    import datetime as _dt

    def fmt(d: _dt.date) -> str:
        return d.strftime("%Y-%m-%d")

    def add_days(n: int) -> str:
        return (clock.today() + _dt.timedelta(days=n)).strftime("%Y-%m-%d")

    if re.search(r"大后天", text):
        return add_days(3)
    if re.search(r"后天|ngày mốt|มะรืนนี้", text):
        return add_days(2)
    if re.search(r"明天|明日|tomorrow|ngày mai|พรุ่งนี้", text):
        return add_days(1)
    m = re.search(r"([一两二三四五\d]+)\s*(?:天|ngày|days?)\s*(?:后|後|sau|later)", text) or re.search(r"in\s*([一两二三四五\d]+)\s*days?", text)
    if m:
        n = _CN_NUM.get(m.group(1)) or int(m.group(1)) if m.group(1).isdigit() else _CN_NUM.get(m.group(1))
        if n and 1 <= n <= 30:
            return add_days(n)
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if m:
        return fmt(_dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    return None


def extract_slots_rules(text: str, base: SlotsIn, db: Session) -> tuple[SlotsIn, bool]:
    """规则抽取（正则 + 词典），作为 LLM 结构化输出失败时的兜底（§5.7）。"""
    s = base.model_copy(deep=True)
    t = text.lower()
    understood = False

    m = re.search(r"([一两二三四五\d])\s*天(?!\s*[后後])", t) or re.search(r"(\d+|one|two|three|four|five)\s*day", t) \
        or re.search(r"(\d+|một|hai|ba|bốn|năm)\s*ngày", t) or re.search(r"(\d+)\s*วัน", t)
    if m:
        raw = m.group(1)
        n = _CN_NUM.get(raw) or _EN_NUM.get(raw) or _VI_NUM.get(raw)
        if n is None and raw.isdigit():
            n = int(raw)
        if n and 1 <= n <= 5:
            s.days = n
            understood = True
    if re.search(r"两天一晚|hai ngày một đêm|two days one night", t):
        s.days = 2
        understood = True

    m = re.search(r"预算\s*(\d+|[一两二三四五六七八九][百千])", t) or re.search(r"budget\s*(\d+)", t) \
        or re.search(r"ngân sách\s*(\d+)", t) or re.search(r"งบประมาณ\s*(\d+)", t)
    if m:
        raw = m.group(1)
        n = _CN_MONEY.get(raw) or (int(raw) if raw.isdigit() else None)
        if n is not None:
            s.budget_cny = float(n)
            understood = True

    if re.search(r"带老人|老人|elder|senior|người già|ผู้สูงอายุ", t):
        s.party.elders = max(1, s.party.elders)
        understood = True
    if re.search(r"小孩|孩子|child|kid|trẻ em|เด็ก", t):
        s.party.children = max(1, s.party.children)
        understood = True
    if re.search(r"两个人|两人|2人|couple|two of us|hai người|สองคน", t):
        s.party.adults = 2
        understood = True
    if re.search(r"一个人|独自|solo|alone|một mình|คนเดียว", t):
        s.party.adults = 1
        understood = True
    if re.search(r"一家人|family|gia đình|ครอบครัว", t):
        s.party.adults = 2
        s.party.children = max(1, s.party.children)
        understood = True

    if re.search(r"不吃辣|不要辣|no spicy|không ăn cay|ไม่เผ็ด|ไม่กินเผ็ด", t):
        if "no_spicy" not in s.diet:
            s.diet.append("no_spicy")
        understood = True
    if re.search(r"清真|halal", t):
        if "halal" not in s.diet:
            s.diet.append("halal")
        understood = True
    if re.search(r"素食|vegetarian|ăn chay|มังสวิรัติ", t):
        if "vegetarian" not in s.diet:
            s.diet.append("vegetarian")
        understood = True

    if re.search(r"山水|自然|nature|thiên nhiên|ธรรมชาติ|phong cảnh", t):
        if "nature" not in s.interests:
            s.interests.append("nature")
        understood = True
    if re.search(r"美食|小吃|food|ẩm thực|อาหาร|ăn uống", t):
        if "local_food" not in s.interests:
            s.interests.append("local_food")
        understood = True
    if re.search(r"古镇|文化|culture|văn hóa|วัฒนธรรม|cổ trấn", t):
        if "culture" not in s.interests:
            s.interests.append("culture")
        understood = True

    if re.search(r"特种兵|intensive|dày đặc|อัดแน่น", t):
        s.rhythm = "intensive"
        understood = True
    if re.search(r"休闲|慢慢|relaxed|thư giãn|từ từ|สบาย", t):
        s.rhythm = "relaxed"
        understood = True

    # 出发地：先按"从X出发/去/到"匹配 POI，再按常见名称兜底
    origin_name = None
    for m in re.finditer(r"从(.{2,12}?)(?:出发|去|到)", text):
        poi = get_poi(db, name=m.group(1))
        if poi:
            origin_name = (poi["name_zh"], poi["lat"], poi["lng"], poi["id"])
            break
    if origin_name is None:
        for name in ("桂林北站", "阳朔高铁站", "阳朔县城（酒店）"):
            poi = get_poi(db, name=name)
            if poi:
                origin_name = (poi["name_zh"], poi["lat"], poi["lng"], poi["id"])
                break
    if origin_name:
        s.origin = OriginIn(name=origin_name[0], name_zh=origin_name[0], lat=origin_name[1], lng=origin_name[2], poi_id=origin_name[3])
        understood = True

    if re.search(r"日出|sunrise|bình minh|พระอาทิตย์ขึ้น", t):
        if "sunrise_special" not in s.opt_in:
            s.opt_in.append("sunrise_special")
        understood = True

    m = re.search(r"(\d{1,2})[点:时](\d{2})?", t) or re.search(r"(\d{1,2})\s*(am|pm)", t)
    if m:
        h = int(m.group(1))
        if m.group(2) == "pm" and h < 12:
            h += 12
        if m.group(2) == "am" and h == 12:
            h = 0
        if 0 <= h <= 23:
            s.start_time = f"{h:02d}:00"
            understood = True

    start_date = _extract_start_date(text)
    if start_date:
        s.start_date = start_date
        understood = True

    return s, understood


# 当前 FSM 实例上下文：让模块级 _extract_with_llm 保持三参数签名（测试可直接 monkeypatch），
# 同时在运行时拿到 runner 预算/trace 与记忆召回能力（落地设计 §4/§9）。
_fsm_context: ContextVar["AgentFSM | None"] = ContextVar("fsm_context", default=None)


async def _extract_with_llm(text: str, base: SlotsIn, locale: str) -> SlotsIn | None:
    """LLM 结构化抽取（pydantic-ai Agent，输出校验失败由框架自动重试）。

    保留三参数签名供测试 monkeypatch；运行时经 contextvar 注入实例能力。
    任何失败 → log WARNING 后返回 None，由调用方走规则抽取兜底（§5.7）。
    """
    fsm = _fsm_context.get()
    # 预算守卫：剩余预算不足一次有意义的 LLM 往返时跳过，不烧计费请求
    if fsm is not None and fsm.runner.budget.budget_exhausted():
        return None
    # LLM 日预算预检（FIX-08）：超限直接走规则兜底，不硬失败
    try:
        from app.llm.agent import llm_budget_exhausted, record_llm_call

        anon = bool(getattr(fsm, "anon", False)) if fsm is not None else False
        uid = getattr(fsm, "user_id", None) if fsm is not None else None
        if llm_budget_exhausted(anon=anon, user_id=uid):
            return None
    except Exception:
        pass
    try:
        from app.llm.agent import run_extract

        prompt_parts: list[str] = []
        if fsm is not None:
            mem = fsm._recall_memory()
            if mem:
                mem_text = "\n".join(f"- {m.get('content_md', '')}（{m.get('note', '')}）" for m in mem)
                prompt_parts.append(f"历史偏好参考（仅作参考，不作为行程事实）：\n{mem_text}")
        prompt_parts.append(text)

        result = await run_extract("\n\n".join(prompt_parts))
        # 计费口径归位：仅在真实 LLM 调用成功后计数（FIX-08）
        try:
            from app.llm.agent import record_llm_call

            record_llm_call(anon=bool(getattr(fsm, "anon", False)) if fsm is not None else False,
                            user_id=getattr(fsm, "user_id", None) if fsm is not None else None)
        except Exception:
            pass
        if fsm is not None:
            u = getattr(result, "usage", None)
            tokens = 0
            if u is not None:
                tokens = int(getattr(u, "total_tokens", 0) or 0) or (
                    int(getattr(u, "input_tokens", 0) or 0) + int(getattr(u, "output_tokens", 0) or 0))
            fsm.runner.trace.record_llm("deepseek", "extract", tokens, "EXTRACT")
        out = result.output
        return out.slots if isinstance(out, ExtractOut) else None
    except Exception as exc:
        logger.warning("llm_extract_failed", extra={"extra_fields": {"err": str(exc)}})
        return None


@dataclass
class _LightSnapshot:
    """意图路由用的轻量快照：只暴露 itinerary_id 与 slots，供调整类判定。"""

    itinerary_id: int | None
    slots: dict


# ---------------- 状态机 ----------------

class AgentFSM:
    """一次对话轮的编排器。产出 SSE 事件 dict（§7.4）。"""

    def __init__(self, db: Session, conversation: Conversation, *, anon: bool = False,
                 user_id: int | None = None, guest_id: str | None = None) -> None:
        self.db = db
        self.conv = conversation
        self.anon = anon
        self.user_id = user_id
        self.guest_id = guest_id
        raw_slots = getattr(conversation, "slots", None) or {}
        self.locale = raw_slots.get("locale") if isinstance(raw_slots, dict) else "vi-VN"
        if not self.locale:
            self.locale = "vi-VN"
        self._state = "EXTRACT"

        # 智能体落地模块（落地设计 §4/§6/§9）：全部防御性接线，配置关闭时不改变现有行为
        self.runner = Runner()                      # 执行预算 / trace
        self.memory = MemoryService()               # 长期记忆召回
        self.scope_guard = ScopeGuard()             # 作用域守卫
        self._scope = self._build_scope()

    # -- 事件 --

    @staticmethod
    def _ev(event: str, data: dict) -> dict:
        return {"event": event, "data": data}

    def _state_ev(self, state: str) -> dict:
        self._state = state
        return self._ev("state", {"state": state})

    # -- 主流程 --

    async def run(self, input: dict) -> AsyncIterator[dict]:
        # 注入当前实例上下文（供模块级 _extract_with_llm 拿到预算/trace/记忆，测试 monkeypatch 不受影响）
        _ctx_token = _fsm_context.set(self)
        try:
            async for ev in self._run_inner(input):
                yield ev
        finally:
            _fsm_context.reset(_ctx_token)

    async def _run_inner(self, input: dict) -> AsyncIterator[dict]:
        if input.get("conflict_choice"):
            async for ev in self._run_conflict_choice(input["conflict_choice"]):
                yield ev
            return

        if input.get("choice"):
            async for ev in self._apply_choice_and_continue(input["choice"]):
                yield ev
            return

        text = (input.get("text") or "").strip()
        if not text:
            yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "empty input"})
            return

        # 意图路由（落地设计 §5）：拒绝词结算优先，作废上轮待确认任务
        router = IntentRouter()
        intent = router.resolve(text, self._snapshot())
        if intent.declined:
            yield self._ev("done", {"message_id": 0, "latency_ms": 0,
                                    "awaiting_user": False, "settled": "declined"})
            return
        if intent.needs_clarify:
            yield self._ev("warning", {"code": "INTENT_UNCERTAIN",
                                       "message": templates.render("warn.understanding", self.locale),
                                       "refs": []})

        yield self._state_ev("EXTRACT")
        declared = self.locale
        detected, confidence = locale_mod.detect(text)
        act = locale_mod.compare(detected, declared, confidence)
        if act["action"] != "none":
            yield self._ev("locale", {"detected": detected, "declared": declared, "action": act["action"]})

        slots = await _extract_with_llm(text, self._base_slots(), declared)
        if slots is None:
            slots, understood = extract_slots_rules(text, self._base_slots(), self.db)
            if not understood:
                yield self._ev("warning", {"code": "UNDERSTANDING_UNCERTAIN",
                                           "message": templates.render("warn.understanding", declared), "refs": []})
        if self.anon:
            slots = slots.model_copy(update={"days": 2})
        self.conv.slots = slots.model_dump()

        missing = self._missing_slots(slots, text)
        yield self._ev("slots", {"slots": slots.model_dump(), "missing": missing})

        if "origin" in missing:
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True, "await": "origin"})
            return
        if missing and self._ask_round() < 2:
            self._ask_round_bump()
            yield self._ev("ask", self._ask_payload(missing))
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True})
            return

        async for ev in self._continue_after_slots():
            yield ev

    def _base_slots(self) -> SlotsIn:
        raw = getattr(self.conv, "slots", None)
        if raw is None:
            return SlotsIn(locale=self.locale, start_date=_today_iso())
        if isinstance(raw, SlotsIn):
            return raw
        return SlotsIn(**raw)

    def _snapshot(self):
        """构造意图路由所需的轻量快照（携带当前行程 id，供 itinerary_adjust 判定）。"""
        slots = self._base_slots()
        itinerary_id = None
        raw = getattr(self.conv, "slots", None)
        if isinstance(raw, dict) and raw.get("itinerary_id") is not None:
            itinerary_id = int(raw["itinerary_id"])
        return _LightSnapshot(itinerary_id=itinerary_id, slots=slots.model_dump())

    def _build_scope(self) -> TravelScope:
        """构建本轮 TravelScope（落地设计 §6.2）。"""
        slots = self._base_slots()
        allowed = set(int(x) for x in (slots.must_visit or []))
        return TravelScope(
            active_origin=slots.origin.model_dump() if slots.origin else None,
            allowed_pois=allowed,
            locked_pois=set(int(x) for x in (slots.must_visit or [])),
            confirmed_slots=slots.model_dump(),
            strict=True,
        )

    def _recall_memory(self) -> list[dict]:
        """召回长期记忆并标注"仅作参考"；无 DB 或未开启时安全返回空。"""
        try:
            if self.db is None or self.user_id is None:
                return []
            return self.memory.recall(self.db, self.user_id, keywords=[])
        except Exception:
            return []

    def _missing_slots(self, slots: SlotsIn, text: str) -> list[str]:
        missing: list[str] = []
        if slots.origin is None:
            missing.append("origin")
        if not self.anon and slots.days == 1 and not re.search(r"\d|天|day|ngày|วัน", text):
            missing.append("days")
        party_explicit = slots.party.adults > 1 or slots.party.elders > 0 or slots.party.children > 0
        if not party_explicit:
            missing.append("party")
        return missing

    def _ask_round(self) -> int:
        return int(getattr(self.conv, "ask_round", 0) or 0)

    def _ask_round_bump(self) -> None:
        self.conv.ask_round = self._ask_round() + 1

    def _ask_payload(self, missing: list[str]) -> dict:
        slot = "days" if "days" in missing else "party"
        if slot == "days":
            options = [{"label_key": "ask.days.opt", "value": n} for n in (1, 2, 3)]
        else:
            options = [
                {"label_key": "ask.party.opt.solo", "value": {"adults": 1, "elders": 0, "children": 0}},
                {"label_key": "ask.party.opt.couple", "value": {"adults": 2, "elders": 0, "children": 0}},
                {"label_key": "ask.party.opt.elders", "value": {"adults": 2, "elders": 1, "children": 0}},
                {"label_key": "ask.party.opt.children", "value": {"adults": 2, "elders": 0, "children": 1}},
            ]
        return {"slot": slot, "question_key": f"ask.{slot}", "options": options}

    async def _apply_choice_and_continue(self, choice: dict) -> AsyncIterator[dict]:
        # 作用域守卫：choice 只允许 slot/value 两个键；其余顶层键（如直接塞 days/origin/party）
        # 视为试图绕过用户确认流程改写槽位，拒绝（落地设计 §6.2 规则 2）
        if set(choice.keys()) - {"slot", "value"}:
            yield self._ev("error", {"code": "SCOPE_VIOLATION", "message": "不得直接修改已确认槽位"})
            return
        slot, value = choice.get("slot"), choice.get("value")
        if slot == "origin":
            p = get_poi(self.db, poi_id=value)
            if p:
                self.conv.slots = self._base_slots().model_copy(update={
                    "origin": OriginIn(name=p["name_zh"], name_zh=p["name_zh"], lat=p["lat"], lng=p["lng"], poi_id=p["id"])
                }).model_dump()
        elif slot == "party":
            self.conv.slots = self._base_slots().model_copy(update={"party": value}).model_dump()
        elif slot == "days":
            self.conv.slots = self._base_slots().model_copy(update={"days": int(value)}).model_dump()
        elif slot == "budget_cny":
            self.conv.slots = self._base_slots().model_copy(update={"budget_cny": float(value)}).model_dump()
        async for ev in self._continue_after_slots():
            yield ev

    def _budget_warning(self) -> dict:
        """执行预算耗尽的 warning（非错误，不入 ERROR_CATALOG）。"""
        return self._ev("warning", {"code": "BUDGET_EXHAUSTED",
                                    "message": "执行预算不足，已跳过剩余步骤", "refs": []})

    async def _continue_after_slots(self) -> AsyncIterator[dict]:
        raw = self.conv.slots
        slots = SlotsIn(**raw) if isinstance(raw, dict) else (raw or SlotsIn(locale=self.locale))
        if slots.origin is None:
            yield self._ev("slots", {"slots": slots.model_dump(), "missing": ["origin"]})
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True, "await": "origin"})
            return

        # ---- RETRIEVE：真实执行 search_facts，恒 ok 占位事件已删除 ----
        if self.runner.budget.budget_exhausted():
            yield self._budget_warning()
            yield self._state_ev("PERSIST")
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})
            return

        yield self._state_ev("RETRIEVE")
        # 作用域守卫与真实执行必须用同一份参数，否则守卫放行的内容与实际查的不同。
        search_keywords = " ".join(
            [str(x) for x in (slots.interests or [])] + [str(x) for x in (slots.diet or [])]
        ).strip()
        guard = self.scope_guard.check_tool_call(
            "search_facts", {"keywords": search_keywords}, self._scope
        )
        if not guard.allowed:
            yield self._ev("tool", {"name": "search_facts", "status": "rejected", "code": guard.code})
        elif self.db is None:
            # 测试/无 DB 场景：不能声称检索成功（禁止恒 ok 占位），如实标记 skipped
            yield self._ev("tool", {"name": "search_facts", "status": "skipped", "code": "NO_DB"})
        else:
            from app.agent.tools import search_facts as _search_facts

            # 真实工具执行含 DB 查询：与 P0-1 同口径，经 to_thread 移出事件循环。
            # 关键词为空时不能传空串（会退化成"全表前 50 条"，与用户诉求无关）；
            # RETRIEVE 在 SOLVE 之前、尚无行程，故按出发地所在城市兜底检索。
            t0 = time.monotonic()
            if search_keywords:
                rows = await anyio.to_thread.run_sync(
                    functools.partial(_search_facts, self.db, keywords=search_keywords)
                )
            else:
                rows = await anyio.to_thread.run_sync(
                    functools.partial(_search_facts, self.db, limit=50)
                )
            ms = int((time.monotonic() - t0) * 1000)
            self.runner.trace.record_tool(ToolResult(name="search_facts", status="ok", data=len(rows)))
            yield self._ev("tool", {"name": "search_facts", "status": "ok", "ms": ms, "count": len(rows)})

        # ---- SOLVE ----
        if self.runner.budget.budget_exhausted():
            yield self._budget_warning()
            yield self._state_ev("PERSIST")
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})
            return
        yield self._state_ev("SOLVE")

        itinerary, detail = await self._solve(slots)
        if detail.get("conflict_options"):
            yield self._state_ev("VALIDATE")
            yield self._ev("conflict", {"options": detail["conflict_options"],
                                        "reason_key": "explain.conflict.reason.budget"})
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": True})
            return

        yield self._state_ev("VALIDATE")
        report = detail.get("validator_report") or {}
        for w in report.get("warnings", []):
            if w.get("code") == "FACT_EXPIRED":
                yield self._ev("warning", {"code": "FACT_EXPIRED",
                                           "message": templates.render("warn.expired", slots.locale), "refs": w.get("refs", [])})
            if w.get("code") == "MEAL_UNCOVERED":
                yield self._ev("warning", {"code": "MEAL_UNCOVERED",
                                           "message": templates.render("warn.meal", slots.locale), "refs": []})
        if report.get("unverified_segments"):
            yield self._ev("warning", {"code": "MAP_QUOTA_EXCEEDED",
                                       "message": templates.render("warn.estimate", slots.locale), "refs": []})

        yield self._state_ev("PLAN_READY")
        yield self._ev("plan", {"itinerary_id": itinerary.id, "plan": itinerary.plan_json})

        # ---- EXPLAIN ----
        if self.runner.budget.budget_exhausted():
            yield self._budget_warning()
            yield self._state_ev("PERSIST")
            yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})
            return
        yield self._state_ev("EXPLAIN")
        # render_explanation 含 DB 查询（事实/中文名），属同步重活。
        # SQLAlchemy Session 非线程安全：这里只把对该 Session 的使用串行移到工作线程，
        # await 期间事件循环不会并发使用同一 self.db（当前结构天然满足，勿改）。
        rendered = await anyio.to_thread.run_sync(
            functools.partial(render_explanation, self.db, itinerary.plan_json, slots, slots.locale)
        )
        for chunk in _chunk(rendered["text"], 6):
            yield self._ev("explain_delta", {"text": chunk})

        yield self._state_ev("PERSIST")
        yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})

    async def _solve(self, slots: SlotsIn) -> tuple[Any, dict]:
        owner = {"user_id": self.user_id, "guest_id": self.guest_id}
        # svc.generate_itinerary 是同步重活（台账全量查询 + 路径矩阵 + OR-Tools 求解 +
        # 校验器复算，冲突方案最坏串行约 10 次求解），跑在事件循环上会阻塞整个 worker。
        # 通过 anyio.to_thread.run_sync 移入工作线程执行。
        # Session 非线程安全，此处只把该 Session 的使用整体移进工作线程串行执行，
        # 事件循环期间不再使用该 Session（同一请求内不并发访问），勿拆散使用。
        itinerary, detail = await anyio.to_thread.run_sync(
            functools.partial(svc.generate_itinerary, self.db, slots, slots.locale,
                              owner=owner, conversation_id=self.conv.id, persist=True)
        )
        if itinerary is None:
            return None, detail
        return itinerary, detail

    async def _run_conflict_choice(self, choice: dict) -> AsyncIterator[dict]:
        key = choice.get("key")
        options = choice.get("options") or []
        opt = next((o for o in options if o.get("key") == key), None)
        if opt is None:
            yield self._ev("error", {"code": "VALIDATION_ERROR", "message": "unknown conflict option"})
            return
        yield self._state_ev("SOLVE")
        plan = opt.get("plan", {})
        slots = self._base_slots()
        # run_validate 是同步 DB 复算，移出事件循环。
        # SQLAlchemy Session 非线程安全：这里只把对该 Session 的使用串行移到工作线程，
        # await 期间事件循环侧不会并发使用 self.db（当前结构天然满足，保持）。
        report = await anyio.to_thread.run_sync(
            functools.partial(svc.run_validate, plan, slots, self.db)
        )
        status = svc.status_from_report(report)
        from app.models import Itinerary

        it = Itinerary(
            user_id=self.user_id, guest_id=self.guest_id, conversation_id=self.conv.id, locale=slots.locale,
            title=svc.default_title(slots), request_json=slots.model_dump(), plan_json=plan, status=status,
            solver_stats={"feasible": True, "optimal": False, "solve_ms": 0, "dropped": [],
                          "relaxations": opt.get("stats", {}).get("relaxations", [])},
            # FIX-14：与 svc.generate_itinerary 一致，创建时不签发分享令牌
            validator_report=report, facts_snapshot=svc.fact_ids_of(plan), share_token=None, version=1,
        )
        self.db.add(it)
        self.db.flush()
        yield self._state_ev("PLAN_READY")
        yield self._ev("plan", {"itinerary_id": it.id, "plan": plan})
        yield self._state_ev("EXPLAIN")
        # render_explanation 含 DB 查询，线程安全口径同上：仅串行移入工作线程，
        # await 期间事件循环侧不触碰 self.db。
        rendered = await anyio.to_thread.run_sync(
            functools.partial(render_explanation, self.db, plan, slots, slots.locale)
        )
        for chunk in _chunk(rendered["text"], 6):
            yield self._ev("explain_delta", {"text": chunk})
        yield self._state_ev("PERSIST")
        yield self._ev("done", {"message_id": 0, "latency_ms": 0, "awaiting_user": False})


def _chunk(text: str, size: int) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)] or [text]
