"""guest 与 meta 接口：游客令牌、配置、健康检查（§7.3）。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_guest_id
from app.core.config import get_settings
from app.core.db import get_db, get_engine
from app.core.security import new_device_id, sign_guest_token

router = APIRouter(tags=["meta"])


@router.post("/guest/session")
def guest_session(request: Request) -> dict:
    # 限流（FIX-08）：按客户端 IP 每小时 10 次，防止刷游客令牌
    from app.core import ratelimit as rl
    from app.core.net import client_ip
    from app.core.ratelimit import check_rate_limit

    s = get_settings()
    check_rate_limit(rl.ip_key(client_ip(request), "hour"), s.guest_session_per_hour, 3600)

    device_id = new_device_id()
    return {"guest_token": sign_guest_token(device_id), "device_id": device_id}


@router.get("/meta/config")
def config() -> dict:
    s = get_settings()
    return {
        "locales": s.supported_locales,
        "rhythm": {"relaxed": {"poi_cap": 5, "walk_cap": 120}, "intensive": {"poi_cap": 8, "walk_cap": 240}},
        "anon": {"device_daily": s.anon_device_daily, "ip_daily": s.anon_ip_daily},
        "demo": s.app_env != "prod",
    }


@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict:
    pg_ok = False
    try:
        db.execute(text("SELECT 1"))
        pg_ok = True
    except Exception:
        pg_ok = False
    redis_ok = False
    try:
        import redis as redis_lib
        client = redis_lib.Redis.from_url(get_settings().redis_url, socket_connect_timeout=2)
        redis_ok = bool(client.ping())
    except Exception:
        redis_ok = False
    return {"status": "ok" if pg_ok and redis_ok else "degraded", "pg": pg_ok, "redis": redis_ok}


@router.get("/db-ping")
def db_ping() -> dict:
    """引擎连通性（不含会话依赖），供部署自检。"""
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}


def guest_id_dep() -> dict:
    return Depends(get_guest_id)
