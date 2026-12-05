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
    logger.info("shutdown")


def create_app() -> FastAPI:
    app = FastAPI(title="智游东盟 API", version="1.0.0", default_response_class=ORJSONResponse, lifespan=lifespan)
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        import uuid
        rid = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:12]}"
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
