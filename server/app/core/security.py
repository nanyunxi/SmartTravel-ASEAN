"""JWT 与 argon2id 密码哈希（§3：access 2h + refresh 7d）。

- access token 无状态，到期前无法吊销（TTL 短）。
- refresh token 服务端可吊销：签发时返回 jti，由 auth 登录/注册写入 `users.refresh_jti`；
  refresh 只接受与库中 jti 一致的 token，logout 清空该列即立即使其失效。
  每个账号同一时间只有一个有效 refresh token（在别处登录会让旧的失效）。
"""
from __future__ import annotations

import secrets
import time
import uuid
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app.core.config import get_settings

_hasher = PasswordHasher()


def hash_password(plain: str) -> str:
    return _hasher.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, plain)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def _encode(payload: dict[str, Any]) -> str:
    return jwt.encode(payload, get_settings().app_secret, algorithm="HS256")


def _decode(token: str) -> dict[str, Any]:
    return jwt.decode(token, get_settings().app_secret, algorithms=["HS256"])


def issue_access_token(user_id: int, role: str) -> str:
    s = get_settings()
    now = int(time.time())
    return _encode({"sub": str(user_id), "role": role, "typ": "access", "iat": now, "exp": now + s.access_ttl, "jti": uuid.uuid4().hex})


def issue_refresh_token(user_id: int) -> tuple[str, str]:
    """返回 (token, jti)。调用方必须把 jti 写入 users.refresh_jti，否则该 token 无法用于 refresh。"""
    s = get_settings()
    now = int(time.time())
    jti = uuid.uuid4().hex
    token = _encode({"sub": str(user_id), "typ": "refresh", "iat": now, "exp": now + s.refresh_ttl, "jti": jti})
    return token, jti


def decode_token(token: str, expected_typ: str) -> dict[str, Any]:
    payload = _decode(token)
    if payload.get("typ") != expected_typ:
        raise jwt.InvalidTokenError("token type mismatch")
    return payload


def new_share_token() -> str:
    """16 位随机分享令牌（§6.2 itineraries.share_token）。"""
    return secrets.token_urlsafe(12)[:16]


def new_device_id() -> str:
    return uuid.uuid4().hex


def sign_guest_token(device_id: str) -> str:
    """游客令牌：sub=guest:<device_id>，24h 过期，不建账号（§7.1）。"""
    s = get_settings()
    now = int(time.time())
    return _encode({"sub": f"guest:{device_id}", "role": "guest", "typ": "guest", "iat": now, "exp": now + 86400})
