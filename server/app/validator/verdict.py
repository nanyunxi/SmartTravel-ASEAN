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
#:
#: 分级说明（2026-12-19 决策）：
#: - `hotel_anchor_conflict` 降为 **soft**：项目目前只有 `lodging_area`（区域偏好），
#:   没有"每日住宿点"实体。用户"今天住桂林、明天住阳朔"是合法的过渡日形态，
#:   判 hard 会误伤正常多城行程。改为提示级，等 lodging 真正支持每日锚点再升 hard。
#: - `travel_estimated_long` 保持 **soft 且无修复动作**：它只是提示"这段路是估的"，
#:   修复只能靠换真实路网数据源，属数据问题不是行程问题。**这不是缺口**。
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
    "hotel_anchor_conflict": "soft",
    "travel_estimated_long": "soft",
    "meal_missing": "soft",
    "stay_range": "soft",
    # 2026-12-19 新增（来自 20 条人工审核行程评测的 17 处缺口）：
    # 这几条是人工批判里最集中的"排了但没法执行"的问题，但都不该阻塞交付
    # （用户看到提示可以自己补），所以定 soft。
    "return_anchor_missing": "soft",
    "advance_booking_missing": "soft",
    # 2026-12-19 第二批（补齐剩余缺口）：
    # - poi_type_repeated：同一天连看同主题景点，审美重复（人工 3 处）
    # - daytime_idle：一天只排 1 个点，白天大段空置（人工 1 处）
    # - walk_cap_exceeded：步行量超体力上限（人工 2 处；原实现只报 error code，
    #   没映射成 ruleId，前端看不到）。**这条定 hard**：走不动的行程是真的不可执行。
    "poi_type_repeated": "soft",
    "daytime_idle": "soft",
    "walk_cap_exceeded": "hard",
}

#: 有对应修复动作的规则（§5.6）。没有修复动作的 hard 失败只能 degraded。
#:
#: `cross_city_day_trip` **刻意不给自动修复**（2026-12-19 决策）：自动"住目的地"
#: 等于替用户改住宿（涉及钱与偏好），自动"删远端点"等于删掉用户想去的景点——
#: 两者都是单方面改变用户意图。改为走 `conflict_options` 给 A/B 两案让用户选，
#: 与项目"不静默改变用户意图"的纪律一致。
#: `hotel_anchor_conflict` 已是 soft，不需要修复动作。
RULE_FIX_HINTS: dict[str, str] = {
    "time_chain_mismatch": "recompute_chain",
    "leg_from_mismatch": "recompute_chain",
    "travel_anomaly": "recompute_leg",
    "time_overflow": "drop_or_compress",
    "max_drive_per_day": "drop_farthest",
    "weather_outdoor_conflict": "swap_indoor",
    "open_hours_conflict": "reschedule_or_replace",
    "label_mismatch": "fix_label",
    "meal_missing": "insert_meal",
    "stay_range": "clamp_stay",
}

#: 旧校验器 error code → 新 ruleId（向后兼容：既有前端/模板仍按旧 code 匹配）。
#:
#: **映射必须语义等价**（2026-12-19 修正）：早期把 `BUDGET_EXCEEDED` 映射成
#: `time_overflow`、`WALK_CAP_EXCEEDED` 映射成 `max_drive_per_day`，都是错的——
#: 前者会让修复器用 `drop_or_compress`（删站点）去修预算超支，后者会把"走太多路"
#: 当成"坐车太久"。实测 27 条 failed 行程里 13 条 `BUDGET_EXCEEDED` 全被误标成
#: `time_overflow`。现在：
#: - 没有语义等价规则的一律**不映射**（保留原 code，`level` 走 `RULE_LEVELS` 缺省），
#:   宁可让 `degraded` 如实呈现，也不挂一个会触发错误修复的假 ruleId。
LEGACY_CODE_TO_RULE: dict[str, str] = {
    "TIME_CHAIN_BROKEN": "time_chain_mismatch",
    "WINDOW_VIOLATION": "open_hours_conflict",
    "MAX_DRIVE_EXCEEDED": "max_drive_per_day",
    "WEATHER_OUTDOOR_CONFLICT": "weather_outdoor_conflict",
    "WEATHER_OUTDOOR_SOFT": "weather_outdoor_conflict",
    # 2026-12-19 新增的两条 soft 规则（语义等价，直接映射）
    "RETURN_ANCHOR_MISSING": "return_anchor_missing",
    "ADVANCE_BOOKING_MISSING": "advance_booking_missing",
    # 2026-12-19 第二批：暴露已有能力 + 两条新检测
    "POI_TYPE_REPEATED": "poi_type_repeated",
    "DAYTIME_IDLE": "daytime_idle",
    "WALK_CAP_EXCEEDED": "walk_cap_exceeded",
    # 以下刻意**不映射**（无语义等价的 ruleId）：
    #   BUDGET_EXCEEDED   → 预算超支，属"钱"不属"时间"，不该触发 drop_or_compress
    #   WALK_CAP_EXCEEDED → 步行超限，与 max_drive_per_day（乘车）是两个维度
    #   CITATION_BROKEN   → 引用失效，与 open_hours_conflict 无关
    #   LOCK_MISSING      → 锁定点缺失，与 open_hours_conflict 无关
    #   EMPTY_DAY/PLAN    → 空行程，与 time_overflow 语义不同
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
    """把旧校验器的 `{code, message}` 归一成带 ruleId/fixHint 的 Issue。

    **level 以 `RULE_LEVELS` 为准**（2026-12-19 修复）：
    原实现只在 `level` 缺失/非法时才查表，但 `Issue.from_dict` 会给一个默认
    `"hard"`，于是查表分支永远不触发——soft 规则（如 `return_anchor_missing`）
    被误判成 hard，把整份行程打成 degraded。
    现在：原始数据**没显式给 level** 时，一律按 ruleId 查表决定。
    """
    out: list[Issue] = []
    for raw in raw_issues:
        explicit_level = str(raw.get("level") or "").strip().lower()
        issue = Issue.from_dict(raw)
        if not issue.rule_id:
            continue
        issue.rule_id = LEGACY_CODE_TO_RULE.get(issue.rule_id, issue.rule_id)
        if explicit_level in ("hard", "soft"):
            issue.level = explicit_level
        else:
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
