"""校验裁决与规则体系（设计文档 §5.5 Verdict / §5.6 Repairer）。

核心纪律（G2 / G5）：
- **禁止静默通过**：hard 规则失败时状态只能是 `repaired` 或 `degraded`，
  绝不改写为 `pass`（改造前只给一个布尔值，页面显示"校验未通过"却无失败项）；
- **每条失败可定位**：`Issue` 必含 `ruleId / level / target / message / fixHint`；
- **修复有限次**：上限 2 次，同一 ruleId 重复触发即中止，防震荡。

状态机（§5.5）：
    所有 hard 通过            → pass
    hard 失败且全部有 fixHint → repaired（修复成功）或 degraded（重试耗尽）
    存在无 fixHint 的 hard    → degraded
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

#: 硬/软规则全集（§5.4 / §5.5 合并口径）。前端按 ruleId 展示可读文案。
RULE_LEVELS: dict[str, str] = {
    "time_chain_mismatch": "hard",
    "leg_from_mismatch": "hard",
    "time_overflow": "hard",
    "travel_anomaly": "hard",
    "cross_city_day_trip": "hard",
    "weather_outdoor_conflict": "hard",
    "open_hours_conflict": "hard",
    "label_mismatch": "hard",
    "max_drive_per_day": "hard",
    "hotel_anchor_conflict": "hard",
    "travel_estimated_long": "soft",
    "meal_missing": "soft",
    "stay_range": "soft",
}

#: 有对应修复动作的规则（§5.6）。没有修复动作的 hard 失败只能 degraded。
RULE_FIX_HINTS: dict[str, str] = {
    "time_chain_mismatch": "recompute_chain",
    "leg_from_mismatch": "recompute_chain",
    "travel_anomaly": "recompute_leg",
    "time_overflow": "drop_or_compress",
    "cross_city_day_trip": "split_cross_city",
    "weather_outdoor_conflict": "swap_indoor",
    "open_hours_conflict": "reschedule_or_replace",
    "label_mismatch": "fix_label",
    "meal_missing": "insert_meal",
    "stay_range": "clamp_stay",
}

#: 旧校验器 error code → 新 ruleId（向后兼容：既有前端/模板仍按旧 code 匹配）。
LEGACY_CODE_TO_RULE: dict[str, str] = {
    "TIME_CHAIN_BROKEN": "time_chain_mismatch",
    "WINDOW_VIOLATION": "open_hours_conflict",
    "WALK_CAP_EXCEEDED": "max_drive_per_day",
    "BUDGET_EXCEEDED": "time_overflow",
    "CITATION_BROKEN": "open_hours_conflict",
    "LOCK_MISSING": "open_hours_conflict",
    "EMPTY_DAY": "time_overflow",
    "EMPTY_PLAN": "time_overflow",
}


@dataclass
class Issue:
    """一条可定位的校验失败（§4 Issue）。"""

    rule_id: str
    level: str
    target: str
    message: str
    fix_hint: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "ruleId": self.rule_id, "level": self.level, "target": self.target,
            "message": self.message, "fixHint": self.fix_hint,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Issue":
        return cls(
            rule_id=str(raw.get("ruleId") or raw.get("code") or ""),
            level=str(raw.get("level") or RULE_LEVELS.get(str(raw.get("ruleId") or ""), "hard")),
            target=str(raw.get("target") or ""),
            message=str(raw.get("message") or ""),
            fix_hint=str(raw.get("fixHint") or ""),
        )


@dataclass
class RepairLog:
    """一次修复动作记录（§4 RepairLog）。"""

    attempt: int
    rule_id: str
    action: str
    target: str = ""
    before: str = ""
    after: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"attempt": self.attempt, "ruleId": self.rule_id, "action": self.action,
                "target": self.target, "before": self.before, "after": self.after}


@dataclass
class Verdict:
    """校验裁决（§4 Verdict）。"""

    status: str = "pass"          # pass | repaired | degraded
    issues: list[Issue] = field(default_factory=list)
    repairs: list[RepairLog] = field(default_factory=list)
    checked_at: str = ""

    @property
    def hard_issues(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "hard"]

    @property
    def soft_issues(self) -> list[Issue]:
        return [i for i in self.issues if i.level != "hard"]

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "issues": [i.as_dict() for i in self.issues],
            "repairs": [r.as_dict() for r in self.repairs],
            "checkedAt": self.checked_at,
        }


def normalize_issues(raw_issues: Iterable[dict[str, Any]]) -> list[Issue]:
    """把旧校验器的 `{code, message}` 归一成带 ruleId/fixHint 的 Issue。"""
    out: list[Issue] = []
    for raw in raw_issues:
        issue = Issue.from_dict(raw)
        if not issue.rule_id:
            continue
        issue.rule_id = LEGACY_CODE_TO_RULE.get(issue.rule_id, issue.rule_id)
        if not issue.level or issue.level not in ("hard", "soft"):
            issue.level = RULE_LEVELS.get(issue.rule_id, "hard")
        if not issue.fix_hint:
            issue.fix_hint = RULE_FIX_HINTS.get(issue.rule_id, "")
        out.append(issue)
    return out


def decide_status(issues: list[Issue], *, repaired: bool = False) -> str:
    """按状态机裁决（§5.5）。

    - 无 hard 失败 → `pass`（若确实执行过修复则 `repaired`）；
    - 有 hard 失败：**即使有 fixHint 也不能声称通过**——修复是否成功由
      `repaired` 参数表达，而 `repaired` 必须由调用方在"重校验确认 hard 清零"
      之后才置 True。这里只要还剩 hard 失败，就只能是 `degraded`。

    为什么这样更严格：原写法是 `repaired and all(i.fix_hint ...)` → `repaired`，
    等于"有修复动作就算修好了"。实测中修复器重跑后错误依然存在，却因带 fixHint
    被标成 `repaired`——这恰恰是文档 §1.1 缺陷 7「校验失效照常出单」的翻版。
    """
    hard = [i for i in issues if i.level == "hard"]
    if not hard:
        return "repaired" if repaired else "pass"
    return "degraded"
