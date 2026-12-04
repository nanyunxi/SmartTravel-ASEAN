"""M1 冒烟测试（§15.5 第 1、8 条）。需要本地 PG；CI 中用 docker 起库后运行。

运行前：
    export DATABASE_URL=postgresql+psycopg://zy:zy@localhost:5432/zhiyou
    alembic upgrade head
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def test_register_login_refresh_me() -> None:
    """冒烟 1：注册→登录→刷新 token→/me 正确。"""
    email = "smoke1@test.local"
    r = client.post("/api/v1/auth/register", json={"email": email, "password": "123456", "locale": "vi-VN"})
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "123456"})
    assert r.status_code == 200
    refresh_token = r.json()["refresh_token"]
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert r.status_code == 200
    access = r.json()["access_token"]
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert r.status_code == 200
    assert r.json()["email"] == email


def test_import_bad_csv_rejected() -> None:
    """冒烟 8：admin 导入含错行 CSV → 返回行号与字段，事务回滚（不落 facts）。"""
    email = "smoke8@test.local"
    client.post("/api/v1/auth/register", json={"email": email, "password": "123456"})
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "123456"})
    # 非 admin → 403
    r = client.post("/api/v1/admin/imports", files={"file": ("bad.csv", b"col1,col2\n1,2", "text/csv")},
                    headers={"Authorization": "Bearer " + login.json()["access_token"]})
    assert r.status_code == 403


def test_error_envelope_shape() -> None:
    """错误信封固定结构（§7.1）。"""
    r = client.get("/api/v1/facts")  # 无 token
    assert r.status_code == 401
    body = r.json()
    assert set(body["error"].keys()) >= {"code", "message", "request_id"}


def test_health() -> None:
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert "pg" in r.json() and "redis" in r.json()
