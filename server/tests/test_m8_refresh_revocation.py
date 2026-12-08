"""M8 安全修复 P0-1 / P2-8：refresh token 服务端吊销；鉴权依赖的异常边界。

不依赖 PG：用最小 Session 桩直接调用路由函数与依赖；令牌用真实 HS256 签发与验签。
"""
from __future__ import annotations

import time

import jwt
import pytest
import sqlalchemy.exc
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

from tests.m8_fakes import FakeSession

from app.api import deps
from app.api.v1 import auth
from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.security import issue_access_token, issue_refresh_token, sign_guest_token
from app.models import User

_PASSWORD = "pw123456"
_HASH = auth.hash_password(_PASSWORD)  # argon2 慢，整个模块只算一次


def _user(email: str = "u@example.com", role: str = "user") -> User:
    return User(id=7, email=email, role=role, password_hash=_HASH, locale="vi-VN")


def _jti_of(token: str) -> str:
    return jwt.decode(token, get_settings().app_secret, algorithms=["HS256"])["jti"]


def _login(db: FakeSession, user: User) -> str:
    return auth.login(auth.LoginIn(email=user.email, password=_PASSWORD), db)["refresh_token"]


def _refresh(token: str, db: FakeSession) -> dict:
    return auth.refresh(auth.RefreshIn(refresh_token=token), db)


# ---------------- P0-1：jti 落库 / 校验 / 吊销 ----------------

def test_login_persists_refresh_jti() -> None:
    """登录签发的 refresh token，其 jti 必须落库（旧实现把返回的 jti 直接丢弃）。"""
    user = _user()
    db = FakeSession(user)
    token = _login(db, user)
    assert user.refresh_jti
    assert user.refresh_jti == _jti_of(token)


def test_register_persists_refresh_jti() -> None:
    db = FakeSession()
    token = auth.register(auth.RegisterIn(email="New@Example.com", password="123456"), db)["refresh_token"]
    created = db.added[0]
    assert isinstance(created, User) and created.email == "new@example.com"
    assert created.refresh_jti == _jti_of(token)


def test_refresh_accepts_current_token_and_rotates() -> None:
    """FIX-07 轮换契约：/refresh 返回新 access token **和新的 refresh token**，
    且库中 jti 被替换——旧 refresh token 随即失效。"""
    user = _user()
    db = FakeSession(user)
    old = _login(db, user)
    old_jti = user.refresh_jti
    out = _refresh(old, db)
    assert out["access_token"] and out["expires_in"] == get_settings().access_ttl
    # 轮换：返回新 refresh token，且与旧的不同
    assert out.get("refresh_token") and out["refresh_token"] != old
    assert user.refresh_jti != old_jti
    assert out["user"]["id"] == user.id
    # 旧 token 再用即失效
    with pytest.raises(ApiError) as exc:
        _refresh(old, db)
    assert exc.value.code == "AUTH_INVALID"


def test_refresh_reuse_clears_jti() -> None:
    """盗用信号：用已被轮换掉的旧 token 刷新 → 401 且 jti 被清空（强制重新登录）。"""
    user = _user()
    db = FakeSession(user)
    old = _login(db, user)
    _refresh(old, db)                     # 第一次：轮换成功
    assert user.refresh_jti is not None
    with pytest.raises(ApiError):
        _refresh(old, db)                 # 第二次用旧 token：拒绝
    assert user.refresh_jti is None       # 并清空 jti


def test_logout_revokes_refresh_token() -> None:
    user = _user()
    db = FakeSession(user)
    token = _login(db, user)
    assert auth.logout(user, db) == {"ok": True}
    assert user.refresh_jti is None
    assert db.flushed >= 1
    with pytest.raises(ApiError) as exc:
        _refresh(token, db)
    assert exc.value.code == "AUTH_INVALID" and exc.value.status == 401


def test_logout_is_idempotent() -> None:
    user = _user()
    db = FakeSession(user)
    auth.logout(user, db)
    auth.logout(user, db)
    assert user.refresh_jti is None


def test_relogin_invalidates_previous_refresh_token() -> None:
    """每个账号同一时间只有一个有效 refresh token：在别处登录后，旧 token 立即失效。

    注意（FIX-07）：用旧 token 尝试刷新会触发盗用信号——除 401 外还会清空 jti，
    因此之后连"最新那个"也必须重新登录。这里验证的正是这个更严格的行为。
    """
    user = _user()
    db = FakeSession(user)
    first = _login(db, user)
    second = _login(db, user)
    assert first != second
    with pytest.raises(ApiError) as exc:
        _refresh(first, db)
    assert exc.value.code == "AUTH_INVALID"
    # 盗用信号：jti 已被清空，最新 token 也需重新登录
    assert user.refresh_jti is None
    with pytest.raises(ApiError):
        _refresh(second, db)


def test_relogin_keeps_latest_token_when_old_is_not_used() -> None:
    """只重新登录、不拿旧 token 试探时，最新 token 仍可正常刷新（不误伤）。"""
    user = _user()
    db = FakeSession(user)
    _login(db, user)
    second = _login(db, user)
    out = _refresh(second, db)
    assert out["user"]["id"] == user.id


def test_refresh_rejects_token_whose_jti_was_never_stored() -> None:
    """核心缺陷：旧实现只验签，任何签名正确但从未落库的 refresh token 都能换 access token。"""
    user = _user()
    db = FakeSession(user)
    forged, jti = issue_refresh_token(user.id)
    assert jti  # 签发接口一直有返回 jti，只是没人落库
    for stored in (None, "0" * 32):
        user.refresh_jti = stored
        with pytest.raises(ApiError) as exc:
            _refresh(forged, db)
        assert exc.value.code == "AUTH_INVALID"


@pytest.mark.parametrize("bad", ["not.a.jwt", "", "eyJhbGciOiJIUzI1NiJ9.e30."])
def test_refresh_rejects_malformed_token(bad: str) -> None:
    db = FakeSession(_user())
    with pytest.raises(ApiError) as exc:
        _refresh(bad, db)
    assert exc.value.code == "AUTH_INVALID"


def test_refresh_rejects_expired_token() -> None:
    user = _user()
    s = get_settings()
    now = int(time.time())
    expired = jwt.encode({"sub": str(user.id), "typ": "refresh", "iat": now - 100, "exp": now - 10, "jti": "old"}, s.app_secret, algorithm="HS256")
    user.refresh_jti = "old"
    with pytest.raises(ApiError) as exc:
        _refresh(expired, FakeSession(user))
    assert exc.value.code == "AUTH_INVALID"


def test_refresh_rejects_access_token_and_unknown_user() -> None:
    user = _user()
    access = issue_access_token(user.id, "user")
    with pytest.raises(ApiError):  # typ 不符
        _refresh(access, FakeSession(user))
    user.refresh_jti = "abc"
    other, _ = issue_refresh_token(999)  # 指向不存在的用户
    with pytest.raises(ApiError):
        _refresh(other, FakeSession(user))


# ---------------- P2-8：鉴权依赖的异常边界 ----------------

def _bearer(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def _token(payload: dict) -> str:
    return jwt.encode(payload, get_settings().app_secret, algorithm="HS256")


def test_get_owner_does_not_downgrade_db_failure_to_guest() -> None:
    """旧实现的裸 except 会吞掉数据库异常并把请求当成游客；现在必须向上抛。"""
    class BrokenDB:
        def get(self, *args, **kwargs):
            raise sqlalchemy.exc.OperationalError("SELECT 1", {}, Exception("connection refused"))

    access = issue_access_token(7, "user")
    with pytest.raises(sqlalchemy.exc.OperationalError):
        deps.get_owner(_bearer(access), BrokenDB())


def test_get_owner_still_falls_back_to_guest_for_unusable_access_token() -> None:
    """令牌解码类问题仍走原有回退：access 不行就按 guest token 解析。"""
    guest = sign_guest_token("device-1")
    owner = deps.get_owner(_bearer(guest), FakeSession())
    assert owner == {"user_id": None, "guest_id": "device-1", "user": None}
    # 签名正确但用户已被删除：同样回退到 guest 解析，而不是 500
    deleted = issue_access_token(404, "user")
    with pytest.raises(ApiError) as exc:
        deps.get_owner(_bearer(deleted), FakeSession())
    assert exc.value.code == "AUTH_INVALID"


def test_get_owner_rejects_garbage_token() -> None:
    with pytest.raises(ApiError) as exc:
        deps.get_owner(_bearer("garbage"), FakeSession())
    assert exc.value.code == "AUTH_INVALID"
    with pytest.raises(ApiError):
        deps.get_owner(None, FakeSession())


def test_optional_guest_id_ignores_expired_guest_token() -> None:
    """认领场景：游客令牌过期不应 500，按"没带游客身份"处理。"""
    s = get_settings()
    now = int(time.time())
    expired = _token({"sub": "guest:device-1", "role": "guest", "typ": "guest", "iat": now - 90000, "exp": now - 10})
    assert deps.optional_guest_id(_bearer(expired)) is None


@pytest.fixture
def client():
    from app.main import app

    db = FakeSession(_user())
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_http_expired_access_token_is_401_not_500(client) -> None:
    """实测过的缺陷：过期/伪造的 access token 过去落到兜底处理器返回 500。"""
    now = int(time.time())
    expired = _token({"sub": "7", "role": "user", "typ": "access", "iat": now - 7200, "exp": now - 10, "jti": "x"})
    for bad in (expired, "not.a.jwt"):
        r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bad}"})
        assert r.status_code == 401, r.text
        assert r.json()["error"]["code"] == "AUTH_INVALID"
        # 信封里的 request_id 与响应头一致，便于按 ID 查日志
        assert r.json()["error"]["request_id"] == r.headers["X-Request-ID"]


def test_http_valid_token_still_reaches_database(client) -> None:
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {issue_access_token(7, 'user')}"})
    assert r.status_code == 200 and r.json()["email"] == "u@example.com"


def test_http_owner_endpoints_reject_garbage_token(client) -> None:
    """走 get_owner 的会话接口：垃圾令牌是 401，而不是 500。"""
    r = client.get("/api/v1/conversations", headers={"Authorization": "Bearer garbage"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "AUTH_INVALID"
