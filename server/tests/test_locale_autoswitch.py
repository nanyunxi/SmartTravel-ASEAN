"""语种自动切换：用户整句用另一门语言说话时，会话与界面都跟着切。

守的是真机实测的那条：界面默认 vi-VN，中文用户打中文，系统却继续用越南语追问，
用户看到的是「它听不懂我说话」。旧实现只发了一个 `retry_once` 事件，
而前端只处理 `forced_declared`——两边都没人消费，语种永远不变。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent import locale as locale_mod  # noqa: E402
from app.agent.fsm import AgentFSM  # noqa: E402


class _Conv:
    def __init__(self, slots=None):
        self.id = 1
        self.user_id = None
        self.guest_id = "g"
        self.title = "x"
        self.ask_round = 0
        self.slots = slots or {"locale": "vi-VN"}
        self.session_generation = 1
        self.session_state_version = 1
        self.active_state = "EXTRACT"
        self.last_active_at = None


async def _no_llm(text, base, locale):  # noqa: ANN001, ARG001
    return None


# ---------------- 判据（纯函数） ----------------


@pytest.mark.parametrize("text,detected,declared,expect", [
    ("我想去桂林和阳朔玩两天", "zh-CN", "vi-VN", True),
    ("Tôi muốn đi Quế Lâm hai ngày", "vi-VN", "zh-CN", True),
    # 短语/地名不算：越南用户打一句「桂林」也是汉字，但那是地名不是语种
    ("桂林", "zh-CN", "vi-VN", False),
    ("九点", "zh-CN", "vi-VN", False),
    # 同语种不切
    ("我想去桂林", "zh-CN", "zh-CN", False),
    # 拉丁字母低置信（0.6）不切，避免把英文单词误判成整句英文
    ("Guilin", "en", "vi-VN", False),
])
def test_should_auto_switch(text, detected, declared, expect) -> None:
    conf = 0.6 if detected == "en" else 0.9
    assert locale_mod.should_auto_switch(detected, declared, conf, text) is expect


# ---------------- 端到端：事件 + 会话槽位都切 ----------------


@pytest.mark.asyncio
async def test_chinese_user_on_vi_ui_switches(monkeypatch) -> None:
    """界面是 vi-VN，用户用中文整句说话 → 会话切到 zh-CN，并通知前端切 UI。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv({"locale": "vi-VN"})
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "我想去桂林和阳朔玩两天"})]

    loc = [e for e in events if e["event"] == "locale"]
    assert loc, "没有发出 locale 事件"
    assert loc[0]["data"]["action"] == "auto_switch"
    assert loc[0]["data"]["detected"] == "zh-CN"
    assert conv.slots.get("locale") == "zh-CN", "会话语种没有落库"


@pytest.mark.asyncio
async def test_short_place_name_does_not_switch(monkeypatch) -> None:
    """只回一个地名（「桂林」）不触发切换——那是名字，不是语言。"""
    monkeypatch.setattr("app.agent.fsm._extract_with_llm", _no_llm)
    conv = _Conv({"locale": "vi-VN"})
    fsm = AgentFSM(None, conv, anon=False, user_id=None, guest_id="g")
    events = [ev async for ev in fsm.run({"text": "桂林"})]

    assert not [e for e in events if e["event"] == "locale" and e["data"]["action"] == "auto_switch"]
    assert conv.slots.get("locale") == "vi-VN"
