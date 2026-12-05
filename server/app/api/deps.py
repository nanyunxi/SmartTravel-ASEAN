"""鉴权依赖：Bearer 解析 + 角色守卫。游客令牌与用户令牌分开校验（§7.1）。"""
from __future__ import annotations

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.errors import ApiError
from app.core.security import decode_token
from app.models import User

bearer = HTTPBearer(auto_error=False)


def _credentials(cred: HTTPAuthorizationCredentials | None) -> str:
    if cred is None:
        raise ApiError("AUTH_INVALID", "缺少 Authorization 头")
    return cred.credentials


def get_current_user(cred: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    payload = decode_token(_credentials(cred), expected_typ="access")
    user = db.get(User, int(payload["sub"]))
    if user is None:
        raise ApiError("AUTH_INVALID")
    return user


def get_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise ApiError("AUTH_FORBIDDEN")
    return user


def get_guest_id(cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    """游客令牌：sub=guest:<device_id>（不建账号）。"""
    payload = decode_token(_credentials(cred), expected_typ="guest")
    sub = str(payload.get("sub", ""))
    if not sub.startswith("guest:"):
        raise ApiError("GUEST_INVALID")
    return sub.removeprefix("guest:")


def optional_guest_id(cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str | None:
    """可选的游客身份：无游客令牌时返回 None，不抛错（认领场景用户可能只带 access token）。"""
    if cred is None:
        return None
    try:
        return get_guest_id(cred)
    except ApiError:
        return None


def get_owner(cred: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> dict:
    """解析访问者身份：优先 access token，其次 guest token。

    返回 `{"user_id", "guest_id", "user"}`，供会话/行程等同时支持登录与匿名的接口复用。
    """
    if cred is None:
        raise ApiError("AUTH_INVALID", "缺少 Authorization 头")
    try:
        payload = decode_token(cred.credentials, expected_typ="access")
        user = db.get(User, int(payload["sub"]))
        if user is not None:
            return {"user_id": user.id, "guest_id": None, "user": user}
    except Exception:
        pass
    try:
        gid = get_guest_id(cred)
        return {"user_id": None, "guest_id": gid, "user": None}
    except ApiError:
        raise ApiError("AUTH_INVALID") from None
