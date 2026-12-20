"""预发验收脚本（preflight）的契约测试。

为什么要有这个测试：`preflight.py` 是**交付验收的唯一入口**，
如果它自己有 bug（比如把失败判成通过），交付方会误以为环境没问题。
所以锁住三件事：
1. 检查项覆盖必须包含所有交付阻塞点（依赖/连接池/迁移/索引/SSE 契约）；
2. 失败必须如实报告（不能把 False 判成 True）；
3. 退出码语义正确（有失败 → 非 0）。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

os.environ.setdefault("APP_SECRET", "test-secret-32-bytes-long-enough")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
PREFLIGHT = SCRIPTS / "preflight.py"


@pytest.fixture(scope="module")
def src() -> str:
    assert PREFLIGHT.exists(), "交付验收脚本必须存在"
    return PREFLIGHT.read_text(encoding="utf-8")


# ---------------- 检查项覆盖 ----------------

@pytest.mark.parametrize("needle,why", [
    ("fastembed", "向量依赖缺失会静默降级"),
    ("db_pool_size", "连接池容量是已发生的交付阻塞项"),
    ("db_max_overflow", "同上"),
    ("alembic_version", "迁移未执行会导致新环境起不来"),
    ("ix_pois_name_zh", "热路径索引缺失会随数据增长劣化"),
    ("ix_fact_poi_cat_status", "同上"),
    ("ix_user_memory_user", "同上"),
    ("/health", "服务健康是基础"),
    ("/meta/config", "配置可见性"),
    ("guest/session", "冒烟必须先拿令牌"),
])
def test_preflight_covers_critical_checks(src: str, needle: str, why: str) -> None:
    assert needle in src, f"preflight 缺少关键检查：{needle}（{why}）"


def test_preflight_checks_sse_contract(src: str) -> None:
    """SSE 事件契约必须校验——非契约事件是破坏性变更。"""
    assert "CONTRACT" in src
    for ev in ("explain_delta", "done", "ask"):
        assert ev in src, f"契约事件集缺 {ev}"


def test_preflight_has_latency_budget(src: str) -> None:
    """耗时要有上限，否则"慢"永远发现不了。"""
    assert "max_ms" in src
    assert "超过预期" in src


# ---------------- 报告逻辑正确性 ----------------

def _load_preflight():
    """动态加载 preflight.py。

    **必须先把模块注册进 `sys.modules`**：`Report`/`Check` 是 dataclass，
    其 `__module__` 要在 `sys.modules` 里能查到，否则 dataclasses 内部
    `sys.modules.get(cls.__module__).__dict__` 会 `AttributeError`。
    """
    import importlib.util
    import sys

    name = "pf_under_test"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, PREFLIGHT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_report_marks_failure_correctly() -> None:
    """`Report.add(ok=False)` 必须进入失败列表。"""
    mod = _load_preflight()
    rep = mod.Report()
    rep.add("G", "通过项", True)
    rep.add("G", "失败项", False, "原因", "建议")
    assert len(rep.failed()) == 1
    assert rep.failed()[0].name == "失败项"


def test_report_all_pass_has_no_failures() -> None:
    mod = _load_preflight()
    rep = mod.Report()
    rep.add("G", "a", True)
    rep.add("G", "b", True)
    assert rep.failed() == []


# ---------------- 退出码语义 ----------------

def test_exit_code_semantics(src: str) -> None:
    """有失败必须返回非 0（CI 才能拦住）。"""
    assert "return 0 if not rep.failed() else 1" in src


# ---------------- 与其它交付脚本的配套 ----------------

def test_companion_scripts_exist() -> None:
    """preflight 引用的配套脚本必须在。"""
    for name in ("load_test.py", "verify_fresh_migration.py", "check_schema_drift.py"):
        assert (SCRIPTS / name).exists(), f"缺配套脚本 {name}"


def test_load_test_exposes_needed_api(src: str) -> None:
    """preflight 依赖 load_test 的 run_concurrency / run_sustained。"""
    lt = (SCRIPTS / "load_test.py").read_text(encoding="utf-8")
    assert "def run_concurrency" in lt
    assert "def run_sustained" in lt
    assert "run_concurrency" in src
    assert "run_sustained" in src


def test_deploy_env_has_pool_settings() -> None:
    """部署模板必须含连接池配置，否则运维不知道要调。"""
    env = (Path(__file__).resolve().parents[2] / "deploy" / ".env.example").read_text(
        encoding="utf-8")
    for key in ("DB_POOL_SIZE", "DB_MAX_OVERFLOW", "DB_POOL_TIMEOUT", "DB_POOL_RECYCLE"):
        assert key in env, f"deploy/.env.example 缺 {key}"


def test_staging_guide_exists() -> None:
    """预发验收指南必须在（交付方要知道怎么跑）。"""
    guide = Path(__file__).resolve().parents[2] / "docs" / "预发验收指南.md"
    assert guide.exists()
    text = guide.read_text(encoding="utf-8")
    assert "preflight.py" in text
    assert "verify_fresh_migration.py" in text


def test_preflight_has_no_hardcoded_localhost_default_for_prod() -> None:
    """默认 base 是本机，但必须可通过 --base 覆盖（预发用）。"""
    src = PREFLIGHT.read_text(encoding="utf-8")
    assert '--base' in src
    assert re.search(r'add_argument\("--base"', src)
