"""FIX-14 回归：share_token 延迟签发 + 令牌实现统一。"""
from __future__ import annotations

import inspect
import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")



# ---------------- 创建时不签发 ----------------

def test_generate_itinerary_does_not_issue_token() -> None:
    """services/itinerary 创建行程时 share_token=None（最小权限）。"""
    from app.services import itinerary as svc

    src = inspect.getsource(svc.generate_itinerary)
    assert "share_token=None" in src
    assert "_new_share_token" not in src


def test_fsm_does_not_issue_token() -> None:
    """fsm 创建行程同样不签发。"""
    from app.agent import fsm

    src = inspect.getsource(fsm)
    assert "share_token=None" in src
    assert "_new_share_token" not in src


def test_duplicate_token_helper_removed() -> None:
    """svc._new_share_token 已删除，签发入口唯一为 security.new_share_token。"""
    from app.services import itinerary as svc

    assert not hasattr(svc, "_new_share_token"), "重复实现应已删除"


def test_only_security_issues_tokens() -> None:
    """全项目只有 core/security.py 定义签发函数。

    只断言**文件**、不断言行号：原先写死 `core/security.py:67`，
    任何在该函数上方增删代码的改动都会让它失败（阶段 1 加 refresh TTL 参数即踩到）。
    行号对"唯一性"这个意图没有价值，文件路径才是要守的东西。
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    defs = []
    for p in root.rglob("*.py"):
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip().startswith("def new_share_token") or \
               line.strip().startswith("def _new_share_token"):
                defs.append(f"{p.relative_to(root).as_posix()}:{i}")
    assert len(defs) == 1, f"分享令牌签发函数应只有一处定义，实际: {defs}"
    assert defs[0].split(":")[0] == "core/security.py", defs


# ---------------- 分享状态兼容 None ----------------

def test_share_status_handles_none() -> None:
    """未分享时 shared=false、share_path=None（前端据此显示"未分享"）。"""
    from app.api.v1.share import share_status

    class _It:
        id = 7
        share_token = None

    assert share_status(_It()) == {
        "itinerary_id": 7, "shared": False, "share_token": None, "share_path": None,
    }


def test_share_status_handles_token() -> None:
    from app.api.v1.share import share_status

    class _It:
        id = 7
        share_token = "abcdefgh12345678"

    out = share_status(_It())
    assert out["shared"] is True
    assert out["share_path"] == "/share/abcdefgh12345678"


# ---------------- 完整生命周期（模型层） ----------------

def test_share_lifecycle_none_to_token_to_none() -> None:
    """创建(None) → POST /share 换发 → DELETE 撤销，状态机自洽。"""
    from app.api.v1.share import share_status
    from app.core.security import new_share_token

    class _It:
        id = 1
        share_token = None

    it = _It()
    assert share_status(it)["shared"] is False

    it.share_token = new_share_token()
    s = share_status(it)
    assert s["shared"] is True
    assert len(it.share_token) == 16

    it.share_token = None
    assert share_status(it)["shared"] is False


def test_token_length_contract() -> None:
    """令牌 16 位（与既有契约、前端 /share/:token 路由一致）。"""
    from app.core.security import new_share_token

    for _ in range(20):
        t = new_share_token()
        assert len(t) == 16, t
        assert t.isalnum() or "-" in t or "_" in t
