"""auth 接口：注册 / 登录 / 刷新 / 吊销 / 当前用户（§7.3）。

refresh token 可服务端吊销：登录/注册签发时把 jti 写入 `users.refresh_jti`，
refresh 只接受与库中 jti 一致的 token，logout 清空该列。
每个账号同一时间只有一个有效 refresh token——在别处登录会让旧设备的 refresh token 失效。

**refresh 轮换（FIX-07）**：`/auth/refresh` 在 jti 校验通过后签发**新的** refresh token
并覆盖 `users.refresh_jti`，响应体带回新 `refresh_token`。轮换语义：
- 旧前端不读取新 refresh_token 不受影响（它仍可用当前这个再刷一次，但那次之后旧值失效）；
- 旧 refresh token 在下一次任何 refresh 后立即失效（因为库中 jti 已被替换）；
- 收到与库中 jti 不一致的 refresh token（疑似盗用/旧设备）时，除 401 外**清空 jti**，
  强制该账号重新登录（不记录令牌内容，只记事件）。
"""
from __future__ import annotations

import logging
import re
from datetime import UTC, datetime

import jwt
from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.logging import log
from app.core.security import (
    hash_password,
    issue_access_token,
    issue_refresh_token,
    refresh_remember_me,
    verify_password,
)
from app.models import User

logger = logging.getLogger("zhiyou.auth")

router = APIRouter(prefix="/auth", tags=["auth"])
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LOCALES = {"zh-CN", "vi-VN", "en", "th-TH"}


def _refresh_ttl_of(remember_me: bool) -> int:
    """本次签发的 refresh 实际 TTL（秒），供响应体 `refresh_expires_in` 使用。"""
    s = get_settings()
    return s.refresh_ttl_remember if remember_me else s.refresh_ttl


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6)
    locale: str = "vi-VN"
    display_name: str = ""
    # 「记住我」：可选、默认 False（决策 D7：安全默认）。
    # 不传时行为与改造前完全一致（refresh_ttl = 7d），保证旧客户端不受影响。
    remember_me: bool = False


class LoginIn(BaseModel):
    email: EmailStr
    password: str
    remember_me: bool = False


class RefreshIn(BaseModel):
    refresh_token: str


def _session_payload(user: User, refresh_token: str | None = None,
                     refresh_ttl_s: int | None = None) -> dict:
    s = get_settings()
    data: dict = {
        "access_token": issue_access_token(user.id, user.role),
        "expires_in": s.access_ttl,
        "user": {"id": user.id, "email": user.email, "role": user.role, "display_name": user.display_name, "locale": user.locale, "memory_enabled": user.memory_enabled},
    }
    if refresh_token:
        data["refresh_token"] = refresh_token
        # 新增字段（可选，不破坏既有形状）：refresh 的实际有效期秒数，
        # 供前端展示「保持登录 30 天」这类文案。
        data["refresh_expires_in"] = refresh_ttl_s if refresh_ttl_s is not None else s.refresh_ttl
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
    try:
        db.flush()
    except IntegrityError:
        # 并发注册同一邮箱：上面的 ilike 预查存在 TOCTOU 窗口，唯一约束才是最终防线。
        # 不捕获会变成 500（FIX-13）。
        db.rollback()
        raise ApiError("EMAIL_TAKEN", "该邮箱已注册") from None
    refresh, jti = issue_refresh_token(user.id, remember_me=body.remember_me)
    user.refresh_jti = jti
    return _session_payload(user, refresh, _refresh_ttl_of(body.remember_me))


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)) -> dict:
    user = db.query(User).filter(User.email.ilike(body.email)).first()
    if user is None or not verify_password(body.password, user.password_hash):
        raise ApiError("AUTH_INVALID", "邮箱或密码不正确")
    user.last_login_at = datetime.now(UTC)
    refresh, jti = issue_refresh_token(user.id, remember_me=body.remember_me)
    user.refresh_jti = jti
    return _session_payload(user, refresh, _refresh_ttl_of(body.remember_me))


@router.post("/refresh")
def refresh(body: RefreshIn, db: Session = Depends(get_db)) -> dict:
    from app.core.security import decode_token
    try:
        payload = decode_token(body.refresh_token, expected_typ="refresh")
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, TypeError, ValueError):
        raise ApiError("AUTH_INVALID", "refresh token 无效或已过期") from None
    user = db.get(User, user_id)
    # 服务端吊销：只接受与库中 jti 一致的 token（已登出 / 已在别处重新登录的旧 token 在此被拒）
    if user is None or not user.refresh_jti:
        raise ApiError("AUTH_INVALID", "refresh token 无效或已过期")
    if user.refresh_jti != payload.get("jti"):
        # 盗用信号：该 token 已被新登录替换或已轮换。清空 jti 强制重新登录（不记录令牌内容）
        user.refresh_jti = None
        # 必须 commit 而非 flush：get_db 在端点抛异常时会 rollback，
        # flush 出来的撤销会被一起回滚，盗用检测等于没做。
        db.commit()
        log(logger, logging.WARNING, "refresh_token_reuse", user_id=user.id)
        raise ApiError("AUTH_INVALID", "refresh token 无效或已过期")

    # 轮换：签发新 refresh token 并覆盖 jti，旧 token 立即失效。
    # **必须沿用原 token 的「记住我」语义**（决策 D5-A）：否则用户勾了 30 天，
    # 一次 refresh 后就退回 7 天，等于「记住我」只生效到第一次刷新。
    rmb = refresh_remember_me(body.refresh_token)
    new_refresh, new_jti = issue_refresh_token(user.id, remember_me=rmb)
    user.refresh_jti = new_jti
    return _session_payload(user, new_refresh, _refresh_ttl_of(rmb))


@router.post("/logout")
def logout(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    # 清空 jti 即吊销该账号当前签发的 refresh token；access token 无状态，仍有效至自然过期（2h）
    user.refresh_jti = None
    db.flush()
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(get_current_user)) -> dict:
    return _user_out(user)


def _user_out(user: User) -> dict:
    return {"id": user.id, "email": user.email, "role": user.role, "display_name": user.display_name,
            "locale": user.locale, "memory_enabled": user.memory_enabled}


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
    return _user_out(user)
