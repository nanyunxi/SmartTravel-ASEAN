"""阶段 1 · 记住我（决策 D5-A / D7）回归。

语义：
- `remember_me=True`  → refresh 有效期 `refresh_ttl_remember`（默认 30 天），前端存 localStorage；
- `remember_me=False` → refresh 有效期 `refresh_ttl`（默认 7 天），前端存 sessionStorage；
- 默认不勾（D7），且**不传字段时行为与改造前完全一致**（兼容性）。

本文件只测后端 TTL 语义与轮换保持；前端 localStorage/sessionStorage 分流由
`web/tools/check-remember-me.cjs` 做静态一致性检查。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import jwt  # noqa: E402
import pytest  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.security import decode_token, issue_refresh_token, refresh_remember_me  # noqa: E402


def _claims(token: str) -> dict:
    return jwt.decode(token, get_settings().app_secret, algorithms=["HS256"])


# ---------------- 签发 TTL ----------------


def test_remember_true_uses_long_ttl() -> None:
    """勾选「记住我」→ exp - iat == refresh_ttl_remember。"""
    s = get_settings()
    token, _jti = issue_refresh_token(1, remember_me=True)
    c = _claims(token)
    assert c["exp"] - c["iat"] == s.refresh_ttl_remember
    assert c["rmb"] is True


def test_remember_false_uses_default_ttl() -> None:
    """不勾选 → exp - iat == refresh_ttl（与改造前一致）。"""
    s = get_settings()
    token, _jti = issue_refresh_token(1, remember_me=False)
    c = _claims(token)
    assert c["exp"] - c["iat"] == s.refresh_ttl
    # 不写 rmb claim，保持旧 token 形状
    assert "rmb" not in c


def test_omitting_remember_keeps_legacy_behaviour() -> None:
    """不传 remember_me（旧调用方）→ 与改造前完全一致：7 天、无 rmb。"""
    s = get_settings()
    token, _jti = issue_refresh_token(1)
    c = _claims(token)
    assert c["exp"] - c["iat"] == s.refresh_ttl
    assert "rmb" not in c
    assert refresh_remember_me(token) is False


def test_explicit_ttl_overrides_remember() -> None:
    """显式传 ttl_s 时以 ttl_s 为准（供将来其它场景复用）。"""
    token, _jti = issue_refresh_token(1, ttl_s=1234, remember_me=True)
    c = _claims(token)
    assert c["exp"] - c["iat"] == 1234


# ---------------- 轮换保持语义（核心断言） ----------------


def test_rotation_keeps_remember_semantics() -> None:
    """用 remember token 轮换出的新 token，TTL 仍是 remember 值。

    这是本阶段最容易写错的地方：refresh 若调 `issue_refresh_token(user.id)`
    而不带 remember，用户勾了 30 天也会在第一次刷新后退回 7 天。
    """
    s = get_settings()
    old, _ = issue_refresh_token(7, remember_me=True)

    # 模拟 auth.refresh 的轮换逻辑
    rmb = refresh_remember_me(old)
    new, _ = issue_refresh_token(7, remember_me=rmb)

    c_old, c_new = _claims(old), _claims(new)
    assert c_new["exp"] - c_new["iat"] == s.refresh_ttl_remember
    assert c_new["exp"] - c_new["iat"] == c_old["exp"] - c_old["iat"]
    assert c_new["rmb"] is True


def test_rotation_keeps_non_remember_semantics() -> None:
    """不 remember 的 token 轮换后仍是 7 天，不会意外升级成 30 天。"""
    s = get_settings()
    old, _ = issue_refresh_token(7, remember_me=False)
    new, _ = issue_refresh_token(7, remember_me=refresh_remember_me(old))
    assert _claims(new)["exp"] - _claims(new)["iat"] == s.refresh_ttl
    assert "rmb" not in _claims(new)


def test_rotation_is_stable_across_multiple_hops() -> None:
    """连续轮换 3 次，语义仍不变（防止某次 hop 丢失 claim）。"""
    s = get_settings()
    token, _ = issue_refresh_token(9, remember_me=True)
    for _ in range(3):
        token, _ = issue_refresh_token(9, remember_me=refresh_remember_me(token))
    c = _claims(token)
    assert c["exp"] - c["iat"] == s.refresh_ttl_remember
    assert c["rmb"] is True


# ---------------- 边界 ----------------


def test_refresh_remember_me_on_garbage_returns_false() -> None:
    """无法解析的 token 一律按不记住处理，不抛异常。"""
    assert refresh_remember_me("not-a-token") is False
    assert refresh_remember_me("") is False


def test_remember_flag_does_not_leak_into_access_token() -> None:
    """access token 不应带 rmb（它与 refresh 语义无关）。"""
    from app.core.security import issue_access_token

    access = issue_access_token(1, "user")
    assert "rmb" not in _claims(access)
    # access 仍可正常解码
    assert decode_token(access, expected_typ="access")["sub"] == "1"


@pytest.mark.parametrize("remember", [True, False])
def test_session_payload_exposes_refresh_expires_in(remember: bool) -> None:
    """响应体新增 refresh_expires_in，值与签发 TTL 一致。"""
    from app.api.v1.auth import _refresh_ttl_of, _session_payload
    from app.models import User

    u = User(id=1, email="a@b.com", password_hash="x", role="user",
             display_name="A", locale="zh-CN", memory_enabled=True)
    token, _ = issue_refresh_token(1, remember_me=remember)
    payload = _session_payload(u, token, _refresh_ttl_of(remember))
    s = get_settings()
    expect = s.refresh_ttl_remember if remember else s.refresh_ttl
    assert payload["refresh_expires_in"] == expect
    # 既有字段形状不变
    assert set(payload) >= {"access_token", "expires_in", "user", "refresh_token"}
    assert payload["expires_in"] == s.access_ttl
