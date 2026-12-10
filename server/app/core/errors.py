"""类型化错误体系与全局处理器（§7.1 错误信封 / §7.2 错误码）。

SOLVER_INFEASIBLE、SOLVER_TIMEOUT、FACT_EXPIRED 是业务态：HTTP 200 + warnings，
不当异常抛（由调用方走正常返回）。这里只定义真正的错误。
"""
from __future__ import annotations

import logging
import traceback
import uuid
from typing import Any

from fastapi import Request
from fastapi.responses import ORJSONResponse

from app.core.logging import log, request_id_var

logger = logging.getLogger("zhiyou.errors")

# code -> (HTTP 状态, 用户可读消息)
ERROR_CATALOG: dict[str, tuple[int, str]] = {
    "AUTH_INVALID": (401, "登录状态无效或已过期"),
    "AUTH_FORBIDDEN": (403, "当前角色无权限执行此操作"),
    "GUEST_INVALID": (401, "游客令牌无效或已过期"),
    "ANON_QUOTA_EXCEEDED": (429, "今日匿名生成次数已达上限，请登录后使用"),
    "ANON_BUDGET_EXHAUSTED": (503, "匿名通道今日额度已用完，请登录后使用"),
    "VALIDATION_ERROR": (422, "请求参数校验失败"),
    "EMAIL_TAKEN": (409, "该邮箱已注册"),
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
    "SCOPE_VIOLATION": (403, "工具调用超出本轮作用域"),
    "INVALID_CHANGE_TYPE": (422, "变更类型非法"),
    "INFEASIBLE": (409, "当前约束下无可行方案，请调整条件后重试"),
    "INTERNAL": (500, "服务内部错误"),
    # 求解阶段的未预期异常。与 INTERNAL 分开是为了让前端能给"可重试"的专属文案，
    # 而不是笼统的"生成中断"——用户至少知道这是求解器出错、可以再试一次。
    "SOLVER_ERROR": (500, "行程求解出错，请重试"),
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


def error_envelope(code: str, message: str, details: dict[str, Any] | None = None, request_id: str | None = None) -> dict[str, Any]:
    """固定信封。处理器会传入本次请求的 ID，使响应体里的 request_id 与响应头 X-Request-ID、日志一致。"""
    return {"error": {"code": code, "message": message, "request_id": request_id or f"req_{uuid.uuid4().hex[:12]}", "details": details or {}}}


def _request_id(request: Request | None) -> str:
    """本次请求的 ID：优先请求 ID 中间件挂在 request.state 上的值，其次客户端透传的头，最后新生成。"""
    rid = ""
    if request is not None:
        rid = getattr(request.state, "request_id", "") or request.headers.get("X-Request-ID") or ""
    if not rid or rid == "-":
        rid = request_id_var.get()
    return rid if rid and rid != "-" else f"req_{uuid.uuid4().hex[:12]}"


def _route_path(request: Request) -> str:
    """记路由模板（如 /api/v1/share/{token}）而不是实际路径，避免把路径里的令牌写进日志。"""
    route = request.scope.get("route")
    return getattr(route, "path", None) or request.url.path


def _app_frames(exc: BaseException, limit: int = 8) -> list[str]:
    """应用代码内的栈帧位置（文件:行 函数名）。

    不含局部变量与异常消息：数据库异常的消息里会带 SQL 参数（邮箱、口令哈希等）。
    """
    frames: list[str] = []
    for fs in traceback.extract_tb(exc.__traceback__):
        name = fs.filename.replace("\\", "/")
        if "/app/" in name:
            frames.append(f"{name.split('/app/', 1)[1]}:{fs.lineno} {fs.name}")
    if not frames:  # 异常不经过应用代码（如中间件层）时，至少给出最内层位置
        last = traceback.extract_tb(exc.__traceback__)[-1:]
        frames = [f"{fs.filename}:{fs.lineno} {fs.name}" for fs in last]
    return frames[-limit:]


async def api_error_handler(request: Request, exc: ApiError) -> ORJSONResponse:
    return ORJSONResponse(status_code=exc.status, content=error_envelope(exc.code, exc.message, exc.details, request_id=_request_id(request)))


async def unhandled_error_handler(request: Request, exc: Exception) -> ORJSONResponse:
    # 绝不返回堆栈或内部细节；细节只进结构化日志，request_id 与响应体/响应头可互查
    rid = _request_id(request)
    log(logger, logging.ERROR, "unhandled_exception", request_id=rid, method=request.method,
        path=_route_path(request), error=type(exc).__name__, trace=_app_frames(exc))
    return ORJSONResponse(
        status_code=500,
        content=error_envelope("INTERNAL", ERROR_CATALOG["INTERNAL"][1], request_id=rid),
        headers={"X-Request-ID": rid},
    )
