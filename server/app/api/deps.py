"""鉴权依赖：Bearer 解析 + 角色守卫。游客令牌与用户令牌分开校验（§7.1）。

令牌验签失败/过期/类型不符一律转成鉴权错误（401 信封），不会以 500 暴露；
数据库异常不会被吞掉——它必须向上抛，否则 DB 故障会被误当成"游客"继续处理。
"""
from __future__ import annotations

import jwt
from fastapi import Depends, Header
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


def _decode(token: str, expected_typ: str, code: str) -> dict:
    """验签并校验令牌类型；解码类异常统一转成 `code` 对应的 401，不区分过期与伪造。"""
    try:
        return decode_token(token, expected_typ)
    except jwt.PyJWTError as exc:
        raise ApiError(code) from exc


def _decode_optional(token: str, expected_typ: str) -> dict | None:
    """同 `_decode`，但解码失败返回 None（供"access 不行再试 guest"的回退路径）。"""
    try:
        return decode_token(token, expected_typ)
    except jwt.PyJWTError:
        return None


def _user_id(payload: dict) -> int | None:
    """取整数 sub；格式异常按无效令牌处理。"""
    try:
        return int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        return None


def get_current_user(cred: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    payload = _decode(_credentials(cred), expected_typ="access", code="AUTH_INVALID")
    uid = _user_id(payload)
    user = db.get(User, uid) if uid is not None else None
    if user is None:
        raise ApiError("AUTH_INVALID")
    return user


def get_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise ApiError("AUTH_FORBIDDEN")
    return user


def get_guest_id(cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    """游客令牌：sub=guest:<device_id>（不建账号）。"""
    payload = _decode(_credentials(cred), expected_typ="guest", code="GUEST_INVALID")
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


def guest_id_from_header(x_guest_token: str | None = Header(default=None, alias="X-Guest-Token")) -> str | None:
    """从 X-Guest-Token 头解析游客身份（认领场景）。

    登录用户用 Authorization 带 access token，游客归属在独立的 X-Guest-Token 头里；
    此前只读 Bearer，导致带 access token 时 guest_id 恒为 None、认领必然 403。
    """
    if not x_guest_token:
        return None
    try:
        payload = decode_token(x_guest_token, expected_typ="guest")
    except jwt.PyJWTError:
        return None
    sub = str(payload.get("sub", ""))
    return sub.removeprefix("guest:") if sub.startswith("guest:") else None


def get_owner(cred: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> dict:
    """解析访问者身份：优先 access token，其次 guest token。

    返回 `{"user_id", "guest_id", "user"}`，供会话/行程等同时支持登录与匿名的接口复用。
    """
    if cred is None:
        raise ApiError("AUTH_INVALID", "缺少 Authorization 头")
    payload = _decode_optional(cred.credentials, expected_typ="access")
    if payload is not None:
        # 这里只兜令牌解码错误（上面已转成 None）；db.get 的异常必须向上抛，
        # 否则数据库故障会被静默降级成游客身份。
        uid = _user_id(payload)
        user = db.get(User, uid) if uid is not None else None
        if user is not None:
            return {"user_id": user.id, "guest_id": None, "user": user}
    try:
        gid = get_guest_id(cred)
        return {"user_id": None, "guest_id": gid, "user": None}
    except ApiError:
        raise ApiError("AUTH_INVALID") from None
