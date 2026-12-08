"""FIX-15 回归：工程化配置存在 + 死代码已清理。"""
from __future__ import annotations

import pathlib

SERVER = pathlib.Path(__file__).resolve().parents[1]


def test_dev_requirements_exists() -> None:
    p = SERVER / "requirements-dev.txt"
    assert p.exists()
    text = p.read_text(encoding="utf-8")
    for dep in ("pytest", "pytest-asyncio", "ruff", "mypy"):
        assert dep in text, dep


def test_runtime_requirements_has_no_test_deps() -> None:
    """运行时清单不应混入 pytest（分离到 dev 清单）。"""
    text = (SERVER / "requirements.txt").read_text(encoding="utf-8")
    assert "pytest" not in text


def test_ruff_config_exists_and_valid() -> None:
    p = SERVER / "ruff.toml"
    assert p.exists()
    text = p.read_text(encoding="utf-8")
    assert "line-length" in text
    assert "alembic/versions" in text


def test_readme_documents_dev_deps() -> None:
    p = SERVER / "README.md"
    assert p.exists()
    text = p.read_text(encoding="utf-8")
    assert "requirements-dev.txt" in text
    assert "mypy" in text


# ---------------- 死代码清理 ----------------

def test_guest_id_dep_removed() -> None:
    """meta.py 的 guest_id_dep 零引用，已删除。"""
    from app.api.v1 import meta

    assert not hasattr(meta, "guest_id_dep")


def test_no_unused_typing_import_in_ratelimit() -> None:
    from app.core import ratelimit

    src = (SERVER / "app" / "core" / "ratelimit.py").read_text(encoding="utf-8")
    assert "from typing import Any" not in src
    assert ratelimit.check_rate_limit is not None


def test_admin_models_import_trimmed() -> None:
    """admin.py 不再导入未使用的 EvalItem / User。"""
    src = (SERVER / "app" / "api" / "v1" / "admin.py").read_text(encoding="utf-8")
    head = src[:1500]
    assert "EvalItem" not in head
    assert "ImportBatch" in head  # 仍在用的要保留


def test_fsm_no_unused_extract_prompt() -> None:
    """fsm.py 不再导入未用的 EXTRACT_PROMPT（改用 run_extract 后由 agent 层持有）。"""
    src = (SERVER / "app" / "agent" / "fsm.py").read_text(encoding="utf-8")
    assert "from app.agent.prompts.schema import ExtractOut" in src
    assert "EXTRACT_PROMPT," not in src


def test_compression_kept_because_tests_use_it() -> None:
    """compression.py 虽运行时零调用，但测试直接引用，按 FIX-15 约束保留。"""
    assert (SERVER / "app" / "agent" / "compression.py").exists()
    test_src = (SERVER / "tests" / "test_m6_agent_landing.py").read_text(encoding="utf-8")
    assert "CompressionService" in test_src
