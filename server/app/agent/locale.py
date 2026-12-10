"""语言检测（设计文档 §10.3）。

模型自报 + Unicode 区块启发式复核；不一致或置信度 <0.7 时只重试一次，仍不一致按用户
locale 生成并带 `LOCALE_MISMATCH` 警告。**不允许只靠提示词约束语种。**
"""
from __future__ import annotations

import re

_THAI_RE = re.compile(r"[\u0e00-\u0e7f]")
_VIET_RE = re.compile(r"[\u1ea0-\u1ef9]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_LATIN_RE = re.compile(r"[a-zA-Z]")


def detect(text: str) -> tuple[str, float]:
    """返回 (detected_locale, confidence)。"""
    if not text:
        return "en", 0.0
    if _THAI_RE.search(text):
        return "th-TH", 0.95
    if _VIET_RE.search(text):
        return "vi-VN", 0.95
    if _CJK_RE.search(text):
        return "zh-CN", 0.9
    if _LATIN_RE.search(text):
        return "en", 0.6
    return "en", 0.3


def compare(detected: str, declared: str, confidence: float, retry_budget: int = 1) -> dict:
    """返回 `{action}`：none / retry_once / forced_declared。"""
    if detected == declared and confidence >= 0.7:
        return {"action": "none"}
    if retry_budget > 0:
        return {"action": "retry_once"}
    return {"action": "forced_declared"}


#: 触发自动切换的最小置信度。四种语言靠 Unicode 区块判定，命中即 0.9+，
#: 所以这个阈值实际只在「拉丁字母」这类低置信（0.6）情况下拦住误判。
AUTO_SWITCH_MIN_CONFIDENCE = 0.85

#: 触发自动切换的最小文本长度（去掉空白后）。
#: 为什么要长度门槛：越南用户打一句「桂林」也是汉字（0.9），但那是地名不是语种。
#: 整句说话（≥6 字）才认为他确实在用这门语言沟通。
AUTO_SWITCH_MIN_CHARS = 6


def should_auto_switch(detected: str, declared: str, confidence: float, text: str) -> bool:
    """用户是否在用另一门语言**整句**说话，应当把会话切过去。

    为什么需要它：旧实现只发一个 `retry_once` 事件（没有任何消费方），
    于是界面是越南语、用户打中文、系统继续用越南语追问——用户看到的是
    「它听不懂我说话」，实际是语种从没跟着人走。
    """
    if detected == declared:
        return False
    if confidence < AUTO_SWITCH_MIN_CONFIDENCE:
        return False
    return len((text or "").strip()) >= AUTO_SWITCH_MIN_CHARS


def mismatch_warning(declared: str) -> dict:
    return {"code": "LOCALE_MISMATCH", "message": f"Answered in the language you selected ({declared}).", "refs": []}
