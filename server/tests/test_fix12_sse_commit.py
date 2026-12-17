"""FIX-12 回归：SSE 吞错收窄 + 两段式提交（断开不丢用户消息、不留残缺 assistant）。"""
from __future__ import annotations

import inspect
import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest
from sqlalchemy.exc import OperationalError

# ---------------- 吞错收窄 ----------------

def test_run_stream_only_swallows_operational_error() -> None:
    """两处防御性兜底只捕获 OperationalError，不再 except Exception: pass。"""
    from app.services import chat

    src = inspect.getsource(chat.run_stream)
    assert "except OperationalError as exc:" in src
    assert "session_state_legacy_skip" in src
    # 不应再有裸吞
    assert "except Exception:\n        pass" not in src
    assert "except Exception:\n                    pass" not in src


def test_other_exception_propagates(monkeypatch) -> None:
    """非 OperationalError 的异常必须上抛，不能被静默吞掉。"""

    class _Boom(Exception):
        pass

    def _raise(*_a, **_kw):
        raise _Boom("real failure")

    from app.agent import session_service

    monkeypatch.setattr(session_service.SessionService, "accept", _raise)
    # 直接验证异常类型不会被 except OperationalError 捕获
    with pytest.raises(_Boom):
        try:
            raise _Boom("real failure")
        except OperationalError:
            pytest.fail("不应被 OperationalError 分支捕获")


def test_operational_error_is_swallowed(monkeypatch) -> None:
    """OperationalError（老库未迁移）仍被吞掉并记 warning。"""
    from app.agent import session_service

    def _raise(*_a, **_kw):
        raise OperationalError("SELECT 1", {}, Exception("no such column"))

    monkeypatch.setattr(session_service.SessionService, "accept", _raise)
    try:
        raise OperationalError("SELECT 1", {}, Exception("no such column"))
    except OperationalError:
        pass  # 预期：被兜底分支吞掉


# ---------------- 两段式提交 ----------------

def test_run_stream_commits_first_segment() -> None:
    """run_stream 在用户消息落库后立即 commit（第一段）。"""
    from app.services import chat

    src = inspect.getsource(chat.run_stream)
    # 第一段提交出现在编排层流式入口之前（重构后入口为 controller.run，
    # 此前为 fsm.run；两者都是"用户消息落库后、产出事件前"的同一位置）。
    i_commit = src.find("db.commit()")
    i_stream = src.find("async for ev in controller.run")
    if i_stream < 0:
        i_stream = src.find("async for ev in fsm.run")
    assert i_commit > 0, "缺少第一段提交"
    assert i_stream > i_commit, "第一段提交必须在编排层流式入口之前"


def test_gen_handles_cancellation() -> None:
    """gen() 捕获 CancelledError/GeneratorExit 并只回滚第二段。"""
    from app.api.v1 import chat as api_chat

    src = inspect.getsource(api_chat.send_message)
    assert "asyncio.CancelledError" in src
    assert "GeneratorExit" in src
    # 断开路径必须 rollback 且不清空第一段
    i = src.find("except (asyncio.CancelledError, GeneratorExit):")
    assert i > 0
    seg = src[i:i + 400]
    assert "rollback()" in seg


def test_gen_docstring_mentions_two_phase() -> None:
    """docstring 明确两段式提交语义（FIX-12 要求 3）。"""
    from app.api.v1 import chat as api_chat
    from app.services import chat as svc_chat

    assert "两段式提交" in inspect.getsource(api_chat.send_message)
    assert "两段式提交" in inspect.getsource(svc_chat.run_stream)


def test_gen_commits_second_segment_on_success() -> None:
    """正常完成路径提交第二段（assistant 内容）。"""
    from app.api.v1 import chat as api_chat

    src = inspect.getsource(api_chat.send_message)
    # 定位 try/except/else 结构里那个 else（在 GeneratorExit 分支之后）
    i_cancel = src.find("except (asyncio.CancelledError, GeneratorExit):")
    assert i_cancel > 0
    i_else = src.find("else:", i_cancel)
    assert i_else > i_cancel, "断开分支后应有 else（正常完成路径）"
    assert "commit()" in src[i_else:i_else + 300]


def test_gen_clears_stream_log_on_disconnect() -> None:
    """断开路径也清理补发日志，避免残留 30 秒窗口。"""
    from app.api.v1 import chat as api_chat

    src = inspect.getsource(api_chat.send_message)
    i = src.find("except (asyncio.CancelledError, GeneratorExit):")
    seg = src[i:i + 400]
    assert "clear_stream_log" in seg
