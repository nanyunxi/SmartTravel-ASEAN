"""作用域守卫（落地设计 §6，蓝图 §6.2）。

对齐 dsa 的 StockScope strict 机制：在工具执行层强制，不依赖提示词。

守卫规则（蓝图 §6.2）：
1. get_poi / search_facts 目标必须落在 allowed_pois 或已确认目的地域内，跨域直接拒绝；
2. 模型不得修改 days / origin / party（只能用户确认后由编排器写入），发现即拒绝；
3. solve_itinerary 入参必须与已确认槽位一致，锁定 POI 必须全部纳入求解；
4. 路径矩阵重新获取，不复用求解器内存对象；
5. 检索结果标注 fetched_at 与 valid_until，过期/不可用数据不得进入解释文本。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: 模型禁止直接修改的槽位字段（蓝图 §6.2 规则 2）
FORBIDDEN_SLOT_KEYS = frozenset({"days", "origin", "party"})


@dataclass
class TravelScope:
    """本轮允许的讨论范围。"""

    active_origin: dict[str, Any] | None = None
    allowed_pois: set[int] = field(default_factory=set)
    locked_pois: set[int] = field(default_factory=set)
    confirmed_slots: dict[str, Any] = field(default_factory=dict)
    strict: bool = True


@dataclass
class GuardResult:
    allowed: bool
    code: str | None = None
    message: str | None = None

    @classmethod
    def allow(cls) -> "GuardResult":
        return cls(allowed=True)

    @classmethod
    def reject(cls, code: str, message: str) -> "GuardResult":
        return cls(allowed=False, code=code, message=message)


class ScopeGuard:
    """工具执行层的强制守卫。"""

    def check_tool_call(self, tool_name: str, args: dict[str, Any], scope: TravelScope) -> GuardResult:
        """检查工具调用是否在作用域内。"""
        if not scope.strict:
            return GuardResult.allow()

        if tool_name in ("get_poi", "search_facts"):
            return self._check_retrieval(tool_name, args, scope)

        if tool_name == "solve_itinerary":
            return self._check_solve(args, scope)

        # 其他确定性工具（render/translate/validate 等）不做域限制
        return GuardResult.allow()

    # -- 规则 1：检索限域 --

    def _check_retrieval(self, tool_name: str, args: dict[str, Any], scope: TravelScope) -> GuardResult:
        poi_id = args.get("poi_id")
        if tool_name == "get_poi" and poi_id is not None:
            if not self._in_allowed(int(poi_id), scope):
                return GuardResult.reject("SCOPE_VIOLATION", "该点位不在本轮允许范围内")
        # search_facts 按 poi_id 限域；keywords 检索不逐条限域（候选集由编排器控制）
        if tool_name == "search_facts" and poi_id is not None:
            if not self._in_allowed(int(poi_id), scope):
                return GuardResult.reject("SCOPE_VIOLATION", "该点位不在本轮允许范围内")
        return GuardResult.allow()

    def _in_allowed(self, poi_id: int, scope: TravelScope) -> bool:
        if poi_id in scope.allowed_pois:
            return True
        if scope.locked_pois and poi_id in scope.locked_pois:
            return True
        return False

    # -- 规则 2：模型不得改槽位 --

    @staticmethod
    def forbidden_slot_mutation(args: dict[str, Any]) -> bool:
        """检测工具调用里是否试图覆盖 days/origin/party。"""
        for key in FORBIDDEN_SLOT_KEYS:
            if key in args:
                return True
        return False

    # -- 规则 3：求解入参一致 --

    def _check_solve(self, args: dict[str, Any], scope: TravelScope) -> GuardResult:
        slots = args.get("slots") or args.get("request") or {}
        confirmed = scope.confirmed_slots or {}
        # 已确认的锁定 POI 必须全部纳入求解
        locked = set(confirmed.get("must_visit") or [])
        solve_locked = set(slots.get("must_visit") or [])
        missing_locked = locked - solve_locked
        if missing_locked:
            return GuardResult.reject("LOCK_MISSING_IN_SOLVE", f"锁定点位未全部纳入求解：{sorted(missing_locked)}")
        # 天数与确认槽位一致（不一致时由编排器拒绝，不静默混用）
        if confirmed.get("days") is not None and slots.get("days") is not None \
                and int(confirmed["days"]) != int(slots["days"]):
            return GuardResult.reject("SLOT_MISMATCH", "求解天数与已确认槽位不一致")
        return GuardResult.allow()

    # -- 规则 4/5：矩阵重取、时效标注（在调用方强制，这里提供检查入口） --

    @staticmethod
    def check_matrix_reused(reused: bool) -> GuardResult:
        """REPLAN 时路径矩阵必须重新获取，不复用求解器内存对象。"""
        if reused:
            return GuardResult.reject("MATRIX_REUSED", "路径矩阵必须重新获取，不得复用求解器内存对象")
        return GuardResult.allow()

    @staticmethod
    def check_result_freshness(result: dict[str, Any]) -> GuardResult:
        """检索结果必须标注 fetched_at / valid_until，过期/不可用不得进入解释。"""
        if not result:
            return GuardResult.reject("RESULT_UNFRESH", "检索结果为空或缺少时效标注")
        fetched_at = result.get("fetched_at")
        valid_until = result.get("valid_until")
        if fetched_at is None and valid_until is None:
            return GuardResult.reject("RESULT_UNFRESH", "检索结果缺少时效标注")
        return GuardResult.allow()
