"""FIX-13 回归：并发注册同一邮箱 → IntegrityError 转为 409 EMAIL_TAKEN（而非 500）。"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.errors import ERROR_CATALOG, ApiError


def test_email_taken_in_catalog() -> None:
    """新错误码必须入目录（FIX-13 要求：新增码同步前端约定）。"""
    assert "EMAIL_TAKEN" in ERROR_CATALOG
    status, _msg = ERROR_CATALOG["EMAIL_TAKEN"]
    assert status == 409


def test_register_catches_integrity_error(monkeypatch) -> None:
    """flush 抛 IntegrityError 时应转 ApiError(EMAIL_TAKEN) 而非 500。"""
    from app.api.v1 import auth

    class _FakeQuery:
        def filter(self, *_a, **_kw):
            return self

        def first(self):
            return None  # 预查通过（模拟 TOCTOU：另一请求刚插入）

    class _FakeDB:
        def query(self, *_a, **_kw):
            return _FakeQuery()

        def add(self, _obj):
            pass

        def flush(self):
            raise IntegrityError("INSERT", {}, Exception("duplicate key"))

        def rollback(self):
            self.rolled_back = True

    db = _FakeDB()
    body = auth.RegisterIn(email="dup@example.com", password="Passw0rd!23", locale="zh-CN")

    with pytest.raises(ApiError) as ei:
        auth.register(body=body, db=db)
    assert ei.value.code == "EMAIL_TAKEN"
    assert ei.value.status == 409
    assert getattr(db, "rolled_back", False) is True, "冲突后应 rollback"


def test_register_prequery_still_rejects() -> None:
    """原有 ilike 预查路径保留（快速失败，不必等约束）。"""
    from app.api.v1 import auth

    class _FakeQuery:
        def filter(self, *_a, **_kw):
            return self

        def first(self):
            return object()  # 已存在

    class _FakeDB:
        def query(self, *_a, **_kw):
            return _FakeQuery()

    body = auth.RegisterIn(email="dup@example.com", password="Passw0rd!23", locale="zh-CN")
    with pytest.raises(ApiError) as ei:
        auth.register(body=body, db=_FakeDB())
    assert ei.value.code == "VALIDATION_ERROR"


def test_frontend_has_email_taken_locale() -> None:
    """4 个语言文件都要有 errors.EMAIL_TAKEN，否则前端会显示 key。"""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[2] / "web" / "src" / "locales"
    if not root.exists():
        pytest.skip("web/ 不在当前检出")
    missing = [p.name for p in root.glob("*.ts") if "EMAIL_TAKEN" not in p.read_text(encoding="utf-8")]
    assert not missing, missing
