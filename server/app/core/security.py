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


def issue_refresh_token(user_id: int, ttl_s: int | None = None, *,
                        remember_me: bool = False) -> tuple[str, str]:
    """返回 (token, jti)。调用方必须把 jti 写入 users.refresh_jti，否则该 token 无法用于 refresh。

    `ttl_s`：refresh 的有效期秒数。为空时回落 `settings.refresh_ttl`（保持旧调用方行为不变）。

    `remember_me`：是否「记住我」。语义（决策 D5-A）：
    - True  → 30 天（`refresh_ttl_remember`），前端存 localStorage，关浏览器仍登录；
    - False → 7 天（`refresh_ttl`），前端存 sessionStorage，关标签页即失效。

    这个标志会被写进 JWT 的 `rmb` claim。原因：refresh 轮换时（auth.refresh）必须
    **保持同一语义**，否则用户勾了「记住我」，一次 refresh 后就退回 7 天。
    不写库是刻意的——「是否长期」本就是 token 的属性，不是用户资料的属性，
    也避免为此加一列与一次迁移。代价：用户改主意后旧 token 仍是旧语义，
    登出重登即可，可接受。
    """
    s = get_settings()
    now = int(time.time())
    if ttl_s is None:
        ttl_s = s.refresh_ttl_remember if remember_me else s.refresh_ttl
    jti = uuid.uuid4().hex
    payload: dict[str, Any] = {
        "sub": str(user_id), "typ": "refresh", "iat": now, "exp": now + ttl_s, "jti": jti,
    }
    if remember_me:
        # 只在为真时写，旧 token 不带该 claim，读侧按 False 处理（向后兼容）
        payload["rmb"] = True
    token = _encode(payload)
    return token, jti


def refresh_remember_me(token: str) -> bool:
    """读出 refresh token 里的「记住我」语义。解析失败或旧 token 一律按 False。

    只读 claim，不验签——调用方（auth.refresh）已先经 decode_token 验过签。
    """
    try:
        payload = jwt.decode(token, get_settings().app_secret, algorithms=["HS256"])
    except jwt.InvalidTokenError:
        return False
    return bool(payload.get("rmb"))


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
    now = int(time.time())
    return _encode({"sub": f"guest:{device_id}", "role": "guest", "typ": "guest", "iat": now, "exp": now + 86400})
