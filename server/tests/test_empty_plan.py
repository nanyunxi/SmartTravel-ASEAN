"""空行程被判定为「已验证」——信任层假阳性修复回归。

根因：0 站行程下校验器所有检查零次执行（errors/unverified/reference 三项全空），
`status_from_report` 因此判 validated，解释文本渲染出「所有时段均有官方硬依据」。
本文件锁定修复后的口径：0 站 → failed，且解释文本不含任何信任背书。

对照的三处判定（必须给出同一结论）：
  后端 app.services.itinerary.status_from_report
  后端 app.validator.checker.validate（产出 stop_count / EMPTY_DAY / EMPTY_PLAN）
  后端 app.agent.tools.render_explanation（不再自算 status）
前端两处复刻（web/src/api/adapters.ts statusOfReport、web/src/api/mock/engine.ts statusOf）
由前端类型检查与本文件的契约断言间接覆盖。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")


from app.agent.prompts import templates  # noqa: E402
from app.schemas.slots import SlotsIn  # noqa: E402
from app.services.itinerary import status_from_report  # noqa: E402
from app.validator.checker import validate  # noqa: E402

SLOTS = {"rhythm": "relaxed", "party": {"adults": 2, "elders": 0, "children": 0}, "must_visit": []}


def _stop(poi_id: int = 1) -> dict:
    return {
        "seq": 1, "poi_id": poi_id, "name_zh": "西街", "arrive": "09:00", "leave": "10:00",
        "walk_minutes": 20, "citations": [],
        "travel": {"mode": "walking", "minutes": 10, "from": "origin", "to_zh": "西街", "estimated": False},
    }


def _plan(*days: list[dict]) -> dict:
    return {"days": [{"day_index": i, "stops": stops} for i, stops in enumerate(days, start=1)]}


# ---------------- 校验器识别空行程 ----------------

def test_empty_plan_reports_empty_plan_and_empty_day() -> None:
    report = validate(_plan([]), SLOTS)
    codes = {e["code"] for e in report["errors"]}
    assert "EMPTY_PLAN" in codes
    assert "EMPTY_DAY" in codes
    assert report["stop_count"] == 0
    assert report["passed"] is False


def test_partially_empty_day_reports_empty_day_only() -> None:
    report = validate(_plan([_stop()], []), SLOTS)
    codes = {e["code"] for e in report["errors"]}
    assert "EMPTY_DAY" in codes
    assert "EMPTY_PLAN" not in codes, "有站点的行程不该被判成整份为空"
    assert report["stop_count"] == 1


def test_normal_plan_unaffected() -> None:
    report = validate(_plan([_stop()]), SLOTS)
    assert report["errors"] == []
    assert report["stop_count"] == 1
    assert report["passed"] is True


def test_plan_without_days_key_is_not_empty_plan() -> None:
    """没有 days 键（老数据 / 冲突兜底）不算「整份为空」：只有 days 非空且全空才是。"""
    report = validate({}, SLOTS)
    assert "EMPTY_PLAN" not in {e["code"] for e in report["errors"]}
    assert report["stop_count"] == 0


# ---------------- 状态判定 ----------------

def test_status_from_report_failed_for_zero_stops() -> None:
    report = validate(_plan([]), SLOTS)
    assert status_from_report(report) == "failed"


def test_status_from_report_keeps_legacy_reports() -> None:
    """缺 stop_count 的老报告按原口径处理，不猜（避免历史数据被误判）。"""
    legacy = {"errors": [], "unverified_segments": [], "reference_based_stops": []}
    assert status_from_report(legacy) == "validated"


def test_status_from_report_still_honours_other_signals() -> None:
    assert status_from_report({"errors": [], "stop_count": 2, "unverified_segments": [{}],
                               "reference_based_stops": []}) == "unverified"
    assert status_from_report({"errors": [], "stop_count": 2, "unverified_segments": [],
                               "reference_based_stops": [1]}) == "reference_based"
    assert status_from_report({"errors": [{}], "stop_count": 2, "unverified_segments": [],
                               "reference_based_stops": []}) == "failed"


# ---------------- 解释文本 ----------------

def test_render_explanation_never_claims_hard_evidence_for_empty_plan() -> None:
    from app.agent.tools import render_explanation

    slots = SlotsIn(locale="en")
    out = render_explanation(None, _plan([]), slots, "en", "failed")
    assert "official hard evidence" not in out["text"]
    assert templates.render("explain.trust.empty", "en") in out["text"]


def test_render_explanation_keeps_validated_for_real_plan() -> None:
    from app.agent.tools import render_explanation

    slots = SlotsIn(locale="en")
    out = render_explanation(None, _plan([_stop()]), slots, "en", "validated")
    assert templates.render("explain.trust.validated", "en") in out["text"]


def test_render_explanation_honours_passed_status_over_self_estimate() -> None:
    """传入 status=reference_based 时不得再自算成 validated（口径与 status_from_report 一致）。"""
    from app.agent.tools import render_explanation

    slots = SlotsIn(locale="en")
    out = render_explanation(None, _plan([_stop()]), slots, "en", "reference_based")
    assert templates.render("explain.trust.validated", "en") not in out["text"]
    assert templates.render("explain.trust.reference", "en") in out["text"]


# ---------------- 模板 ----------------

def test_empty_trust_template_in_both_locales() -> None:
    assert templates.has_template("explain.trust.empty", "en")
    assert templates.has_template("explain.trust.empty", "vi-VN")
    en = set(templates.template_keys("en"))
    vi = set(templates.template_keys("vi-VN"))
    assert en == vi, f"模板 key 不一致：en-vi={en - vi} vi-en={vi - en}"


# ---------------- 冲突方案不再产出 0 站 option ----------------

def test_conflict_options_never_offer_zero_stop_plan(monkeypatch) -> None:
    """预算极紧时「少看点」不得一路丢到 0 站：达到下限仍不可行就不给这个方案。"""
    from app.services import itinerary as svc

    slots = SlotsIn(days=1, origin={"name": "阳朔", "name_zh": "阳朔", "lat": 24.776, "lng": 110.494},
                    locale="en")

    class _Cand:
        class poi:  # noqa: N801
            id = 1
            name_zh = "西街"

    def fake_variant(db, s, candidates, coords, matrix, *, relax_budget=False, relax_walk=False, drop_ids=None):
        # 永远不可行，且 plan 里只有 1 个站：丢一次就归零
        return {"feasible": False, "reason": "budget_exceeded",
                "plan": {"days": [{"day_index": 1, "stops": [{"poi_id": 1, "ticket_cny": 999}]}]},
                "stats": {}}

    monkeypatch.setattr(svc, "_solve_variant", fake_variant)
    monkeypatch.setattr(svc, "enrich_plan", lambda db, plan, c, s, loc: plan)
    monkeypatch.setattr(svc, "run_validate", lambda plan, s, db: {"errors": [], "warnings": [],
                                                                 "unverified_segments": [],
                                                                 "reference_based_stops": [],
                                                                 "stop_count": 1, "passed": True})

    options = svc.conflict_options(None, slots, [_Cand()], {}, {}, "budget_exceeded")
    for opt in options:
        plan = opt.get("plan")
        if plan is None:
            continue
        stops = sum(len(d.get("stops", [])) for d in plan.get("days", []))
        assert stops > 0, "冲突方案不得给 0 站行程"
