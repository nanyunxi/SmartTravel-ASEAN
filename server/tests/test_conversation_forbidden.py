"""会话不可访问（403/404）时的前端容错回归。

用户报告「无权访问」：换账号后，URL 里还留着上一个账号（或游客）的会话 id，
刷新时前端去请求它，后端正确返回 403（权限保护），但前端把 403 抛到 UI，
经错误码中枢显示成红色「无权访问」。

真正的缺陷在前端：`getConversation` 早已对 403 返回 null（进而新建会话），
但 `listMessages` / `listSegments` / `listTimeline` 没跟上——
同一个 403 在两条路径上表现不一致：一条静默恢复，一条报红。

前端没有测试框架，用静态断言守住这条契约。
"""
from __future__ import annotations

import pathlib

WEB = pathlib.Path(__file__).resolve().parents[2] / "web" / "src"


def _read(rel: str) -> str:
    return (WEB / rel).read_text(encoding="utf-8")


def test_list_messages_tolerates_forbidden() -> None:
    """listMessages 必须把 403/404 容错成空列表，不能往上抛。"""
    src = _read("api/http.ts")
    start = src.index("async listMessages(")
    body = src[start:start + 1600]
    assert "AUTH_FORBIDDEN" in body, "listMessages 未处理 AUTH_FORBIDDEN"
    assert "NOT_FOUND" in body, "listMessages 未处理 NOT_FOUND"
    assert "msgs = []" in body, "listMessages 未降级为空列表"


def test_open_tolerates_auxiliary_failures() -> None:
    """open() 里 messages/segments/timeline 任一失败都不该阻断会话打开。"""
    src = _read("stores/chat.ts")
    start = src.index("async function open(")
    body = src[start:start + 2000]
    assert "Promise.all" in body, "open 未并发拉取附属数据"
    assert body.count(".catch(") >= 3, "三个附属请求都应各自容错"


def test_get_conversation_returns_null_on_forbidden() -> None:
    """getConversation 对 403 返回 null（既有行为，防回归）。"""
    src = _read("api/http.ts")
    start = src.index("async getConversation(")
    body = src[start:start + 700]
    assert "AUTH_FORBIDDEN" in body and "return null" in body


def test_chat_view_replaces_stale_url_id() -> None:
    """ChatView 打开后要把 URL 里的旧会话 id 换成实际会话 id。

    不换的话，刷新会再次请求那个不可访问的 id，形成 403 循环。
    """
    src = _read("views/ChatView.vue")
    assert "router.replace(`/chat/${chat.conv.id}`)" in src, "未把 URL 同步成实际会话 id"


def test_backend_forbidden_is_correct() -> None:
    """后端 403 是权限保护，不是缺陷——不能被"修"成静默通过。

    校验实际在 `services/chat.py`（不在 api/v1/chat.py，那是路由层）。
    """
    root = pathlib.Path(__file__).resolve().parents[1]  # server/
    src = (root / "app" / "services" / "chat.py").read_text(encoding="utf-8")
    assert "AUTH_FORBIDDEN" in src, "后端会话归属校验丢失"
    assert "无权访问该会话" in src
