"""类型化错误体系与全局处理器（§7.1 错误信封 / §7.2 错误码）。

SOLVER_INFEASIBLE、SOLVER_TIMEOUT、FACT_EXPIRED 是业务态：HTTP 200 + warnings，
不当异常抛（由调用方走正常返回）。这里只定义真正的错误。
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import Request
from fastapi.responses import ORJSONResponse

# code -> (HTTP 状态, 用户可读消息)
ERROR_CATALOG: dict[str, tuple[int, str]] = {
    "AUTH_INVALID": (401, "登录状态无效或已过期"),
    "AUTH_FORBIDDEN": (403, "当前角色无权限执行此操作"),
    "GUEST_INVALID": (401, "游客令牌无效或已过期"),
    "ANON_QUOTA_EXCEEDED": (429, "今日匿名生成次数已达上限，请登录后使用"),
    "ANON_BUDGET_EXHAUSTED": (503, "匿名通道今日额度已用完，请登录后使用"),
    "VALIDATION_ERROR": (422, "请求参数校验失败"),
    "RATE_LIMITED": (429, "请求过于频繁，请稍后重试"),
    "LLM_TIMEOUT": (504, "行程已生成，解释暂不可用"),
    "LLM_UNAVAILABLE": (503, "解释服务暂时不可用，行程已保留"),
    "MAP_QUOTA_EXCEEDED": (503, "地图配额已耗尽，正在使用缓存与估算"),
    "IMPORT_SCHEMA_ERROR": (422, "导入格式错误"),
    "NOT_FOUND": (404, "资源不存在"),
    # ---- C2 局部重排契约（前端 errors.* 按 code 提示，不依赖 HTTP 状态）----
    "INVALID_DAY": (422, "目标日不存在"),
    "STOP_NOT_FOUND": (422, "站点不存在"),
    "POI_NOT_FOUND": (422, "点位不存在"),
    "POI_BLOCKED": (422, "该点位暂不可排程（依据不足或状态待确认）"),
    "SWAP_POI_NOT_FOUND": (422, "替换点位不存在"),
    "POI_EXISTS": (409, "该点位已在行程中"),
    "NO_WINDOW": (409, "该点位无可用时间窗"),
    "NO_FIT": (409, "当天没有可插入的时段"),
    "LOCKED_DAY_CONFLICT": (409, "该天已锁定，请先解锁后再调整"),
    "SESSION_STATE_CONFLICT": (409, "会话状态已变化，请刷新后重试"),
    "INTERNAL": (500, "服务内部错误"),
}


class ApiError(Exception):
    """业务错误。handler 统一转为信封响应。"""

    def __init__(self, code: str, message: str | None = None, details: dict[str, Any] | None = None) -> None:
        status, default_msg = ERROR_CATALOG.get(code, (500, "服务内部错误"))
        self.code = code
        self.status = status
        self.message = message or default_msg
        self.details = details
        super().__init__(self.message)


def error_envelope(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "request_id": f"req_{uuid.uuid4().hex[:12]}", "details": details or {}}}


async def api_error_handler(_: Request, exc: ApiError) -> ORJSONResponse:
    return ORJSONResponse(status_code=exc.status, content=error_envelope(exc.code, exc.message, exc.details))


async def unhandled_error_handler(_: Request, exc: Exception) -> ORJSONResponse:
    # 绝不返回堆栈或内部细节
    return ORJSONResponse(status_code=500, content=error_envelope("INTERNAL", ERROR_CATALOG["INTERNAL"][1]))
