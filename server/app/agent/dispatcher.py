"""编排层切换（重构提示词 §5 Stage 3）。

根据灰度开关 `AGENT_V2` 决定走新链路还是旧 FSM：
- ``false``（默认）：完全走旧 `AgentFSM`，行为一字不变，可一键回滚；
- ``true``：用户消息 → **单一 LangGraph 对话 Agent** → 工具/确定性规划服务 →
  **SSE 适配层** → 前端。前端零改动，11 种事件契约不变。

对外只有一个入口 `build_controller(...)`，返回一个控制器对象，统一暴露
``runner``（trace 审计）与 ``_state``（会话状态机位置），供 `services/chat.py`
的 `run_stream` 无差别消费——旧轨与新轨的持久化/补发逻辑完全复用。

新链路仍保留旧轨的全部结构化入口语义：`choice`（选项卡）、`conflict_choice`
（冲突两方案）、`action`（首页五入口推荐）都由确定性逻辑处理，事件序列与旧轨一致。
"""
from __future__ import annotations

import functools
import logging
import time
from typing import Any, AsyncIterator

import anyio

from app.agent import locale as locale_mod, slot_policy
from app.agent.dialogue_graph import DialogueRuntime, run_dialogue
from app.agent.explain_stream import stream_explain
from app.agent.fsm import AgentFSM, _today_iso
from app.agent.prompts import templates
from app.agent.runner import Runner, ToolResult
from app.agent.sse_adapter import (
    adapt_stream,
    ask_ev,
    conflict_ev,
    done_ev,
    error_ev,
    explain_delta_ev,
    plan_ev,
    slots_ev,
    state_ev,
    tool_ev,
    warning_ev,
)
from app.agent.tools import get_poi, render_explanation
from app.core.config import get_settings
from app.schemas.brief import PlanningBrief
from app.schemas.slots import Locale, OriginIn, SlotsIn
from app.services import itinerary as svc, planning as planning_svc

logger = logging.getLogger("zhiyou.agent.dispatcher")

_LOCALES: tuple[Locale, ...] = ("zh-CN", "en", "vi-VN", "th-TH")


# ---------------------------------------------------------------- 控制器接口

class _BaseController:
    """控制器统一接口：旧轨 / 新轨都暴露 runner 与 _state。"""

    runner: Runner
    _state: str = "EXTRACT"

    async def run(self, input: dict) -> AsyncIterator[dict]:  # pragma: no cover - 抽象
        raise NotImplementedError


class _FsmController(_BaseController):
    """旧轨：直接委托 `AgentFSM`，行为完全不变。"""

    def __init__(self, fsm: AgentFSM) -> None:
        self.fsm = fsm
        self.runner = fsm.runner
        self._state = fsm._state

    async def run(self, input: dict) -> AsyncIterator[dict]:
        async for ev in self.fsm.run(input):
            self._state = getattr(self.fsm, "_state", self._state)
            yield ev


class _V2Controller(_BaseController):
    """新轨：单一对话 Agent + 确定性规划服务 + SSE 适配层。"""

    def __init__(self, db: Any, conv: Any, owner: dict[str, Any], anon: bool) -> None:
        self.db = db
        self.conv = conv
        self.owner = owner
        self.anon = anon
        #: 可注入的对话模型（测试用假模型）；为空时按配置构造真实 ChatOpenAI。
        self.model: Any = None
        self.runner = Runner()
        self._state = "EXTRACT"
        self.locale: str = str((conv.slots or {}).get("locale") or "vi-VN")

    # -- 状态持久化 --

    def _base_slots(self) -> SlotsIn:
        raw = getattr(self.conv, "slots", None)
        if raw is None:
            return SlotsIn(locale=self.locale, start_date=_today_iso())
        if isinstance(raw, SlotsIn):
            return raw
        return SlotsIn(**raw)

    def _save_slots(self, slots: SlotsIn, *, confirmed: set[str] | None = None) -> None:
        raw = dict(getattr(self.conv, "slots", None) or {})
        raw.update(slots.model_dump())
        if confirmed is not None:
            raw["_confirmed"] = sorted(confirmed)
        self.conv.slots = raw

    def _confirmed(self) -> set[str]:
        raw = getattr(self.conv, "slots", None)
        if not isinstance(raw, dict):
            return set()
        return {str(x) for x in (raw.get("_confirmed") or [])}

    def _save_confirmed(self, confirmed: set[str]) -> None:
        raw = dict(getattr(self.conv, "slots", None) or {})
        raw["_confirmed"] = sorted(confirmed)
        self.conv.slots = raw

    def _runtime(self, text_for_locale: str = "") -> DialogueRuntime:
        slots = self._base_slots()
        if self.anon:
            slots = slots.model_copy(update={"days": 2})
        brief = PlanningBrief(slots=slots, language=self.locale)
        history: list[dict] = []
        try:
            from app.agent.qa_graph import _history_from_db

            history = _history_from_db(self.db, getattr(self.conv, "id", None))
        except Exception:
            history = []
        return DialogueRuntime(
            db=self.db, locale=self.locale, conv_id=getattr(self.conv, "id", None),
            owner=self.owner, brief=brief, history=history,
            budget_exhausted=lambda: self.runner.budget.budget_exhausted(),
        )

    # -- 主入口 --

    async def run(self, input: dict) -> AsyncIterator[dict]:
        try:
            if input.get("conflict_choice"):
                async for ev in self._run_conflict_choice(input["conflict_choice"]):
                    self._track(ev)
                    yield ev
                return
            if input.get("choice"):
                async for ev in self._run_choice(input["choice"]):
                    self._track(ev)
                    yield ev
                return
            action = input.get("action") if isinstance(input.get("action"), dict) else None
            if action is not None:
                async for ev in self._run_recommend(action):
                    self._track(ev)
                    yield ev
                return
            text = (input.get("text") or "").strip()
            if not text:
                yield error_ev("VALIDATION_ERROR", "empty input")
                return
            async for ev in self._run_text(text):
                self._track(ev)
                yield ev
        except Exception as exc:  # 全局兜底：任何异常都转 error + done，不让 SSE 断流
            from app.core.errors import ApiError as _ApiError

            logger.exception("v2_unhandled", extra={"extra_fields": {"conv_id": getattr(self.conv, "id", None)}})
            if isinstance(exc, _ApiError):
                yield error_ev(exc.code, exc.message)
            else:
                yield error_ev("INTERNAL", "服务内部错误，请重试；若持续失败请重启后端")
            yield done_ev(awaiting_user=False)

    def _track(self, ev: dict) -> None:
        """跟随 `state` 事件更新会话状态机位置（供持久化审计）。"""
        if isinstance(ev, dict) and ev.get("event") == "state":
            self._state = str((ev.get("data") or {}).get("state") or self._state)

    # -- 文本：主对话 Agent --

    async def _run_text(self, text: str) -> AsyncIterator[dict]:
        started = time.monotonic()
        self._state = "EXTRACT"

        # 语种检测（与旧轨同口径：整句另一门语言才自动切换会话）。
        declared = self.locale
        detected, confidence = locale_mod.detect(text)
        if locale_mod.should_auto_switch(detected, declared, confidence, text):
            yield {"event": "locale", "data": {"detected": detected, "declared": declared,
                                               "action": "auto_switch"}}
            if detected in _LOCALES:
                self.locale = detected
                raw = dict(getattr(self.conv, "slots", None) or {})
                raw["locale"] = detected
                self.conv.slots = raw
            declared = self.locale
        else:
            act = locale_mod.compare(detected, declared, confidence)
            if act["action"] != "none":
                yield {"event": "locale", "data": {"detected": detected, "declared": declared,
                                                   "action": act["action"]}}

        runtime = self._runtime(text)
        runtime.brief = runtime.brief.model_copy(update={"language": self.locale})
        outcome = await run_dialogue(text=text, runtime=runtime, model=self.model)

        # 内部事件经 SSE 适配层收敛（11 种契约）。
        async for ev in adapt_stream(_iter_events(outcome.events)):
            yield ev

        # 落库本轮更新后的槽位（用户已确认的字段）。
        confirmed = {k for k, v in runtime.brief.source_of.items() if v == "user"}
        self._save_slots(runtime.brief.slots, confirmed=confirmed)

        # 最终回答：正文 + 出处 + 拉回语整体拼接后分段渐进输出（拼接结果与改造前一致）。
        if outcome.text:
            body_parts = [outcome.text]
            label = templates.render("qa.citation.label", self.locale)
            for quote in outcome.citations:
                if quote:
                    body_parts.append(f"\n[{label}] {quote}")
            if outcome.sources:
                body_parts.append("\n" + templates.render(
                    "qa.citation.source", self.locale, source=outcome.sources[0]))
            if outcome.fresh_at:
                body_parts.append("\n" + templates.render(
                    "qa.citation.updated", self.locale, date=outcome.fresh_at[:10]))
            body_parts.append("\n" + templates.render("qa.continue", self.locale))
            async for ev in stream_explain("".join(body_parts), purpose="qa"):
                yield ev

        latency_ms = outcome.latency_ms or int((time.monotonic() - started) * 1000)
        self.runner.trace.record_tool(ToolResult(
            name=f"dialogue:{outcome.answer_source}", status="ok",
            data={"latency_ms": latency_ms, "plan": outcome.plan_produced},
        ))
        if runtime.awaiting:
            await_key = runtime.awaiting.get("slot") if runtime.awaiting.get("slot") in ("origin",) else None
            yield done_ev(latency_ms=latency_ms, awaiting_user=True, await_key=await_key,
                          answer_source=outcome.answer_source or None)
        elif outcome.conflict_pending:
            yield done_ev(latency_ms=latency_ms, awaiting_user=True,
                          answer_source=outcome.answer_source or None)
        else:
            yield done_ev(latency_ms=latency_ms, awaiting_user=not outcome.plan_produced,
                          answer_source=outcome.answer_source or None)
        self._state = "PERSIST"

    # -- 选项卡 --

    async def _run_choice(self, choice: dict) -> AsyncIterator[dict]:
        if set(choice.keys()) - {"slot", "value"}:
            yield error_ev("SCOPE_VIOLATION", "不得直接修改已确认槽位")
            return
        slot, value = choice.get("slot"), choice.get("value")
        base = self._base_slots()
        confirmed = self._confirmed()

        if slot == "confirm":
            if isinstance(value, dict) and value.get("__confirm__"):
                async for ev in self._continue_after_slots(force=True):
                    yield ev
                return
            if isinstance(value, dict) and value.get("__add_more__"):
                yield explain_delta_ev(templates.render("confirm.addMore.hint", self.locale))
                yield done_ev(awaiting_user=True, await_key="add_more")
                return
            yield error_ev("VALIDATION_ERROR", "确认项无效")
            return

        if isinstance(value, dict) and value.get(slot_policy.ASSUME_FLAG):
            if slot not in slot_policy.ASSUMABLE:
                yield error_ev("VALIDATION_ERROR", "该项必须由你确认，不能使用默认值")
                return
            updated = slot_policy.apply_assumption(base, slot, today_iso=_today_iso())
            self._save_slots(updated)
            self._save_confirmed(confirmed | {slot})
            async for ev in self._mark_assumed_then_continue(slot):
                yield ev
            return

        update, ok, err = self._apply_slot_choice(slot, value, base, confirmed)
        if err:
            yield error_ev("VALIDATION_ERROR", err)
            return
        if ok is not None:
            confirmed = confirmed | {ok} if isinstance(ok, str) else confirmed
        self._save_slots(update, confirmed=confirmed)
        async for ev in self._continue_after_slots():
            yield ev

    def _apply_slot_choice(self, slot: str, value: Any, base: SlotsIn, confirmed: set[str]):
        """把选项卡的值写进槽位，返回 (新 slots, 新增 confirmed 或 None, 错误消息)。"""
        if slot == "origin":
            p = get_poi(self.db, poi_id=value)
            if not p:
                return base, None, "出发地无效，请重新选择"
            return base.model_copy(update={
                "origin": OriginIn(name=p["name_zh"], name_zh=p["name_zh"],
                                   lat=p["lat"], lng=p["lng"], poi_id=p["id"])
            }), "origin", None
        if slot == "party":
            return base.model_copy(update={"party": value}), "party", None
        if slot == "days":
            try:
                d = int(value)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                return base, None, "days 必须是整数"
            return base.model_copy(update={"days": d}), "days", None
        if slot == "budget_cny":
            try:
                b = float(value)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                return base, None, "budget_cny 必须是数字"
            return base.model_copy(update={"budget_cny": b}), "budget_cny", None
        if slot == "start_date":
            dv = AgentFSM._resolve_date_choice(value)
            if dv is None:
                return base, None, "出发日期无效"
            return base.model_copy(update={"start_date": dv}), "start_date", None
        if slot == "start_time":
            tv = AgentFSM._resolve_time_choice(value)
            if tv is None:
                return base, None, "出发时间无效（需 HH:MM）"
            return base.model_copy(update={"start_time": tv}), "start_time", None
        if slot == "destination":
            cities = AgentFSM._resolve_destination(value)
            if cities is None:
                return base, None, "目的地无效"
            return base.model_copy(update={
                "destination": cities, "max_cities": max(1, min(3, len(cities))),
            }), "destination", None
        if slot == "recommend_city":
            cities = AgentFSM._resolve_destination(value)
            if cities is None:
                return base, None, "目的地无效"
            update = {"destination": cities, "max_cities": max(1, min(3, len(cities)))}
            if base.origin is None:
                center = slot_policy.CITY_CENTERS.get(cities[0])
                if center is not None:
                    c_lat, c_lng, c_label = center
                    update["origin"] = {"name": c_label, "name_zh": c_label,
                                        "lat": c_lat, "lng": c_lng, "poi_id": None}
            return base.model_copy(update=update), "destination", None
        if slot == "lodging_area":
            area = str(value or "").strip()
            if not area:
                return base, None, "住宿区域无效"
            center = slot_policy.lodging_area_origin(area)
            if center is None:
                return base, None, f"未知住宿区域：{area}"
            label, lat, lng = center
            return base.model_copy(update={
                "lodging_area": area,
                "origin": OriginIn(name=label, name_zh=label, lat=lat, lng=lng, poi_id=None),
            }), "lodging_area", None
        if slot == "meal_pref":
            prefs = AgentFSM._resolve_meal_pref(value)
            if prefs is None:
                return base, None, "用餐偏好无效"
            return base.model_copy(update={"meal_pref": prefs}), "meal_pref", None
        return base, None, f"不支持追问项 {slot}"

    async def _mark_assumed_then_continue(self, slot: str) -> AsyncIterator[dict]:
        raw = dict(getattr(self.conv, "slots", None) or {})
        assumed = {str(x) for x in (raw.get("_assumed") or [])} | {slot}
        raw["_assumed"] = sorted(assumed)
        self.conv.slots = raw
        async for ev in self._continue_after_slots():
            yield ev

    # -- 信息齐备后的收尾：追问 / 确认卡 / 求解 --

    async def _continue_after_slots(self, *, force: bool = False) -> AsyncIterator[dict]:
        slots = self._base_slots()
        confirmed = self._confirmed()
        raw = getattr(self.conv, "slots", None)
        assumed = {str(x) for x in ((raw.get("_assumed") if isinstance(raw, dict) else None) or [])}

        hard_missing = slot_policy.missing_slots(
            slots, confirmed, anon=self.anon, assumed=assumed, include_extra=False)
        if hard_missing:
            async for ev in self._ask_or_wait(hard_missing, slots=slots, assumed=list(assumed)):
                yield ev
            return

        if not force:
            extra_missing = [m for m in slot_policy.missing_slots(
                slots, confirmed, anon=self.anon, assumed=assumed)
                if m in slot_policy.ASKABLE_EXTRA]
            if extra_missing:
                async for ev in self._ask_or_wait(extra_missing, slots=slots, assumed=list(assumed)):
                    yield ev
                return
            yield slots_ev(slots.model_dump(), missing=[], assumed=list(assumed))
            yield ask_ev("confirm", "ask.confirmQ", [
                {"label_key": "ask.confirm.opt.generate", "value": {"__confirm__": True}},
                {"label_key": "ask.confirm.opt.add", "value": {"__add_more__": True}},
            ])
            yield done_ev(awaiting_user=True, await_key="confirm")
            return

        # ---- 求解（确定性规划服务）----
        if self.runner.budget.budget_exhausted():
            yield warning_ev("BUDGET_EXHAUSTED", "执行预算不足，已跳过求解", [])
            yield done_ev(awaiting_user=False)
            return

        yield state_ev("RETRIEVE")
        yield tool_ev("search_facts", "ok", count=0)
        yield state_ev("SOLVE")
        brief = PlanningBrief(slots=slots, language=self.locale, ready=True,
                              source_of={k: "user" for k in confirmed})
        try:
            outcome = await planning_svc.plan(brief, db=self.db)
        except Exception as exc:
            from app.core.errors import ApiError as _ApiError

            if isinstance(exc, _ApiError):
                raise
            logger.exception("v2_solve_failed", extra={"extra_fields": {"conv_id": getattr(self.conv, "id", None)}})
            yield error_ev("SOLVER_ERROR", templates.render("warn.solver_error", self.locale))
            yield done_ev(awaiting_user=False)
            return

        if not outcome.ok and outcome.conflict_options:
            yield state_ev("VALIDATE")
            yield conflict_ev(outcome.conflict_options, "explain.conflict.reason.budget")
            yield done_ev(awaiting_user=True)
            return

        yield state_ev("VALIDATE")
        for w in (outcome.validation.warnings if outcome.validation else []):
            yield warning_ev(str(w.get("code", "VALIDATE")), str(w.get("message", "")),
                             list(w.get("refs", []) or []))
        if not outcome.ok:
            yield warning_ev("VALIDATE_FAILED", outcome.message, [])

        yield state_ev("PLAN_READY")
        itinerary_id = planning_svc.persist_result(
            brief, outcome.plan, db=self.db, owner=self.owner,
            conversation_id=getattr(self.conv, "id", None), validation=outcome.validation,
        )
        yield plan_ev(itinerary_id, outcome.plan.plan if outcome.plan else {})
        yield state_ev("EXPLAIN")
        rendered = await anyio.to_thread.run_sync(
            functools.partial(render_explanation, self.db, outcome.plan.plan if outcome.plan else {},
                              slots, self.locale, outcome.plan.status if outcome.plan else None)
        )
        async for ev in stream_explain(rendered.get("text", ""), purpose="explain"):
            yield ev
        yield state_ev("PERSIST")
        yield done_ev(awaiting_user=False)

    async def _ask_or_wait(self, missing: list[str], *, slots: SlotsIn,
                           assumed: list[str]) -> AsyncIterator[dict]:
        slot = missing[0]
        self._state = "ASK"
        ask = {"slot": slot, "question_key": f"ask.{slot}", "options": []}
        if slots is not None:
            ask["summary"] = AgentFSM._slot_summary(slots, assumed)
        yield ask_ev(slot, ask["question_key"], [], summary=ask.get("summary"))
        yield done_ev(awaiting_user=True)

    # -- 冲突两方案 --

    async def _run_conflict_choice(self, choice: dict) -> AsyncIterator[dict]:
        key = choice.get("key")
        options = choice.get("options") or []
        opt = next((o for o in options if o.get("key") == key), None)
        if opt is None:
            yield error_ev("VALIDATION_ERROR", "unknown conflict option")
            return
        yield state_ev("SOLVE")
        plan = opt.get("plan")
        slots = self._base_slots()
        if not plan:
            yield warning_ev("NO_FEASIBLE_PLAN", templates.render("warn.no_feasible", self.locale), [])
            yield done_ev(awaiting_user=False)
            return
        report = await anyio.to_thread.run_sync(
            functools.partial(svc.run_validate, plan, slots, self.db)
        )
        status = svc.status_from_report(report)
        from app.models import Itinerary

        it = Itinerary(
            user_id=self.owner.get("user_id"), guest_id=self.owner.get("guest_id"),
            conversation_id=getattr(self.conv, "id", None), locale=slots.locale,
            title=svc.default_title(slots), request_json=slots.model_dump(), plan_json=plan,
            status=status,
            solver_stats={"feasible": True, "optimal": False, "solve_ms": 0, "dropped": [],
                          "relaxations": opt.get("stats", {}).get("relaxations", [])},
            validator_report=report, facts_snapshot=svc.fact_ids_of(plan),
            share_token=None, version=1,
        )
        self.db.add(it)
        self.db.flush()
        yield state_ev("PLAN_READY")
        yield plan_ev(it.id, plan)
        yield state_ev("EXPLAIN")
        rendered = await anyio.to_thread.run_sync(
            functools.partial(render_explanation, self.db, plan, slots, slots.locale, status)
        )
        async for ev in stream_explain(rendered.get("text", ""), purpose="explain"):
            yield ev
        yield state_ev("PERSIST")
        yield done_ev(awaiting_user=False)

    # -- 首页五入口推荐 --

    async def _run_recommend(self, action: dict) -> AsyncIterator[dict]:
        from app.services import recommend as rec_svc

        scope = str(action.get("scope") or "sights")
        city = action.get("city")
        city = str(city) if isinstance(city, str) and city else None
        if scope == "route":
            yield ask_ev("recommend_city", "recommend.askCity", [])
            yield done_ev(awaiting_user=True)
            return
        yield state_ev("RETRIEVE")
        payload = await anyio.to_thread.run_sync(
            functools.partial(rec_svc.recommend, self.db, scope=scope, city=city, locale=self.locale)
        )
        items = payload.get("items") or []
        yield tool_ev("recommend", "ok", count=len(items))
        yield ask_ev("recommend", f"recommend.{scope}.title", [], scope=scope, city=city,
                     items=items, unavailable_reason=payload.get("unavailable_reason"))
        yield ask_ev("recommend_city", "recommend.askCity", [])
        yield done_ev(awaiting_user=True)


# ---------------------------------------------------------------- 入口

def build_controller(db: Any, conv: Any, owner: dict[str, Any], anon: bool) -> _BaseController:
    """按灰度开关构建控制器。默认走旧 FSM，`AGENT_V2=true` 走新链路。"""
    if get_settings().agent_v2:
        return _V2Controller(db, conv, owner, anon)
    fsm = AgentFSM(db, conv, anon=anon, user_id=owner.get("user_id"), guest_id=owner.get("guest_id"))
    return _FsmController(fsm)


async def _iter_events(events: list[dict]) -> AsyncIterator[dict]:
    for ev in events:
        yield ev

