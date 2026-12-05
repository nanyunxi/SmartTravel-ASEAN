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


def mismatch_warning(declared: str) -> dict:
    return {"code": "LOCALE_MISMATCH", "message": f"Answered in the language you selected ({declared}).", "refs": []}
