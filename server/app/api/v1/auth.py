"""auth 接口：注册 / 登录 / 刷新 / 吊销 / 当前用户（§7.3）。"""
from __future__ import annotations

import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.security import hash_password, issue_access_token, issue_refresh_token, verify_password
from app.models import User

router = APIRouter(prefix="/auth", tags=["auth"])
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LOCALES = {"zh-CN", "vi-VN", "en", "th-TH"}


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6)
    locale: str = "vi-VN"
    display_name: str = ""


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class RefreshIn(BaseModel):
    refresh_token: str


def _session_payload(user: User, refresh_token: str | None = None) -> dict:
    s = get_settings()
    data: dict = {
        "access_token": issue_access_token(user.id, user.role),
        "expires_in": s.access_ttl,
        "user": {"id": user.id, "email": user.email, "role": user.role, "display_name": user.display_name, "locale": user.locale, "memory_enabled": user.memory_enabled},
    }
    if refresh_token:
        data["refresh_token"] = refresh_token
    return data


@router.post("/register")
def register(body: RegisterIn, db: Session = Depends(get_db)) -> dict:
    if not _EMAIL_RE.match(body.email):
        raise ApiError("VALIDATION_ERROR", "邮箱格式不正确")
    if body.locale not in LOCALES:
        raise ApiError("VALIDATION_ERROR", "不支持的语言")
    if db.query(User).filter(User.email.ilike(body.email)).first():
        raise ApiError("VALIDATION_ERROR", "该邮箱已注册")
    user = User(email=body.email.lower(), password_hash=hash_password(body.password), role="user",
                display_name=body.display_name or body.email.split("@")[0], locale=body.locale)
    db.add(user)
    db.flush()
    refresh, _jti = issue_refresh_token(user.id)  # jti 落库见 M3 会话模块
    return _session_payload(user, refresh)


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)) -> dict:
    user = db.query(User).filter(User.email.ilike(body.email)).first()
    if user is None or not verify_password(body.password, user.password_hash):
        raise ApiError("AUTH_INVALID", "邮箱或密码不正确")
    user.last_login_at = datetime.now(UTC)
    refresh, _jti = issue_refresh_token(user.id)
    return _session_payload(user, refresh)


@router.post("/refresh")
def refresh(body: RefreshIn, db: Session = Depends(get_db)) -> dict:
    from app.core.security import decode_token
    try:
        payload = decode_token(body.refresh_token, expected_typ="refresh")
    except Exception:
        raise ApiError("AUTH_INVALID", "refresh token 无效或已过期") from None
    user = db.get(User, int(payload["sub"]))
    if user is None:
        raise ApiError("AUTH_INVALID")
    return _session_payload(user)


@router.post("/logout")
def logout(user: User = Depends(get_current_user)) -> dict:
    # refresh 吊销在 M3 会话模块落库后生效；本阶段无状态 JWT 仅前端清持
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(get_current_user)) -> dict:
    return {"id": user.id, "email": user.email, "role": user.role, "display_name": user.display_name, "locale": user.locale, "memory_enabled": user.memory_enabled}


class PatchMeIn(BaseModel):
    locale: str | None = None
    display_name: str | None = None
    memory_enabled: bool | None = None


@router.patch("/me")
def patch_me(body: PatchMeIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    if body.locale is not None:
        if body.locale not in LOCALES:
            raise ApiError("VALIDATION_ERROR", "不支持的语言")
        user.locale = body.locale
    if body.display_name is not None:
        user.display_name = body.display_name
    if body.memory_enabled is not None:
        user.memory_enabled = body.memory_enabled
    return me.__wrapped__(user, db) if hasattr(me, "__wrapped__") else {"id": user.id, "email": user.email, "role": user.role, "display_name": user.display_name, "locale": user.locale, "memory_enabled": user.memory_enabled}
