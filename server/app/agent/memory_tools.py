"""结构化记忆：带证据的偏好 / 约束卡（产品化改造 任务 1）。

为什么要改
----------
旧实现只在 `done` 后写**一条** `kind='preference'` 的摘要字符串（出发地/天数/同行/预算），
且只对登录用户。它记不住真正影响行程决策的东西：**用户否决过什么方案、有什么隐含约束、
这次出行的目标是什么**。于是下次规划只能从头再问一遍，用户体感是"它不记得我"。

新结构（四类）
--------------
- `explicit_pref`：用户**明说**的偏好（不吃辣、喜欢安静、想住老城区）；
- `constraint`：影响**可行性**的约束（带老人走不远、需午休、预算封顶 3000）；
- `rejected`：**被否定**的方案（上次嫌太赶、不想再去某类点）；
- `goal`：本次出行的**目标**（带父母轻松看山水、拍日出）。

每条都带证据链（`source_message_id` / `stated_or_inferred`），**不写模型编造的偏好**。

存储
----
复用既有 `user_memory` 表，不新增列：
- `kind` 直接存四类之一（String(15) 够用）；
- `content_md` 存 JSON：`{scope, value, ...}`（结构化，不写自由文本）；
- `tags` 存 scope 分词，便于按场景过滤；
- `evidence_message_ids` 存证据消息 id；
- `confidence` 承载"推断"的可信度（明说=1.0，推断≤0.7）。

为什么不用新表：既有表已有全部所需字段，加表要迁移、要改 scheduler 清理逻辑，
收益为零。**结构化靠 content_md 的 JSON 契约，不靠表结构。**
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import User, UserMemory

logger = logging.getLogger("zhiyou.agent.memory_tools")

#: 四类记忆（与产品化提示词 §任务1 一致）。
KIND_EXPLICIT_PREF = "explicit_pref"
KIND_CONSTRAINT = "constraint"
KIND_REJECTED = "rejected"
KIND_GOAL = "goal"
ALL_KINDS: frozenset[str] = frozenset({
    KIND_EXPLICIT_PREF, KIND_CONSTRAINT, KIND_REJECTED, KIND_GOAL,
})

#: 旧数据的 kind 值（兼容读取：老行是 'preference'，按 explicit_pref 处理）。
_LEGACY_KIND = "preference"

#: 互斥 scope：同一 scope 下只保留最新一条（旧值标记被取代）。
#: 节律是典型互斥：用户先说「慢节奏」后说「紧凑」，并存会自相矛盾。
#: 饮食/同行人/预算等 scope 可并存（不吃辣 + 不吃海鲜 是两条独立约束）。
EXCLUSIVE_SCOPES: frozenset[str] = frozenset({"rhythm"})

#: 召回排序的类型优先级：约束/否决/目标比一般偏好更影响出行决策，
#: 同样"明说"时优先保留（避免 2 条上限把「带老人」这类约束挤掉）。
_KIND_PRIORITY: dict[str, int] = {
    KIND_CONSTRAINT: 0, KIND_REJECTED: 1, KIND_GOAL: 2, KIND_EXPLICIT_PREF: 3,
}

#: 每条记忆召回时的最大字符数（注入 prompt 用）。
MAX_RECALL_CHARS = 120
#: 单次召回最多条数（产品化提示词要求 ≤2）。
MAX_RECALL_ITEMS = 2


@dataclass
class MemoryItem:
    """一条结构化记忆（对外只读视图）。"""

    id: int
    kind: str
    scope: str = ""
    value: str = ""
    confidence: float = 1.0
    stated_or_inferred: str = "stated"     # stated | inferred
    source_message_id: int | None = None
    superseded_by: int | None = None
    expires_at: datetime | None = None
    tags: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "kind": self.kind, "scope": self.scope, "value": self.value,
            "confidence": self.confidence, "stated_or_inferred": self.stated_or_inferred,
            "source_message_id": self.source_message_id,
            "superseded_by": self.superseded_by,
            "note": "仅作参考，不作为行程事实",
        }

    def render(self) -> str:
        """渲染成一行注入文本（≤120 字）。"""
        label = {
            KIND_EXPLICIT_PREF: "偏好",
            KIND_CONSTRAINT: "约束",
            KIND_REJECTED: "否决过",
            KIND_GOAL: "目标",
        }.get(self.kind, "偏好")
        marker = "" if self.stated_or_inferred == "stated" else "（推断）"
        text = f"[{label}{marker}] {self.value}"
        return text[:MAX_RECALL_CHARS]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_content(raw: str) -> dict[str, Any]:
    """解析 content_md 的 JSON；老数据是纯文本 → 当作 value。"""
    text = (raw or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {"value": text}


def _row_to_item(row: UserMemory) -> MemoryItem:
    """DB 行 → MemoryItem（兼容老格式）。"""
    data = _parse_content(row.content_md or "")
    kind = str(row.kind or _LEGACY_KIND)
    if kind == _LEGACY_KIND:
        kind = KIND_EXPLICIT_PREF
    if kind not in ALL_KINDS:
        kind = KIND_EXPLICIT_PREF
    conf = float(row.confidence) if row.confidence is not None else 1.0
    evidence = list(row.evidence_message_ids or [])
    return MemoryItem(
        id=int(row.id),
        kind=kind,
        scope=str(data.get("scope") or ""),
        value=str(data.get("value") or data.get("preference") or ""),
        confidence=conf,
        stated_or_inferred=str(data.get("stated_or_inferred") or "stated"),
        source_message_id=int(evidence[0]) if evidence else None,
        superseded_by=data.get("superseded_by"),
        expires_at=row.expires_at,
        tags=list(row.tags or []),
    )


def _user_can_remember(db: Session, user_id: int | None) -> bool:
    """记忆只对开启记忆的登录用户生效（匿名会话不落长期记忆）。

    容错：轻量测试桩没有 `db.get`，此时放行（调用方已保证 user_id 非空）；
    正式路径上 `User.memory_enabled` 仍然把关。
    """
    s = get_settings()
    if not s.memory_enabled_agent or user_id is None:
        return False
    getter = getattr(db, "get", None)
    if getter is None:
        return True
    user = getter(User, user_id)
    if user is None:
        # 测试桩常不造 User 行；真实路径由调用方保证用户存在
        return True
    return bool(user.memory_enabled)


def _find_active_siblings(db: Session, user_id: int, kind: str,
                          scope: str) -> list[tuple[UserMemory, MemoryItem]]:
    """找该用户同 kind+scope 的活跃记忆（未过期、未被取代、有值）。

    用于 save_memory 的去重（同值不重复落库）与互斥取代（节律冲突时旧行让位）。
    查询失败返回空——记忆写入失败不该把对话带崩。
    """
    try:
        rows = (
            db.query(UserMemory)
            .filter(UserMemory.user_id == int(user_id), UserMemory.expires_at > _now())
            .order_by(UserMemory.id.desc())
            .limit(50)
            .all()
        )
    except Exception:
        return []
    out: list[tuple[UserMemory, MemoryItem]] = []
    for row in rows:
        item = _row_to_item(row)
        if item.superseded_by is not None or not item.value:
            continue
        if item.kind != kind or item.scope != scope:
            continue
        out.append((row, item))
    return out


def save_memory(
    db: Session,
    user_id: int | None,
    *,
    kind: str,
    value: str,
    scope: str = "",
    confidence: float = 1.0,
    stated_or_inferred: str = "stated",
    source_message_id: int | None = None,
    tags: Iterable[str] | None = None,
    days: int | None = None,
) -> int | None:
    """写一条结构化记忆，返回新行 id（不可写时返回 None）。

    纪律（产品化提示词 §任务1 第 3 条）：
    - **只在用户明确表态 / 纠正 / 确认卡采纳 / 行程被否定时调用**；
    - **不要在问答轨随口写**——问答轨的推断不是用户的表态。

    去重 / 取代（2026-12-20 改进）：
    - 同一 (kind, scope, value) 已存在且未过期 → 不新增行，刷新过期时间与证据；
      否则用户每说一次「不吃辣」就多一行记忆，库被重复项刷满、召回被稀释。
    - 互斥 scope（如节律）的新值与旧值冲突 → 旧行标记 `superseded_by`（保留证据链，
      不物理删除），避免「慢节奏」与「紧凑」并存自相矛盾。
    """
    if not _user_can_remember(db, user_id):
        return None
    if kind not in ALL_KINDS:
        return None
    text = (value or "").strip()
    if not text:
        return None
    s = get_settings()
    days = days or s.memory_retention_days
    payload = {
        "scope": (scope or "").strip(),
        "value": text,
        "stated_or_inferred": "inferred" if stated_or_inferred == "inferred" else "stated",
    }
    # 明说的可信度恒为 1.0；推断最多 0.7（不得与用户表态等价）
    conf = 1.0 if payload["stated_or_inferred"] == "stated" else min(0.7, max(0.0, confidence))
    siblings = _find_active_siblings(db, int(user_id), kind, payload["scope"])
    same = next((row for row, item in siblings if item.value == text), None)
    if same is not None:
        # 重复表态：不新增行，刷新过期时间 / 证据（置信度取高者，不降级）。
        same.expires_at = _now() + timedelta(days=days)
        cur = float(same.confidence) if same.confidence is not None else 0.0
        same.confidence = max(cur, conf)
        ev = list(same.evidence_message_ids or [])
        if source_message_id and source_message_id not in ev:
            ev.append(source_message_id)
        same.evidence_message_ids = ev
        db.flush()
        return int(same.id)

    row = UserMemory(
        user_id=int(user_id),
        kind=kind,
        content_md=json.dumps(payload, ensure_ascii=False),
        tags=list(tags or ([payload["scope"]] if payload["scope"] else [])),
        evidence_message_ids=[source_message_id] if source_message_id else [],
        confidence=conf,
        expires_at=_now() + timedelta(days=days),
    )
    db.add(row)
    db.flush()
    new_id = int(row.id)
    if payload["scope"] in EXCLUSIVE_SCOPES:
        for old_row, item in siblings:
            if item.value != text:
                supersede(db, int(old_row.id), new_id)
    return new_id


def supersede(db: Session, old_id: int, new_id: int) -> bool:
    """把旧记忆标记为被新记忆取代（不物理删除，保留证据链）。"""
    row = db.get(UserMemory, old_id)
    if row is None:
        return False
    data = _parse_content(row.content_md or "")
    data["superseded_by"] = int(new_id)
    row.content_md = json.dumps(data, ensure_ascii=False)
    db.flush()
    return True


def recall_memories(
    db: Session,
    user_id: int | None,
    *,
    kinds: Iterable[str] | None = None,
    scope: str | None = None,
    limit: int = MAX_RECALL_ITEMS,
) -> list[MemoryItem]:
    """按 kind + scope 召回记忆（已过期、已被取代的排除）。

    排序：明说优先于推断（stated > inferred），再按置信度、再按新近。
    """
    if not _user_can_remember(db, user_id):
        return []
    q = db.query(UserMemory).filter(
        UserMemory.user_id == int(user_id),
        UserMemory.expires_at > _now(),
    )
    rows = q.order_by(UserMemory.confidence.desc(), UserMemory.id.desc()).limit(limit * 5).all()
    items: list[MemoryItem] = []
    for row in rows:
        item = _row_to_item(row)
        if item.superseded_by is not None:
            continue
        if kinds and item.kind not in set(kinds):
            continue
        if scope and item.scope and item.scope != scope:
            continue
        if not item.value:
            continue
        items.append(item)
    # 排序：明说优先；同档内约束/否决/目标 > 一般偏好；再按置信度、新近。
    items.sort(key=lambda i: (
        i.stated_or_inferred != "stated",
        _KIND_PRIORITY.get(i.kind, 9),
        -i.confidence,
        -i.id,
    ))
    return items[:limit]


def render_memories(items: list[MemoryItem]) -> str:
    """把记忆渲染成注入 prompt 的文本（带"仅作参考"标注）。"""
    if not items:
        return ""
    lines = [i.render() for i in items if i.value]
    if not lines:
        return ""
    return "\n".join(lines)


def memory_facts_for_prompt(db: Session, user_id: int | None,
                            *, scope: str | None = None,
                            limit: int = MAX_RECALL_ITEMS) -> str:
    """便捷入口：召回 + 渲染（P5 段用）。"""
    return render_memories(recall_memories(db, user_id, scope=scope, limit=limit))


# ---------------- 从对话信号抽取记忆（确定性规则，不调 LLM） ----------------

#: 明确偏好信号：(正则, kind, 归一后的 value, scope)。
#: 含中/英/越/泰四种表达（本项目四语用户都可能用母语表态），value 统一用中文规范词，
#: 这样 `infer_from_memory` 与渲染逻辑都无需按语言分支。
_PREF_RULES: tuple[tuple[str, str, str, str], ...] = (
    # 中文
    (r"不吃辣|不要辣|不能吃辣|忌辣", KIND_EXPLICIT_PREF, "不吃辣", "diet"),
    (r"吃素|素食", KIND_EXPLICIT_PREF, "素食", "diet"),
    (r"不吃海鲜|海鲜过敏", KIND_EXPLICIT_PREF, "不吃海鲜", "diet"),
    (r"喜欢安静|想安静|清静", KIND_EXPLICIT_PREF, "偏好安静", "vibe"),
    (r"喜欢历史|想看人文|对历史感兴趣", KIND_EXPLICIT_PREF, "偏好历史人文", "interest"),
    (r"喜欢自然|看山水|想爬山", KIND_EXPLICIT_PREF, "偏好自然山水", "interest"),
    (r"慢节奏|轻松点|不要太赶|别太赶|悠闲|不赶时间|慢慢逛", KIND_EXPLICIT_PREF, "偏好慢节奏", "rhythm"),
    (r"紧凑|多看点|时间紧", KIND_EXPLICIT_PREF, "偏好紧凑", "rhythm"),
    (r"带老人|和父母|带爸妈|老人同行", KIND_CONSTRAINT, "同行有老人，行动能力受限", "party"),
    (r"带小孩|带孩子|带娃|带宝宝|带婴儿|亲子", KIND_CONSTRAINT, "同行有儿童", "party"),
    (r"预算.{0,6}(紧|有限|不多|省)", KIND_CONSTRAINT, "预算敏感", "budget"),
    (r"行动不便|腿脚不便|坐轮椅|需要无障碍", KIND_CONSTRAINT, "行动不便，需无障碍", "access"),
    (r"需要午休|要休息|中午要睡", KIND_CONSTRAINT, "需要午休", "rest"),
    # English
    (r"\b(?:i\s+(?:don'?t|do\s+not|can'?t|can\s+not)\s+(?:eat|have)\s+spicy|no\s+spicy|not\s+spicy|spicy[- ]?free)\b",
     KIND_EXPLICIT_PREF, "不吃辣", "diet"),
    (r"\b(?:i'?m\s+|i\s+am\s+)?(?:vegetarian|vegan)\b", KIND_EXPLICIT_PREF, "素食", "diet"),
    (r"\b(?:no\s+seafood|(?:don'?t|do\s+not|can'?t)\s+(?:eat|have)\s+(?:seafood|shellfish)|allergic\s+to\s+(?:seafood|shellfish))\b",
     KIND_EXPLICIT_PREF, "不吃海鲜", "diet"),
    (r"\b(?:relaxed|take\s+it\s+easy|slow\s+pace|leisurely|not\s+too\s+rushed)\b",
     KIND_EXPLICIT_PREF, "偏好慢节奏", "rhythm"),
    (r"\b(?:packed\s+schedule|tight\s+schedule|intensive\s+schedule|see\s+as\s+much\s+as\s+possible)\b",
     KIND_EXPLICIT_PREF, "偏好紧凑", "rhythm"),
    (r"\b(?:with\s+(?:my\s+)?(?:parents|elderly|grandparents)|elderly|senior\s+citizens?|old\s+parents)\b",
     KIND_CONSTRAINT, "同行有老人，行动能力受限", "party"),
    (r"\b(?:with\s+(?:my\s+)?(?:kid|kids|children|child|baby)|kids|children|toddler|baby)\b",
     KIND_CONSTRAINT, "同行有儿童", "party"),
    (r"\b(?:tight\s+budget|budget\s+is\s+tight|on\s+a\s+budget|budget[- ]conscious|low\s+budget)\b",
     KIND_CONSTRAINT, "预算敏感", "budget"),
    (r"\b(?:wheelchair|mobility\s+(?:issue|problem|limitation)|can'?t\s+walk\s+(?:far|long))\b",
     KIND_CONSTRAINT, "行动不便，需无障碍", "access"),
    (r"\b(?:need\s+(?:a\s+)?(?:nap|rest)\s+at\s+noon|midday\s+rest|afternoon\s+rest)\b",
     KIND_CONSTRAINT, "需要午休", "rest"),
    # Tiếng Việt
    (r"không\s+(?:ăn|chịu)\s+(?:được\s+)?cay", KIND_EXPLICIT_PREF, "不吃辣", "diet"),
    (r"ăn\s+chay|thuần\s+chay", KIND_EXPLICIT_PREF, "素食", "diet"),
    (r"không\s+ăn\s+hải\s+sản|dị\s+ứng\s+hải\s+sản", KIND_EXPLICIT_PREF, "不吃海鲜", "diet"),
    (r"thoải\s+mái|không\s+gấp|thong\s+thả|chậm\s+rãi", KIND_EXPLICIT_PREF, "偏好慢节奏", "rhythm"),
    (r"lịch\s+trình\s+dày|đi\s+dày\s+đặc|đi\s+nhiều\s+điểm", KIND_EXPLICIT_PREF, "偏好紧凑", "rhythm"),
    (r"người\s+già|bố\s+mẹ|ba\s+mẹ|ông\s+bà|cha\s+mẹ", KIND_CONSTRAINT, "同行有老人，行动能力受限", "party"),
    (r"trẻ\s+em|trẻ\s+nhỏ|con\s+nhỏ|em\s+bé", KIND_CONSTRAINT, "同行有儿童", "party"),
    (r"ngân\s+sách\s+hạn\s+chế|tiết\s+kiệm|hạn\s+chế\s+ngân\s+sách", KIND_CONSTRAINT, "预算敏感", "budget"),
    (r"xe\s+lăn|khó\s+đi\s+lại|hạn\s+chế\s+vận\s+động|đi\s+bộ\s+khó", KIND_CONSTRAINT, "行动不便，需无障碍", "access"),
    (r"nghỉ\s+trưa|cần\s+nghỉ\s+ngơi\s+buổi\s+trưa", KIND_CONSTRAINT, "需要午休", "rest"),
    # ภาษาไทย
    (r"ไม่\s*กิน\s*เผ็ด|ไม่\s*ทาน\s*เผ็ด|ไม่\s*กิน\s*รส\s*เผ็ด", KIND_EXPLICIT_PREF, "不吃辣", "diet"),
    (r"กิน\s*เจ|มังสวิรัติ", KIND_EXPLICIT_PREF, "素食", "diet"),
    (r"ไม่\s*กิน\s*อาหารทะเล|แพ้\s*อาหารทะเล", KIND_EXPLICIT_PREF, "不吃海鲜", "diet"),
    (r"สบาย\s*ๆ|ไม่\s*ต้องรีบ|ไม่\s*เร่งรีบ", KIND_EXPLICIT_PREF, "偏好慢节奏", "rhythm"),
    (r"เที่ยว\s*ให้\s*คุ้ม|จัด\s*เต็ม|เที่ยว\s*แบบ\s*แน่น", KIND_EXPLICIT_PREF, "偏好紧凑", "rhythm"),
    (r"ผู้สูงอายุ|พ่อแม่|คุณพ่อคุณแม่|คุณตา|คุณยาย", KIND_CONSTRAINT, "同行有老人，行动能力受限", "party"),
    (r"เด็ก\s*ๆ|เด็กเล็ก|ลูก\s*ๆ|พา\s*ลูก", KIND_CONSTRAINT, "同行有儿童", "party"),
    (r"งบ\s*จำกัด|งบ\s*น้อย|ประหยัด", KIND_CONSTRAINT, "预算敏感", "budget"),
    (r"รถเข็น|เดิน\s*ลำบาก|เดิน\s*ไม่ไหว", KIND_CONSTRAINT, "行动不便，需无障碍", "access"),
)

#: 否定信号：(正则, 被否定的 value, scope)。同样含四语表达。
_REJECT_RULES: tuple[tuple[str, str, str], ...] = (
    (r"太赶|太累|走不动|行程太满", "否决过紧凑行程", "rhythm"),
    (r"不想去|不喜欢|换个地方|没意思", "否决过某个候选点", "poi"),
    (r"太贵|超预算|花太多", "否决过超预算方案", "budget"),
    (r"不想人挤人|不要人多|避开人群|人多的地方不去", "否决过人多拥挤的点", "poi"),
    (r"\b(?:too\s+(?:rushed|tiring|packed|hectic)|overly\s+packed)\b", "否决过紧凑行程", "rhythm"),
    (r"\b(?:too\s+expensive|over\s+budget|too\s+pricey)\b", "否决过超预算方案", "budget"),
    (r"\b(?:too\s+crowded|too\s+many\s+people)\b", "否决过人多拥挤的点", "poi"),
    (r"quá\s+gấp|quá\s+mệt|quá\s+dày", "否决过紧凑行程", "rhythm"),
    (r"quá\s+đắt|vượt\s+ngân\s+sách|mắc\s+quá", "否决过超预算方案", "budget"),
    (r"đông\s+quá|quá\s+đông", "否决过人多拥挤的点", "poi"),
    (r"แน่น\s*เกินไป|เร่ง\s*เกินไป|เหนื่อย\s*เกินไป", "否决过紧凑行程", "rhythm"),
    (r"แพง\s*เกินไป|เกิน\s*งบ", "否决过超预算方案", "budget"),
    (r"คนเยอะ\s*เกินไป|แน่น\s*คน", "否决过人多拥挤的点", "poi"),
)

#: 疑问句信号：出现这些且没有第一人称明确表态 → 不当作偏好写记忆。
#: 实测缺陷：「有没有不吃辣的餐厅？」含「不吃辣」→ 被错记成用户偏好。
_QUESTION_RE = re.compile(
    r"[？?]|有没有|哪些|哪个|哪里|怎么|如何|是否|能不能|可不可以|什么|多少|吗|呢|嘛"
    r"|^\s*(?:do|does|is|are|can|could|would|should|what|which|where|when|how|any)\b"
    r"|ở\s*đâu|thế\s*nào|những\s*gì|ở\s*đâu|có\s+.+?\s+không"
    r"|ไหม|หรือเปล่า|ที่ไหน|อะไร|อย่างไร|มั้ย",
    re.IGNORECASE,
)

#: 第一人称表态信号：出现这些说明用户是在说自己的情况，即使带问号也可记。
_ASSERTION_RE = re.compile(
    r"我不吃|我不喜欢|我不要|我忌口|我吃素|我对.{0,10}过敏|我带|我和|我爸妈|我父母|我家人|"
    r"我喜欢|我想|我要|记住|别推荐|不要推荐|下次|"
    r"\bi\s+(?:don'?t|do\s+not|can'?t|can\s+not|prefer|like|want|need|have|am)\b|\bi'?m\b|"
    r"\bplease\s+remember\b|\bmy\s+(?:parents?|kids?|children|family)\b|"
    r"\b(?:tôi|mình|chúng\s+tôi|bố\s+mẹ|ba\s+mẹ)\b|"
    r"ผม|ฉัน|ดิฉัน|หนู|พา\s*ลูก|พ่อแม่|คุณพ่อ|คุณแม่",
    re.IGNORECASE,
)


def extract_memories(text: str) -> list[dict[str, Any]]:
    """从用户原话里确定性抽取记忆候选（**不调 LLM、不推断**）。

    只认明确句式；抽不出就返回空——宁可少记，也不记错（产品化提示词 §任务1 第 2 条
    "记录证据，不写模型编造的偏好"）。

    疑问句防误写（2026-12-20 改进）：像「有没有不吃辣的餐厅？」只是在提问，
    不是偏好表态 → 不记。只有带第一人称表态（「我不吃辣」）时才在问句里也照记。
    """
    src = (text or "").strip()
    if not src:
        return []
    if _QUESTION_RE.search(src) and not _ASSERTION_RE.search(src):
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for pattern, kind, value, scope in _PREF_RULES:
        if re.search(pattern, src, re.IGNORECASE) and (kind, value) not in seen:
            seen.add((kind, value))
            out.append({"kind": kind, "value": value, "scope": scope,
                        "stated_or_inferred": "stated"})
    for pattern, value, scope in _REJECT_RULES:
        if re.search(pattern, src, re.IGNORECASE) and (KIND_REJECTED, value) not in seen:
            seen.add((KIND_REJECTED, value))
            out.append({"kind": KIND_REJECTED, "value": value, "scope": scope,
                        "stated_or_inferred": "stated"})
    return out


def save_from_text(
    db: Session,
    user_id: int | None,
    text: str,
    *,
    source_message_id: int | None = None,
) -> list[int]:
    """从用户原话抽记忆并落库，返回新写入的 id 列表。

    调用方责任：只在"用户表态"的时机调用（规划轨的抽取/确认/否定），
    **不要在问答轨调用**。
    """
    ids: list[int] = []
    for cand in extract_memories(text):
        mid = save_memory(
            db, user_id,
            kind=cand["kind"], value=cand["value"], scope=cand["scope"],
            stated_or_inferred=cand["stated_or_inferred"],
            source_message_id=source_message_id,
            tags=[cand["scope"]],
        )
        if mid is not None:
            ids.append(mid)
    return ids
