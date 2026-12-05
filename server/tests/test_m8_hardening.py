"""M8 安全修复 P1-4 / P1-5 / P1-6 / P1-7 / P2-9：分享撤销、APP_SECRET 占位符、演示账号口令、
时区口径、未处理异常的结构化日志。

不依赖 PG / Redis：路由函数直接调用 + Session 桩；需要走 HTTP 的用例覆盖 get_db 依赖。
"""
from __future__ import annotations

import ast
import contextlib
import io
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app
from tests.m8_fakes import ControllableClock, FakeSession

from app.api.v1 import auth, share
from app.core import clock, config, errors, seed
from app.core.db import get_db
from app.core.errors import ApiError
from app.core.logging import JsonFormatter, log
from app.core.security import verify_password
from app.integrations import amap
from app.models import Itinerary, User

APP_ROOT = Path(app.__file__).parent
OLD_TOKEN = "tok-ABCDEFGHIJKLMNOP"


def _user(user_id: int = 7, role: str = "user") -> User:
    return User(id=user_id, email=f"u{user_id}@example.com", role=role, password_hash="x", locale="vi-VN")


def _itinerary(user_id: int | None = 7, token: str | None = OLD_TOKEN) -> Itinerary:
    return Itinerary(id=5, user_id=user_id, guest_id=None if user_id else "device-1", locale="vi-VN", title="t",
                     request_json={}, plan_json={"days": [{"day_index": 1, "date": "2026-12-06", "stops": []}]},
                     status="validated", solver_stats={}, validator_report={}, facts_snapshot=[], share_token=token, version=1)


# ---------------- P1-4：分享链接可更新 / 可撤销 ----------------

def test_owner_reads_share_status() -> None:
    out = share.get_share(5, FakeSession(_itinerary()), _user())
    assert out == {"itinerary_id": 5, "shared": True, "share_token": OLD_TOKEN, "share_path": f"/share/{OLD_TOKEN}"}
    unshared = share.get_share(5, FakeSession(_itinerary(token=None)), _user())
    assert unshared == {"itinerary_id": 5, "shared": False, "share_token": None, "share_path": None}


def test_update_share_rotates_token_and_kills_old_link() -> None:
    """更新分享 = 换发令牌：旧链接立即 404，新链接可读。"""
    it = _itinerary()
    db = FakeSession(it)
    assert share.get_shared(OLD_TOKEN, db)["itinerary_id"] == 5
    out = share.update_share(5, db, _user())
    assert out["share_token"] != OLD_TOKEN and len(out["share_token"]) == 16
    assert it.share_token == out["share_token"]
    assert share.get_shared(out["share_token"], db)["itinerary_id"] == 5
    with pytest.raises(ApiError) as exc:
        share.get_shared(OLD_TOKEN, db)
    assert exc.value.code == "NOT_FOUND" and exc.value.status == 404


def test_revoke_share_invalidates_link_and_is_idempotent() -> None:
    it = _itinerary()
    db = FakeSession(it)
    assert share.revoke_share(5, db, _user())["shared"] is False
    assert it.share_token is None
    with pytest.raises(ApiError) as exc:
        share.get_shared(OLD_TOKEN, db)
    assert exc.value.code == "NOT_FOUND"
    assert share.revoke_share(5, db, _user())["shared"] is False      # 重复撤销不报错


def test_update_share_creates_link_for_unshared_itinerary() -> None:
    out = share.update_share(5, FakeSession(_itinerary(token=None)), _user())
    assert out["shared"] is True and out["share_path"].startswith("/share/")


def test_share_management_requires_login_owner() -> None:
    """他人、以及任何登录用户对游客行程，都不能查看/更新/撤销分享。"""
    for call in (share.get_share, share.update_share, share.revoke_share):
        with pytest.raises(ApiError) as exc:
            call(5, FakeSession(_itinerary(user_id=7)), _user(user_id=8))
        assert exc.value.code == "AUTH_FORBIDDEN" and exc.value.status == 403
        with pytest.raises(ApiError):
            call(5, FakeSession(_itinerary(user_id=None)), _user())


def test_shared_view_returns_live_plan_not_snapshot() -> None:
    """实际语义是实时联动：行程改动会体现在已分享链接上（share.py 说明与此一致，不再声称快照化）。"""
    it = _itinerary()
    db = FakeSession(it)
    assert share.get_shared(OLD_TOKEN, db)["version"] == 1
    it.plan_json = {"days": [{"day_index": 1, "date": "2026-12-06", "stops": [{"seq": 1}]}]}
    it.version = 2
    assert share.get_shared(OLD_TOKEN, db)["version"] == 2
    assert share.get_shared(OLD_TOKEN, db)["plan"] == it.plan_json
    assert "不是快照" in share.__doc__ and "返回生成时的 plan_json" not in share.__doc__


def test_share_routes_registered() -> None:
    from app.main import app as fastapi_app

    routes = {(m, r.path) for r in fastapi_app.routes if hasattr(r, "methods") for m in r.methods}
    for method in ("GET", "POST", "DELETE"):
        assert (method, "/api/v1/itineraries/{itinerary_id}/share") in routes, method


def test_http_share_lifecycle() -> None:
    """走完整 HTTP 栈：未登录 401 → 换发 → 旧链接 404 → 撤销 → 新链接也 404。"""
    from app.main import app as fastapi_app
    from app.core.security import issue_access_token

    it = _itinerary()
    fastapi_app.dependency_overrides[get_db] = lambda: FakeSession(it, _user())
    headers = {"Authorization": f"Bearer {issue_access_token(7, 'user')}"}
    try:
        client = TestClient(fastapi_app)
        assert client.get("/api/v1/share/" + OLD_TOKEN).status_code == 200
        assert client.get("/api/v1/itineraries/5/share").status_code == 401          # 未登录
        assert client.delete("/api/v1/itineraries/5/share").status_code == 401
        rotated = client.post("/api/v1/itineraries/5/share", headers=headers)
        assert rotated.status_code == 200 and rotated.json()["shared"] is True
        new_token = rotated.json()["share_token"]
        assert new_token != OLD_TOKEN
        assert client.get("/api/v1/share/" + OLD_TOKEN).status_code == 404           # 旧链接失效
        assert client.get("/api/v1/share/" + new_token).status_code == 200
        status = client.get("/api/v1/itineraries/5/share", headers=headers).json()
        assert status["share_token"] == new_token and status["share_path"] == f"/share/{new_token}"
        revoked = client.delete("/api/v1/itineraries/5/share", headers=headers)
        assert revoked.status_code == 200
        assert revoked.json() == {"itinerary_id": 5, "shared": False, "share_token": None, "share_path": None}
        assert client.get("/api/v1/share/" + new_token).status_code == 404           # 撤销后不可读
    finally:
        fastapi_app.dependency_overrides.pop(get_db, None)


# ---------------- P1-5：APP_SECRET 占位符 ----------------

@pytest.mark.parametrize("secret", [
    "changeme-32-bytes-random",            # deploy/.env.example 的模板值
    "ChangeMe-32-Bytes-Random",
    "  changeme-32-bytes-random  ",
    "CHANGEME",
    "placeholder",
])
def test_prod_refuses_placeholder_secret(monkeypatch, secret) -> None:
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("APP_SECRET", secret)
    with pytest.raises(RuntimeError, match="占位符"):
        config.Settings()


def test_prod_is_the_default_env_and_refuses_placeholder(monkeypatch) -> None:
    """APP_ENV 未设置即按生产对待：漏配环境标识也不能带着占位符启动。"""
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("APP_SECRET", "changeme-32-bytes-random")
    with pytest.raises(RuntimeError, match="占位符"):
        config.Settings()


def test_get_settings_exits_when_prod_boots_with_placeholder(monkeypatch, capsys) -> None:
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("APP_SECRET", "changeme-32-bytes-random")
    config.reload_settings()
    try:
        with pytest.raises(SystemExit) as exc:
            config.get_settings()
        assert exc.value.code == 1
        assert "占位符" in capsys.readouterr().err
    finally:
        config.reload_settings()


@pytest.mark.parametrize("env", ["dev", "test", "development"])
def test_non_prod_allows_placeholder_with_warning(monkeypatch, capsys, env) -> None:
    monkeypatch.setenv("APP_ENV", env)
    monkeypatch.setenv("APP_SECRET", "changeme-32-bytes-random")
    settings = config.Settings()
    assert settings.app_secret == "changeme-32-bytes-random"
    assert "占位符" in capsys.readouterr().err
    assert settings.is_production is False


def test_prod_accepts_random_secret(monkeypatch, capsys) -> None:
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("APP_SECRET", "k_" + "a1B2" * 10)
    assert config.Settings().is_production is True
    assert capsys.readouterr().err == ""


def test_short_secret_in_prod_warns_but_boots(monkeypatch, capsys) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_SECRET", "test-secret")
    config.Settings()
    assert "短于" in capsys.readouterr().err


def test_missing_required_env_still_fails(monkeypatch) -> None:
    monkeypatch.delenv("APP_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="缺少必填环境变量"):
        config.Settings()


# ---------------- P1-6：演示账号口令 ----------------

def test_seed_has_no_builtin_password() -> None:
    """SEED_USERS 不再携带口令；环境变量缺失时的口令每次随机生成，不存在固定缺省值。"""
    assert all("password" not in item for item in seed.SEED_USERS)
    assert [item["password_env"] for item in seed.SEED_USERS] == [
        "SEED_ADMIN_PASSWORD", "SEED_USER_PASSWORD", "SEED_USER_EN_PASSWORD"]
    first, _ = seed.resolve_seed_password("SEED_ADMIN_PASSWORD", environ={})
    second, _ = seed.resolve_seed_password("SEED_ADMIN_PASSWORD", environ={})
    assert first != second


def test_seed_emails_pass_login_validation() -> None:
    """登录接口按 EmailStr 校验：裸用户名（旧 seed 的 admin/user/user_en）会被判 422，根本登不进去。"""
    for item in seed.SEED_USERS:
        assert auth.LoginIn(email=item["email"], password="whatever").email == item["email"]
    with pytest.raises(ValidationError):
        auth.LoginIn(email="admin", password="whatever")


def test_seed_generates_random_password_when_env_missing() -> None:
    """环境变量未设置：口令随机生成，并在生成处立即输出一次（任何调用方都不会弄丢）。"""
    db, out = FakeSession(), io.StringIO()
    created = seed.seed_users(db, environ={}, stream=out)
    assert len(created) == 3 and len(db.added) == 3
    assert all(c["generated"] is True and "password" not in c for c in created)   # 返回值不带明文
    printed = re.findall(r"请立即保存）：(\S+)", out.getvalue())
    assert len(printed) == 3 and len(set(printed)) == 3                          # 各账号口令互不相同
    for password, row in zip(printed, db.added):
        assert len(password) >= 16
        assert row.password_hash != password                                     # 落库的是哈希
        assert verify_password(password, row.password_hash)
    assert [c["email"] for c in created] == ["admin@demo.zhiyou", "user@demo.zhiyou", "user_en@demo.zhiyou"]


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_env_counts_as_unsupported_and_generates_random(blank) -> None:
    password, generated = seed.resolve_seed_password("SEED_ADMIN_PASSWORD", environ={"SEED_ADMIN_PASSWORD": blank})
    assert generated is True and len(password) >= 16


def test_seed_uses_env_password_and_never_echoes_it() -> None:
    env = {"SEED_ADMIN_PASSWORD": "S3cure-admin-pass-2026", "SEED_USER_PASSWORD": "Demo-user-pass-2026"}
    db, out = FakeSession(), io.StringIO()
    admin, user, user_en = seed.seed_users(db, environ=env, stream=out)
    assert (admin["generated"], user["generated"], user_en["generated"]) == (False, False, True)
    assert verify_password(env["SEED_ADMIN_PASSWORD"], db.added[0].password_hash)
    assert verify_password(env["SEED_USER_PASSWORD"], db.added[1].password_hash)
    assert env["SEED_ADMIN_PASSWORD"] not in out.getvalue()                       # 来自环境变量的口令不回显
    assert "user_en@demo.zhiyou" in out.getvalue()                               # 只输出了随机生成的那一个


@pytest.mark.parametrize("weak", ["123456", "password", "admin123", "12345"])
def test_seed_rejects_weak_explicit_password(monkeypatch, weak) -> None:
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", weak)
    with pytest.raises(ValueError, match="SEED_ADMIN_PASSWORD"):
        seed.seed_users(FakeSession(), environ=None)


def test_seed_skips_existing_accounts_without_touching_passwords() -> None:
    existing = User(id=1, email="admin@demo.zhiyou", role="admin", password_hash="old-hash", locale="zh-CN")
    db = FakeSession(existing)
    created = seed.seed_users(db, environ={"SEED_ADMIN_PASSWORD": "New-pass-2026xx"}, stream=io.StringIO())
    assert [c["email"] for c in created] == ["user@demo.zhiyou", "user_en@demo.zhiyou"]
    assert existing.password_hash == "old-hash"


def test_seed_default_stream_is_stdout_and_summary_has_no_secrets() -> None:
    """不传 stream 时输出到 sys.stdout（README 的一行式种子命令也走这里）；摘要只含来源，不含口令。"""
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        seed.seed_users(FakeSession(), environ={})
        stdout = captured.getvalue()
        assert len(re.findall(r"请立即保存）：(\S+)", stdout)) == 3

        captured.seek(0)
        captured.truncate(0)
        seed.print_seed_summary([
            {"email": "admin@demo.zhiyou", "role": "admin", "password_env": "SEED_ADMIN_PASSWORD", "generated": False},
            {"email": "user@demo.zhiyou", "role": "user", "password_env": "SEED_USER_PASSWORD", "generated": True},
        ])
        summary = captured.getvalue()
        assert "环境变量 SEED_ADMIN_PASSWORD" in summary and "随机生成" in summary and "seed done" in summary
        assert "请立即保存" not in summary                                # 口令本身只出现在生成处

        captured.seek(0)
        captured.truncate(0)
        seed.print_seed_summary([])
        assert "均已存在" in captured.getvalue()


# ---------------- P1-7：时区口径 ----------------

def test_fsm_trip_dates_use_project_timezone(monkeypatch) -> None:
    """UTC 12-05 17:00 = 北京 12-06 01:00：行程"今天"必须是 12-06（按 UTC 算会差一天）。"""
    from app.agent import fsm

    monkeypatch.setattr(clock, "now", ControllableClock(datetime(2026, 12, 5, 17, 0, tzinfo=UTC)))
    assert fsm._today_iso() == "2026-12-06"
    assert fsm._extract_start_date("明天出发") == "2026-12-07"
    assert fsm._extract_start_date("后天") == "2026-12-08"
    assert fsm._extract_start_date("大后天") == "2026-12-09"
    assert fsm._extract_start_date("3天后") == "2026-12-09"
    assert fsm._extract_start_date("2026-12-25") == "2026-12-25"   # 用户给的绝对日期不受影响


def test_new_conversation_start_date_uses_project_timezone(monkeypatch) -> None:
    from app.services import chat as chat_svc

    monkeypatch.setattr(clock, "now", ControllableClock(datetime(2026, 12, 5, 17, 0, tzinfo=UTC)))
    conv = chat_svc.new_conversation(FakeSession(), {"user_id": 7, "guest_id": None}, "vi-VN")
    assert conv.slots["start_date"] == "2026-12-06"


def test_route_cache_bucket_uses_project_time(monkeypatch) -> None:
    """出发时段分桶按桂林本地时间（高峰 07:00–09:30 是本地时刻），不是 UTC 小时。"""
    monkeypatch.setattr(clock, "now", ControllableClock(datetime(2026, 12, 5, 17, 30, tzinfo=UTC)))  # 北京 01:30
    monkeypatch.setattr(amap, "get_settings", lambda: SimpleNamespace(amap_daily_budget=800, amap_key=""))

    class _SpyDB:
        def __init__(self) -> None:
            self.keys: list[str] = []

        def get(self, model, key):
            self.keys.append(key)
            return None

    spy = _SpyDB()
    coords = {1: (24.77, 110.49), 2: (24.78, 110.50)}
    amap.get_route_matrix(spy, [1, 2], coords=coords)
    assert spy.keys == [amap.cache_key("driving", coords[1], coords[2], "0130")]
    assert spy.keys != [amap.cache_key("driving", coords[1], coords[2], "1730")]


def test_no_raw_local_or_utc_date_left_in_app_source() -> None:
    """业务代码不得再直接取 date.today() 或 UTC 日期；"今天"一律经 app.core.clock。"""
    offenders: list[str] = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (isinstance(func, ast.Attribute) and func.attr == "today"
                    and isinstance(func.value, ast.Name) and func.value.id == "date"):
                offenders.append(f"{path.relative_to(APP_ROOT)}:{node.lineno} date.today()")
            if (isinstance(func, ast.Attribute) and func.attr == "date" and isinstance(func.value, ast.Call)
                    and isinstance(func.value.func, ast.Attribute) and func.value.func.attr == "now"):
                offenders.append(f"{path.relative_to(APP_ROOT)}:{node.lineno} datetime.now(...).date()")
    assert offenders == []


# ---------------- P2-9：未处理异常的结构化日志 ----------------

def _request(path: str = "/api/v1/itineraries/1/replan", method: str = "POST", *,
             query: bytes = b"token=SECRET_QUERY", rid: str | None = None) -> Request:
    scope = {"type": "http", "method": method, "path": path, "query_string": query, "headers": [],
             "scheme": "http", "server": ("testserver", 80), "state": {}}
    if rid:
        scope["state"]["request_id"] = rid
    return Request(scope)


def _logged(caplog) -> list:
    return [r for r in caplog.records if getattr(r, "extra_fields", None)]


@pytest.mark.asyncio
async def test_unhandled_handler_logs_structured_record_correlated_with_response(caplog) -> None:
    with caplog.at_level(logging.ERROR, logger="zhiyou.errors"):
        resp = await errors.unhandled_error_handler(_request(rid="req_abc123def456"), ValueError("password=hunter2"))
    assert resp.status_code == 500
    body = json.loads(resp.body)
    assert body["error"] == {"code": "INTERNAL", "message": "服务内部错误", "request_id": "req_abc123def456", "details": {}}
    assert resp.headers["X-Request-ID"] == "req_abc123def456"
    assert "hunter2" not in resp.body.decode()

    (rec,) = _logged(caplog)
    assert rec.levelno == logging.ERROR and rec.getMessage() == "unhandled_exception"
    assert rec.extra_fields["request_id"] == "req_abc123def456"     # 与响应体/响应头一致，可按 ID 查日志
    assert rec.extra_fields["error"] == "ValueError"
    assert rec.extra_fields["method"] == "POST"
    assert rec.extra_fields["path"] == "/api/v1/itineraries/1/replan"
    payload = json.loads(JsonFormatter().format(rec))
    assert payload["level"] == "ERROR" and payload["logger"] == "zhiyou.errors"
    assert payload["request_id"] == "req_abc123def456"


@pytest.mark.asyncio
async def test_unhandled_log_carries_no_secrets_or_private_values(caplog) -> None:
    """不记异常消息、查询串、请求头/请求体：这些位置最容易出现口令与令牌。"""
    request = _request(path="/api/v1/share/tok-SECRET1234567", rid="req_1")
    request.scope["route"] = SimpleNamespace(path="/api/v1/share/{token}")
    with caplog.at_level(logging.ERROR, logger="zhiyou.errors"):
        await errors.unhandled_error_handler(request, RuntimeError("password=hunter2 token=TOKENVALUE789"))
    (rec,) = _logged(caplog)
    rendered = json.dumps(rec.extra_fields, ensure_ascii=False, default=str)
    for secret in ("hunter2", "TOKENVALUE789", "SECRET_QUERY", "tok-SECRET1234567"):
        assert secret not in rendered, secret
    assert rec.extra_fields["path"] == "/api/v1/share/{token}"     # 记路由模板，不记路径里的令牌


def test_unhandled_handler_without_middleware_still_gets_a_request_id() -> None:
    """未经请求 ID 中间件（或客户端没带 X-Request-ID）时自行生成，响应体与响应头一致。"""
    import asyncio

    response = asyncio.run(errors.unhandled_error_handler(_request(), ValueError("x")))
    rid = json.loads(response.body)["error"]["request_id"]
    assert rid.startswith("req_") and len(rid) == 16 and response.headers["X-Request-ID"] == rid


def test_app_frames_point_into_app_code_without_messages() -> None:
    with pytest.raises(AttributeError) as caught:
        clock.seconds_to_next_day(at="not-a-datetime")             # 在 app/core/clock.py 内抛出
    frames = errors._app_frames(caught.value)
    assert any(f.startswith("core/clock.py:") and f.endswith(" seconds_to_next_day") for f in frames)
    with pytest.raises(KeyError) as caught:
        raise KeyError("password")
    assert all("password" not in f for f in errors._app_frames(caught.value))


def test_json_formatter_redacts_sensitive_keys(caplog) -> None:
    logger = logging.getLogger("zhiyou.m8test")
    with caplog.at_level(logging.ERROR, logger="zhiyou.m8test"):
        log(logger, logging.ERROR, "probe", token="t", password="p", refresh_token="r", api_key="k",
            authorization="a", request_id="req_9")
    payload = json.loads(JsonFormatter().format(caplog.records[-1]))
    assert payload["token"] == payload["password"] == payload["refresh_token"] == "***"
    assert payload["api_key"] == payload["authorization"] == "***"
    assert payload["request_id"] == "req_9"


def test_http_500_and_4xx_envelopes_share_request_id_with_header_and_log(caplog) -> None:
    from app.main import create_app

    fastapi_app = create_app()

    @fastapi_app.get("/api/v1/__boom")
    def _boom():
        raise ValueError("password=hunter2")

    fastapi_app.dependency_overrides[get_db] = lambda: FakeSession(_user())
    client = TestClient(fastapi_app, raise_server_exceptions=False)
    with caplog.at_level(logging.ERROR, logger="zhiyou.errors"):
        r = client.get("/api/v1/__boom", headers={"X-Request-ID": "req_given000000"})
        assert r.status_code == 500
        assert r.json()["error"]["request_id"] == "req_given000000" == r.headers["X-Request-ID"]
        assert "hunter2" not in r.text
        (rec,) = _logged(caplog)
        assert rec.extra_fields["request_id"] == "req_given000000"
        assert rec.extra_fields["error"] == "ValueError"
        assert rec.extra_fields["path"] == "/api/v1/__boom"
        assert "hunter2" not in json.dumps(rec.extra_fields, default=str)

        r = client.get("/api/v1/facts")                                # 无 token → ApiError 401
        assert r.status_code == 401
        assert r.json()["error"]["request_id"] == r.headers["X-Request-ID"]
        assert len(_logged(caplog)) == 1                                # 业务错误不进 500 日志
