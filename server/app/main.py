"""FastAPI 应用组装（M1 范围）。

- 启动即校验配置（config 导入时快速失败）
- 全局错误处理器输出固定信封（§7.1/§7.2）
- /api/v1 前缀；/health、/meta/config、/guest/session 公开
"""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import ORJSONResponse

from app.api.v1 import admin, auth, chat, facts, itinerary, meta, share
from app.core.config import get_settings
from app.core.errors import ApiError, api_error_handler, unhandled_error_handler
from app.core.logging import request_id_var, setup_logging

logger = logging.getLogger("zhiyou.main")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()  # 缺配置在此处快速失败
    setup_logging()
    logger.info("startup", extra={"extra_fields": {"env": settings.app_env, "locales": settings.supported_locales}})
    yield
    # FIX-16：关闭 LLM 模型缓存持有的 httpx 连接池，避免 Unclosed client session 告警
    try:
        from app.llm import agent as llm_agent

        await llm_agent.aclose()
    except Exception as exc:  # 关闭失败不应阻断进程退出
        logger.warning("llm_client_close_failed", extra={"extra_fields": {"err": str(exc)}})
    logger.info("shutdown")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="智游东盟 API", version="1.0.0", default_response_class=ORJSONResponse, lifespan=lifespan)
    # FIX-20：Starlette 的 add_exception_handler 声明为 Callable[[Request, Exception], ...]，
    # 而 api_error_handler 精确收窄到 ApiError（运行时按注册类型分发，收窄是安全的、
    # 也是本意：只有 ApiError 才走这条分支）。这里的 type: ignore 只针对该协变差异，
    # 不掩盖其他类型问题——签名改宽会丢失 ApiError 的字段访问，故不改签名。
    app.add_exception_handler(ApiError, api_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_error_handler)

    # CORS（FIX-18）：默认关闭；CORS_ORIGINS 逗号分隔显式放行。
    # 非 prod 且未配置时放行 Vite 开发服务器，便于本地前后端分离调试。
    origins = [o.strip() for o in (settings.cors_origins or "").split(",") if o.strip()]
    if not origins and settings.app_env != "prod":
        origins = ["http://localhost:5173"]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=False,  # 令牌走 Authorization 头，不用 cookie
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Request-ID"],
        )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        import re
        import uuid
        # FIX-18：外部传入的 X-Request-ID 只接受安全字符集且长度 ≤64，
        # 不合法则重新生成——避免把注入内容回显进响应头与日志。
        incoming = request.headers.get("X-Request-ID")
        if incoming and len(incoming) <= 64 and re.fullmatch(r"[A-Za-z0-9_\-]+", incoming):
            rid = incoming
        else:
            rid = f"req_{uuid.uuid4().hex[:12]}"
        request_id_var.set(rid)
        # 同时挂到 request.state：未处理异常由最外层 ServerErrorMiddleware 处理，看不到本协程上下文里的 contextvar
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        return response

    prefix = "/api/v1"
    app.include_router(auth.router, prefix=prefix)
    app.include_router(meta.router, prefix=prefix)
    app.include_router(chat.router, prefix=prefix)
    app.include_router(facts.router, prefix=prefix)
    app.include_router(itinerary.router, prefix=prefix)
    app.include_router(share.router, prefix=prefix)
    app.include_router(admin.router, prefix=prefix)
    return app


app = create_app()
