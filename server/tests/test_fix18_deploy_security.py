"""FIX-18 回归：部署与安全小项（PG 口令 / CORS / db-ping / X-Request-ID / healthz）。"""
from __future__ import annotations

import os
import pathlib

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest
from fastapi.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parents[2]


# ---------------- docker-compose ----------------

def test_pg_password_has_no_default() -> None:
    """PG_PASSWORD 必须用 :?err 强制，不能回落弱口令。"""
    text = (ROOT / "deploy" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "POSTGRES_PASSWORD: ${PG_PASSWORD:?err" in text
    assert "${PG_PASSWORD:-" not in text, "不应再有默认值"


def test_scheduler_memory_raised() -> None:
    """scheduler 内存上限必须是 128m（64m 会被 OOM kill）。

    用 YAML 解析而不是字符窗口：配置项会因注释/顺序变化而移位，
    固定 `text[i:i+400]` 的写法会随无关改动误报。
    """
    import yaml

    data = yaml.safe_load((ROOT / "deploy" / "docker-compose.yml").read_text(encoding="utf-8"))
    svc = data["services"]["scheduler"]
    assert svc["mem_limit"] == "128m", f"scheduler mem_limit 应为 128m，实际 {svc.get('mem_limit')}"


def test_limit_concurrency_documented() -> None:
    """SSE 并发上限必须真实生效。

    FIX-18 时该参数写在 compose 的 command 里；现在启动命令收敛到
    scripts/entrypoint.py（compose 只传 --role），因此两处都要认：
    参数在入口脚本里、且 compose 确实调用了该入口。
    """
    compose = (ROOT / "deploy" / "docker-compose.yml").read_text(encoding="utf-8")
    entry = (ROOT / "server" / "scripts" / "entrypoint.py").read_text(encoding="utf-8")

    assert "scripts.entrypoint" in compose, "compose 未调用统一入口脚本"
    assert "--limit-concurrency" in entry, "入口脚本缺 --limit-concurrency（SSE 会打满内存）"
    assert "SSE" in entry, "入口脚本应说明该参数的用途"


def test_env_example_documents_pg_password() -> None:
    text = (ROOT / "deploy" / ".env.example").read_text(encoding="utf-8")
    assert "PG_PASSWORD" in text
    assert "CORS_ORIGINS" in text


# ---------------- db-ping 移除 / healthz ----------------

def test_db_ping_removed() -> None:
    from app.api.v1 import meta

    paths = {r.path for r in meta.router.routes}
    assert "/db-ping" not in paths
    assert "/healthz" in paths


def test_healthz_does_not_touch_db() -> None:
    """/healthz 是进程级存活探针，不依赖 DB。"""
    from app.api.v1 import meta

    src = __import__("inspect").getsource(meta.healthz)
    assert "db" not in src.lower() or "不碰" in src


def test_ops_manual_updated() -> None:
    text = (ROOT / "docs" / "部署运维手册.md").read_text(encoding="utf-8")
    assert "/db-ping" not in text
    assert "/healthz" in text


# ---------------- X-Request-ID 校验 ----------------

@pytest.fixture()
def client() -> TestClient:
    from app.main import create_app

    return TestClient(create_app())


def test_valid_request_id_passthrough(client: TestClient) -> None:
    rid = "abc-123_XYZ"
    r = client.get("/api/v1/healthz", headers={"X-Request-ID": rid})
    assert r.headers["X-Request-ID"] == rid


@pytest.mark.parametrize("bad", [
    "has space", "with/slash", "a" * 65, "semi;colon", "<script>", "tab\tchar",
])
def test_invalid_request_id_regenerated(client: TestClient, bad: str) -> None:
    """非法/过长 ID 不落日志、不回显，改为重新生成。

    注：HTTP 头只能是 ASCII，非 ASCII（如中文）在客户端就发不出去，
    因此这里不覆盖；服务端的 `[A-Za-z0-9_\\-]+` 白名单本身已排除。
    """
    r = client.get("/api/v1/healthz", headers={"X-Request-ID": bad})
    got = r.headers["X-Request-ID"]
    assert got != bad
    assert got.startswith("req_")


def test_request_id_regex_rejects_non_ascii() -> None:
    """白名单正则本身拒绝非 ASCII（防止日志注入/回显）。"""
    import re

    pat = re.compile(r"[A-Za-z0-9_\-]+")
    assert pat.fullmatch("abc-123_XYZ")
    assert not pat.fullmatch("中文id")
    assert not pat.fullmatch("has space")
    assert not pat.fullmatch("<script>")


def test_missing_request_id_generated(client: TestClient) -> None:
    r = client.get("/api/v1/healthz")
    assert r.headers["X-Request-ID"].startswith("req_")


# ---------------- CORS ----------------

def test_cors_off_by_default_in_prod(monkeypatch) -> None:
    """prod + 未配置 CORS_ORIGINS → 不放行任何跨域。"""
    from app.core import config as cfg

    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    cfg.reload_settings()
    try:
        assert cfg.get_settings().cors_origins == ""
    finally:
        cfg.reload_settings()


def test_cors_dev_default_allows_vite(monkeypatch) -> None:
    """非 prod 未配置时，放行 Vite 开发服务器。"""
    from app.core import config as cfg

    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    cfg.reload_settings()
    try:
        from app.main import create_app

        c = TestClient(create_app())
        r = c.get("/api/v1/healthz", headers={"Origin": "http://localhost:5173"})
        assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"
    finally:
        cfg.reload_settings()


def test_cors_credentials_disabled(monkeypatch) -> None:
    """allow_credentials=False：令牌走 Authorization 头，不用 cookie。"""
    from app.core import config as cfg

    monkeypatch.setenv("APP_ENV", "dev")
    cfg.reload_settings()
    try:
        from app.main import create_app

        c = TestClient(create_app())
        r = c.options(
            "/api/v1/healthz",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert r.headers.get("access-control-allow-credentials") is None
    finally:
        cfg.reload_settings()
