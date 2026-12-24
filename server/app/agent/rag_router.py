"""RAG 单点事实快路径的路由判定（Task 5，flag 默认关闭）。

`should_use_rag()` 只在以下条件**全部**满足时返回 True：
1. `RAG_FAST_PATH=true`（默认 false → 整个模块不生效，旧链路零回归）；
2. `intent.intent == "fact_query"`；
3. `qa_router._rule_route(text)` ∈ {fact_hours, fact_ticket, fact_taboo, fact_transfer}；
4. 文本**只命中一个**工具信号（复合问法走 ReAct）+ 没有 recommend_pois 信号；
5. 没有 `pending_ask`（追问中不走快路径）；
6. 无待消解指代（"它/这个/那里/那几点"等，含英/越/泰对应词）：若出现指代词必须
   有**明确 POI 名**，否则走 ReAct；
7. **必须有明确目标**：查询显式命中库内 POI 名/短名/城市名，或上下文/槽位已解析出
   明确目标（context 的 poi/poi_name/target_poi）；否则裸问题（「门票多少钱」
   「几点开门」「开放时间」）走 ReAct 追问/消歧；
8. 超长查询（>500 字符）→ 不启用 RAG。

分工（不可互相替代）
------------------
- **接地守卫** `rag_generation._poi_grounding_ok` 负责「库外实体错答」——查询点名了
  库外景点（北京故宫/上海迪士尼）时拒答；
- **路由条件**（本模块）负责「无目标乱答」——查询没点名任何目标时根本不进 RAG。
两者一个在生成层事后拦，一个在路由层事前拦：去掉任一个都会漏一类错误。

为什么不用 `qa_router.has_other_tool_signal(text)` 直接判复合
-------------------------------------------------------------
`has_other_tool_signal` 的语义是「除推荐以外的其他工具信号」，它的正则会命中
**单点事实查询自身的词**（几点/门票/多少钱…），所以对任何 fact_query 都返回 True。
若直接 `not has_other_tool_signal(text)`，快路径永远不触发。这里改为：
收集所有命中的工具规则（`_RULE_PATTERNS`），若存在**除主工具外**的工具信号才判复合。
"""
from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

logger = logging.getLogger("zhiyou.agent.rag_router")

FACT_TOOLS: frozenset[str] = frozenset(
    {"fact_hours", "fact_ticket", "fact_taboo", "fact_transfer"}
)

#: recommend_pois 信号（_RULE_PATTERNS 不含推荐，单独判）。
_RECOMMEND_RE = re.compile(
    r"(推荐|必去|值得去|好玩|去哪玩|去哪儿玩|怎么玩|怎么安排|"
    r"recommend|must[\s-]?see|worth visiting|đề xuất|gợi ý|แนะนำ)", re.I)

#: 待消解指代（命中且无明确 POI 名 → 走 ReAct）。含中文/英/越/泰对应词。
_PRONOUN_RE = re.compile(
    r"(它|这个|那个|那里|这里|那儿|这儿|那边|这边|该景区|上述景区|上述景点|"
    r"那几点|那什么时候|那时|"
    r"\b(?:it|this|that|there|here)\b|"
    r"\bnó\b|\bđó\b|khu đó|nơi đó|\bkia\b|\bđấy\b|chỗ đó|"
    r"มัน|นั้น|ที่นั่น|ที่นี่)", re.I)

#: 超长查询阈值（字符数，>500 不启用 RAG）
MAX_RAG_QUERY_CHARS = 500


def matched_tool_kinds(text: str) -> set[str]:
    """文本命中了哪些规则工具（不看顺序，用于判复合）。"""
    from app.agent import qa_router

    out: set[str] = set()
    for pattern, tool in qa_router._RULE_PATTERNS:
        try:
            if pattern.search(text or ""):
                out.add(tool)
        except Exception:
            continue
    return out


def has_coreference(text: str) -> bool:
    return bool(_PRONOUN_RE.search(text or ""))


# ------------------------------------------------------------------ 灰度比例分流
def stable_rollout_bucket(key: str) -> float:
    """把稳定标识映射到 [0,1) 的确定性桶（sha256 前 8 位十六进制 / 2^32）。"""
    h = hashlib.sha256((key or "").encode("utf-8")).hexdigest()
    return int(h[:8], 16) / float(0x100000000)


def rollout_key_for(*, text: str, user_id: Any = None, guest_id: Any = None,
                    conv_id: Any = None) -> tuple[str, str]:
    """取分桶 key。优先级：user_id > guest_id > conv.id > query_hash（兜底）。

    兜底 query_hash 只保证同一问法结果稳定，不保证同一用户跨问法一致；
    正常会话（有 user/guest/conv）不会落到兜底。
    """
    if user_id not in (None, ""):
        return f"user:{user_id}", "user_id"
    if guest_id not in (None, ""):
        return f"guest:{guest_id}", "guest_id"
    if conv_id not in (None, ""):
        return f"conv:{conv_id}", "conv_id"
    h = hashlib.md5((text or "").strip().encode("utf-8")).hexdigest()[:16]
    return f"query:{h}", "query_hash"


def rollout_state(*, text: str = "", bucket_key: str | None = None,
                  key_kind: str | None = None, flag: bool | None = None,
                  ratio: float | None = None) -> dict[str, Any]:
    """灰度分桶状态（只读，不抛异常），供路由判定与埋点共用。

    语义：`RAG_FAST_PATH` 是总闸（false 时任何比例都不启用）；为 true 且
    `ratio > 0` 时 `bucket < ratio` 才命中；ratio=0 全不启用、ratio>=1 全启用。
    """
    try:
        s = None
        if flag is None or ratio is None:
            from app.core.config import get_settings

            s = get_settings()
        if flag is None:
            flag = bool(getattr(s, "rag_fast_path", False))
        if ratio is None:
            ratio = float(getattr(s, "rag_fast_path_ratio", 0.0))
        try:
            ratio = max(0.0, min(1.0, float(ratio)))
        except Exception:
            ratio = 0.0
        if bucket_key is None:
            bucket_key, _k = rollout_key_for(text=text)
            key_kind = key_kind or _k
        bucket = stable_rollout_bucket(bucket_key)
        hit = bool(flag and ratio > 0.0 and (ratio >= 1.0 or bucket < ratio))
        return {"enabled": bool(flag), "rollout_ratio": round(ratio, 6),
                "bucket": round(bucket, 6), "bucket_hit": hit,
                "bucket_key_kind": key_kind or "provided",
                "bucket_key": bucket_key}
    except Exception:
        return {"enabled": False, "rollout_ratio": 0.0, "bucket": 0.0,
                "bucket_hit": False, "bucket_key_kind": "error", "bucket_key": ""}


def should_use_rag(
    *,
    text: str,
    intent: Any,
    db: Any = None,
    pending_ask: str | None = None,
    flag: bool | None = None,
    context: dict[str, Any] | None = None,
    ratio: float | None = None,
    bucket_key: str | None = None,
) -> bool:
    """快路径路由判定（纯判定，不产生副作用）。

    Task 1（12-24）：`RAG_FAST_PATH=false` 为总闸；`true` 时还需按稳定标识分桶
    `bucket < RAG_FAST_PATH_RATIO`（默认 0 → 不启用；ratio=1 全启用）。
    任一条件不满足即返回 False → 调用方继续走原 ReAct。任何异常也返回 False。
    """
    try:
        state = rollout_state(text=text, bucket_key=bucket_key, flag=flag, ratio=ratio)
        if not state["enabled"]:
            return False
        if not state["bucket_hit"]:
            return False
        if getattr(intent, "intent", None) != "fact_query":
            return False
        if pending_ask:
            return False

        src = text or ""
        # 超长查询（>500 字符）→ 不启用 RAG（走原 ReAct）
        if len(src) > MAX_RAG_QUERY_CHARS:
            return False

        from app.agent import qa_router

        tool = qa_router._rule_route(src)
        if tool not in FACT_TOOLS:
            return False

        # 复合问法：除主工具外还命中别的规则工具 → 走 ReAct
        tools = matched_tool_kinds(src)
        if tools - {tool}:
            return False
        # 推荐信号：走 ReAct
        if _RECOMMEND_RE.search(src):
            return False

        # 明确目标：查询显式命中库内 POI 名/短名/城市名，或上下文已解析出明确 POI。
        explicit = False
        try:
            from app.agent import rag_generation as _rg

            explicit = bool(_rg.known_poi_mentioned(db, src))
        except Exception:
            explicit = False
        ctx = context or {}
        ctx_target = any(str(ctx.get(k) or "").strip()
                         for k in ("poi", "poi_name", "target_poi"))
        if not explicit and not ctx_target:
            # 裸问题（「门票多少钱」「几点开门」「开放时间」）→ ReAct 追问/消歧
            return False

        # 指代：无明确 POI 名/城市/上下文 target → 走 ReAct（多轮指代交给 ReAct）
        if has_coreference(src) and not explicit and not ctx_target:
            return False
        return True
    except Exception as ex:  # 判定失败绝不拦路 → 走原链路
        logger.warning("rag_router_failed", extra={"extra_fields": {"err": str(ex)[:120]}})
        return False
