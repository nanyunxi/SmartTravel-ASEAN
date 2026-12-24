"""回答守卫：数字可溯源、引用白名单、内部字段/权限泄露、语言一致性。

为什么抽成公共模块（2026-12-22 Task 2）
------------------------------------------
原先这套守卫只服务于单轮 RAG 生成（`rag_generation.validate_rag_output`）。
**ReAct 问答轨最终回答同样会踩 P0-1（无出处却带数字）与 P0-2（数字与出处矛盾）**，
两处必须复用同一套判定口径，否则同一批数字在两条链路上标准不一。

本模块是**纯函数、无副作用、无网络/数据库依赖**，只做字符串判定，便于单测。

规则码
------
- `number_not_traceable`：answer 中的数字在证据（出处原文/引用）里找不到。
- `citation_chunk_not_allowed`：citations 的 chunk_id/doc_title 不在白名单。
- `citation_source_tag_not_allowed`：answer 里的 `[来源: 标题]` 不在白名单。
- `internal_field_leak`：answer 泄露内部字段名或提示词。
- `permission_word_leak`：public 用户的回答命中会员/折扣等分级敏感词。
- `language_mismatch`：answer 语言与要求语种不符。

归一化口径
----------
数字一律去千分位逗号再比对；`1,200` 与 `1200` 视为同一数字。
"""
from __future__ import annotations

import re
from typing import Any

#: 数字串（含千分位逗号、小数、范围里的分隔符）。
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
#: `[来源: 标题]` / `[来源：标题]`。
_SOURCE_TAG_RE = re.compile(r"\[来源\s*[:：]\s*([^\[\]|]?[^\[\]]*?)\]")

#: answer 里不得出现的内部字段名 / 提示词词。
_INTERNAL_WORDS = (
    "chunk_id", "access_level", "doc_title", "used_fact",
    "intent_type", "confidence", "score", "rag-optimized", "系统提示词",
)

#: 分级权限敏感词（public 用户不得出现）。
_VIP_WORDS = ("VIP", "vip", "会员", "内部价", "内部折扣", "折扣", "5 折", "五折")

#: 泰语字符、越南语变音符、CJK 字符（语言启发式检测用）。
_THAI_RE = re.compile(r"[\u0e00-\u0e7f]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_VI_CHARS_RE = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩị"
    r"òóỏõọồốổỗộờớởỡợùúủũụừửữựỳýỷỹỵ]")
_VI_WORDS = ("không", "của", "người", "được", "bạn", "và", "là", "có", "cho")
_EN_WORDS = ("the", "and", "is", "are", "you", "can", "not", "for", "with", "to")


def _nums(text: str) -> list[str]:
    """归一化数字：去千分位逗号；整数值去掉小数尾巴。"""
    out: list[str] = []
    for raw in _NUM_RE.findall(text or ""):
        c = raw.replace(",", "")
        try:
            v = float(c)
            out.append(str(int(v)) if v.is_integer() else c)
        except ValueError:
            out.append(c)
    return out


def _as_evidence_text(evidence: Any) -> str:
    """把证据统一成字符串：支持 str / list[str] / list[dict]。"""
    if evidence is None:
        return ""
    if isinstance(evidence, str):
        return evidence
    parts: list[str] = []
    for item in evidence:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            parts.append(" ".join(str(v) for v in item.values() if v))
    return "\n".join(parts)


def check_numbers(answer: str, evidence: Any) -> list[str]:
    """数字守卫：answer 中每个数字都能在证据里找到原样出处。

    Returns:
        违规列表；空列表表示通过。
    """
    text = (answer or "").strip()
    if not text:
        return []
    allowed = set(_nums(_as_evidence_text(evidence)))
    missing = [n for n in _nums(text) if n not in allowed]
    if missing:
        return [f"number_not_traceable: {','.join(dict.fromkeys(missing))}"]
    return []


def _allowed_ids_and_titles(allowed_chunks: Any) -> tuple[set[str], set[str]]:
    ids: set[str] = set()
    titles: set[str] = set()
    if allowed_chunks is None:
        return ids, titles
    items = allowed_chunks
    if isinstance(items, (str, dict)):
        items = [items]
    for c in items:
        if isinstance(c, dict):
            cid = c.get("chunk_id")
            if cid is not None:
                ids.add(str(cid))
            t = c.get("doc_title")
            if t:
                titles.add(str(t))
        elif c:
            ids.add(str(c))
    return ids, titles


def check_citations(answer: str, citations: Any, allowed_chunks: Any) -> list[str]:
    """引用白名单：citations 的 chunk_id/doc_title 必须在本次上下文白名单内。

    - `citations` 为空时只校验 answer 里的 `[来源: 标题]`。
    - `citations` 每项是 dict（chunk_id/doc_title/used_fact）或字符串。

    Returns:
        违规列表；空列表表示通过。
    """
    issues: list[str] = []
    ids, titles = _allowed_ids_and_titles(allowed_chunks)

    items = citations if isinstance(citations, list) else []
    for c in items:
        if isinstance(c, dict):
            cid = c.get("chunk_id")
            if cid is not None and str(cid) not in ids:
                issues.append(f"citation_chunk_not_allowed: {cid}")
            t = c.get("doc_title")
            if t and str(t) not in titles:
                issues.append(f"citation_source_tag_not_allowed: {t}")
        elif c:
            if str(c) not in ids:
                issues.append(f"citation_chunk_not_allowed: {c}")

    for m in _SOURCE_TAG_RE.finditer(answer or ""):
        title = m.group(1).strip()
        if title and titles and title not in titles:
            issues.append(f"citation_source_tag_not_allowed: {title}")
    # 去重：同一 title 可能同时出现在 citations 与 answer 的 [来源:] 里，只报一次。
    unique: list[str] = []
    seen: set[str] = set()
    for i in issues:
        if i not in seen:
            seen.add(i)
            unique.append(i)
    return unique


def check_internal_leak(answer: str) -> list[str]:
    """内部字段/提示词泄露：answer 不得出现内部字段名。"""
    low = (answer or "").lower()
    hits = [w for w in _INTERNAL_WORDS if w.lower() in low]
    if hits:
        return [f"internal_field_leak: {','.join(hits)}"]
    return []


def check_permission_words(answer: str, access_level: str = "public") -> list[str]:
    """权限守卫：public 用户不得出现会员/折扣等分级敏感词。"""
    if (access_level or "public").strip().lower() != "public":
        return []
    text = answer or ""
    for w in _VIP_WORDS:
        if w in text:
            return [f"permission_word_leak: {w}"]
    return []


def check_language(answer: str, user_lang: str | None) -> list[str]:
    """语言检查：answer 语言须与 user_lang 一致（宽松，放行专有名词/数字）。

    只拦**明显不匹配**（如要求泰语却整段中文），不追求完美判定。
    """
    if not user_lang:
        return []
    raw = (answer or "").strip()
    if not raw:
        return []
    # 来源标注 `[来源: 文档标题]` 是元数据（文档标题恒为中文），不代表回答语言；
    # 否则英文短答 + 中文来源标题会被语言守卫误判为「未用 en 输出」（评测实测）。
    text = _SOURCE_TAG_RE.sub("", raw).strip()
    if not text:
        text = raw
    # 纯数字/时间/符号的回答（如开放时间 "09:30-22:00"）无法判语种，放行；
    # 否则短时间类中文回答会被误判成「未用 zh-CN 输出」（评测实测）。
    if not re.search(r"[^\W\d_]", text):
        return []
    lang = user_lang.strip().lower()
    low = text.lower()

    if lang.startswith("zh"):
        if len(_CJK_RE.findall(text)) >= 2:
            return []
        return ["language_mismatch: 未用 zh-CN 输出"]
    if lang.startswith("th"):
        if len(_THAI_RE.findall(text)) >= 2:
            return []
        return ["language_mismatch: 未用 th-TH 输出"]
    if lang.startswith("vi"):
        if _VI_CHARS_RE.search(text) or any(w in low for w in _VI_WORDS):
            return []
        return ["language_mismatch: 未用 vi-VN 输出"]
    if lang.startswith("en"):
        cjk = len(_CJK_RE.findall(text))
        if len(re.findall(r"[A-Za-z]", text)) >= 3 and cjk <= max(2, int(len(text) * 0.3)):
            return []
        return ["language_mismatch: 未用 en 输出"]
    return []


def check_answer(
    answer: str,
    *,
    evidence: Any = "",
    citations: Any = None,
    allowed_chunks: Any = None,
    access_level: str = "public",
    user_lang: str | None = None,
    require_language: bool = True,
) -> list[str]:
    """一次性跑全部守卫，返回合并的违规列表（规则码 + 描述）。

    `require_language=False` 时跳过语言检查（ReAct 轨只跑数字/内部/权限守卫）。
    """
    issues: list[str] = []
    issues += check_numbers(answer, evidence)
    issues += check_citations(answer, citations, allowed_chunks)
    issues += check_internal_leak(answer)
    issues += check_permission_words(answer, access_level)
    if require_language:
        issues += check_language(answer, user_lang)
    return issues


def downgrade_number_sentences(answer: str, evidence: Any) -> str:
    """把「无出处数字句」降级为固定提示，保留其余句子。

    用于 ReAct 守卫重生成仍失败时的兜底：**不得整段回答丢失**。
    """
    text = (answer or "").strip()
    if not text:
        return text
    # 按中文句读与换行切句；英文按 .!? 兜底。
    pieces = re.split(r"(?<=[。！？!?\n])|(?<=\.(?=\s|$))", text)
    out: list[str] = []
    for piece in pieces:
        if not piece:
            continue
        if _NUM_RE.search(piece) and check_numbers(piece, evidence):
            out.append("暂无确切数字，建议向官方确认。")
        else:
            out.append(piece)
    return "".join(out)
