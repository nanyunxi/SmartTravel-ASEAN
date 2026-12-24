"""RAG 用户重问率检测（12-24 Task 2）。

**只埋点、不改回答、不改 SSE**。在用户再次发消息时检查同一会话最近一次 RAG
回答记录（进程内轻量 dict，不改表结构、不写数据库），命中以下任一即记
`rag_reask` 日志：

a) 命中四语「没懂 / 不对 / 还是… / 重新说 / 换个说法」等重问词；
b) 同一 POI + 同一事实类别（rule_route 相同）再次提问；
c) 与上一条问题归一化后高度相似（相等 / 包含 / difflib ≥ 0.8）。

任何异常静默吞掉，不影响主流程。记录读取后即清除（一轮对话只比较紧邻的上一条）。
"""
from __future__ import annotations

import logging
import re
import threading
import time
import unicodedata
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any

logger = logging.getLogger("zhiyou.agent.rag_reask")

#: 四语重问词表（小写匹配；子串命中即算）。
REASK_PHRASES: dict[str, tuple[str, ...]] = {
    "zh": ("没懂", "没明白", "不明白", "看不懂", "听不懂", "什么意思", "不对",
            "不是这个", "错了", "还是没", "重新说", "重说", "再说一遍", "再说一次",
            "换个说法", "换一种说法", "答非所问", "说清楚点", "讲清楚", "还是不懂",
            "搞不懂", "你确定吗", "确定吗"),
    "en": ("didn't understand", "don't understand", "not clear", "confused",
           "not right", "that's wrong", "wrong answer", "still don't",
           "say again", "repeat", "rephrase", "in other words", "what do you mean",
           "doesn't answer", "are you sure"),
    "vi": ("không hiểu", "chưa hiểu", "không rõ", "sai rồi", "không đúng",
           "sai à", "nói lại", "giải thích lại", "ý gì", "vẫn không",
           "cách khác", "lặp lại", "có chắc không"),
    "th": ("ไม่เข้าใจ", "ไม่เห็นเข้าใจ", "ไม่ชัดเจน", "ไม่ถูก", "ผิดแล้ว",
           "ผิดหรือเปล่า", "พูดใหม่", "อธิบายใหม่", "หมายความว่า", "ยังไม่เข้าใจ",
           "แทนอีกแบบ", "พูดอีกครั้ง", "แน่ใจไหม"),
}

#: 会话记录上限（防止内存无限增长）。
_MAX_RECORDS = 4096

_LOCK = threading.Lock()
_RECORDS: dict[str, dict[str, Any]] = {}


def all_reask_phrases() -> tuple[str, ...]:
    return tuple(p for ps in REASK_PHRASES.values() for p in ps)


def match_reask_phrase(text: str) -> str | None:
    """命中四语重问词返回词条，否则 None。"""
    low = (text or "").strip().lower()
    if not low:
        return None
    for ps in REASK_PHRASES.values():
        for p in ps:
            if p in low:
                return p
    return None


def normalize_query(text: str) -> str:
    """归一化：NFKC、小写、只保留字母数字与 CJK/泰文，去掉空白与标点。"""
    t = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"[^\w\u4e00-\u9fff\u0e00-\u0e7f]+", "", t)


def is_similar_query(prev_q: str, cur_q: str) -> bool:
    a = normalize_query(prev_q)
    b = normalize_query(cur_q)
    if not a or not b:
        return False
    if a == b:
        return True
    if min(len(a), len(b)) >= 4 and (a in b or b in a):
        return True
    return SequenceMatcher(None, a, b).ratio() >= 0.8


def _parse_ts(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except Exception:
            return None
    return None


def detect_reask(
    prev: dict[str, Any],
    text: str,
    *,
    now: float | None = None,
    window_s: float = 120.0,
    db: Any = None,
) -> tuple[bool, list[str], float]:
    """比较上一条 RAG 回答记录与本次输入，返回 (是否重问, 命中原因列表, 距上条秒数)。

    只做判定，不读写全局状态；异常返回 (False, [], 0.0)。
    """
    try:
        ts = _parse_ts(prev.get("ts"))
        if ts is None:
            return False, [], 0.0
        now_v = time.time() if now is None else float(now)
        elapsed = now_v - ts
        if elapsed < 0 or elapsed > float(window_s):
            return False, [], max(0.0, elapsed)

        reasons: list[str] = []
        phrase = match_reask_phrase(text)
        if phrase:
            reasons.append(f"phrase:{phrase}")

        # 同一 POI + 同一事实类别
        cur_tool = None
        try:
            from app.agent import qa_router

            cur_tool = qa_router._rule_route(text)
        except Exception:
            cur_tool = None
        same_rule = bool(cur_tool and prev.get("rule_route")
                         and cur_tool == prev.get("rule_route"))
        if same_rule:
            prev_pois = set(prev.get("poi") or [])
            cur_pois: set[str] = set()
            if db is not None:
                try:
                    from app.agent.rag_generation import mentioned_poi_zh_names

                    cur_pois = set(mentioned_poi_zh_names(db, text) or ())
                except Exception:
                    cur_pois = set()
            if not cur_pois:
                # DB 不可用时退化为「上条 POI 名出现在新问句里」
                cur_pois = {p for p in prev_pois if p and p in (text or "")}
            if prev_pois & cur_pois:
                reasons.append("same_poi_same_fact")

        if is_similar_query(str(prev.get("query") or ""), text):
            reasons.append("similar_query")
        return bool(reasons), reasons, max(0.0, elapsed)
    except Exception:
        return False, [], 0.0


def record_rag_turn(
    conv_id: Any,
    *,
    query: str,
    answer_source: str = "rag",
    route: str = "rag",
    poi: list[str] | None = None,
    rule_route: str | None = None,
    lang: str | None = None,
    latency_ms: int = 0,
    ts: float | None = None,
) -> None:
    """记录最近一次 RAG 路由回答（进程内，按会话 id）。异常静默。"""
    try:
        if conv_id in (None, ""):
            return
        rec = {"route": route, "answer_source": answer_source,
               "query": query or "", "poi": list(poi or []),
               "rule_route": rule_route or None, "lang": lang,
               "latency_ms": int(latency_ms or 0),
               "ts": time.time() if ts is None else float(ts)}
        with _LOCK:
            if len(_RECORDS) >= _MAX_RECORDS and str(conv_id) not in _RECORDS:
                # 丢最早写入的一条（简洁够用，非精确 LRU）
                _RECORDS.pop(next(iter(_RECORDS)))
            _RECORDS[str(conv_id)] = rec
    except Exception:
        pass


def pop_record(conv_id: Any) -> dict[str, Any] | None:
    try:
        if conv_id in (None, ""):
            return None
        with _LOCK:
            return _RECORDS.pop(str(conv_id), None)
    except Exception:
        return None


def clear_records() -> None:
    with _LOCK:
        _RECORDS.clear()


def check_and_log_reask(
    conv_id: Any,
    text: str,
    *,
    db: Any = None,
    window_s: float = 120.0,
    now: float | None = None,
) -> bool:
    """取出该会话上一条 RAG 记录并判定；命中记 `rag_reask` 日志并返回 True。

    无论是否命中都会清除旧记录（一轮只比较紧邻的上一条）。异常静默返回 False。
    """
    try:
        prev = pop_record(conv_id)
        if not prev:
            return False
        hit, reasons, elapsed = detect_reask(prev, text, now=now,
                                             window_s=window_s, db=db)
        if not hit:
            return False
        logger.info("rag_reask", extra={"extra_fields": {
            "prev_route": prev.get("route"),
            "prev_answer_source": prev.get("answer_source"),
            "prev_poi": prev.get("poi"),
            "same_rule_route": any(r == "same_poi_same_fact" for r in reasons),
            "reasons": reasons,
            "lang": prev.get("lang"),
            "latency": round(elapsed, 3),
            "latency_ms": int(round(elapsed * 1000)),
            "prev_latency_ms": prev.get("latency_ms"),
            "query_hash_len": len(text or ""),
        }})
        return True
    except Exception:
        return False
