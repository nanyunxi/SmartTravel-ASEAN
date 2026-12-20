"""全部 ORM 表（§6.2）。主键统一 bigserial；缓存表用文本主键。

命名与约束严格按设计文档；索引随表定义一并给出。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

UTC_NOW = text("now()")


class Base(DeclarativeBase):
    pass


def _ts() -> DateTime:
    return TIMESTAMP(timezone=True)


# ---------- users ----------
class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False, default="user")
    display_name: Mapped[str | None] = mapped_column(Text)
    locale: Mapped[str] = mapped_column(String(10), nullable=False, default="vi-VN")
    memory_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(_ts())
    # 当前有效的 refresh token（jti）：登录/注册时写入，refresh 时校验，logout 清除。
    # 为空 = 没有可用 refresh token（已登出，或在别处重新登录使旧 token 失效）。
    refresh_jti: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    __table_args__ = (CheckConstraint("role IN ('admin','user')", name="ck_users_role"),
                      CheckConstraint("locale IN ('zh-CN','vi-VN','en','th-TH')", name="ck_users_locale"))


# ---------- conversations / messages / segments / user_memory ----------
class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="active")
    last_active_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    summary_md: Mapped[str | None] = mapped_column(Text)
    # SSE 对话状态（§7.4 抽取结果与追问轮次；设计 §6.2 未列，前端 types.ts 已携带，
    # 为满足契约补列。匿名会话无 user_id，用 guest_id 归属。
    guest_id: Mapped[str | None] = mapped_column(String(64))
    slots: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    ask_round: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    # 会话级乐观并发与状态版本（落地设计 §3.1，蓝图 §3.1）
    session_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    session_state_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    active_state: Mapped[str] = mapped_column(String(16), nullable=False, default="EXTRACT")
    created_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    __table_args__ = (Index("ix_conv_user_active", "user_id", "last_active_at"),
                      CheckConstraint("status IN ('active','archived')", name="ck_conv_status"),
                      CheckConstraint("user_id IS NOT NULL OR guest_id IS NOT NULL", name="ck_conv_owner"))


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    content_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    locale: Mapped[str | None] = mapped_column(String(10))
    detected_locale: Mapped[str | None] = mapped_column(String(10))
    segment_id: Mapped[int | None] = mapped_column(ForeignKey("segments.id"))
    created_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    __table_args__ = (Index("ix_msg_conv_created", "conversation_id", "created_at"),
                      Index("ix_msg_content_gin", "content_json", postgresql_using="gin", postgresql_ops={"content_json": "jsonb_path_ops"}))


class Segment(Base):
    __tablename__ = "segments"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False)
    marker: Mapped[str | None] = mapped_column(Text)
    start_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    collapsed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    __table_args__ = (Index("ix_seg_conv", "conversation_id", "id"),)


class UserMemory(Base):
    __tablename__ = "user_memory"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str | None] = mapped_column(String(15))
    content_md: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    evidence_message_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    confidence: Mapped[float | None] = mapped_column(Numeric(3, 2))
    expires_at: Mapped[datetime] = mapped_column(_ts(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    __table_args__ = (Index("ix_mem_user_tags", "tags", postgresql_using="gin"),)


# ---------- pois ----------
class Poi(Base):
    __tablename__ = "pois"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    amap_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    name_zh: Mapped[str] = mapped_column(Text, nullable=False)
    name_vi: Mapped[str | None] = mapped_column(Text)
    name_en: Mapped[str | None] = mapped_column(Text)
    # 多语名来源：official_db / official_glossary / machine_i18n。
    # 机翻名需母语者校对，不能与官方译名混为一谈（RAG 跨语言检索的天花板由译名质量决定）。
    name_i18n_source: Mapped[str | None] = mapped_column(String(24))
    # 泰语名。此前表里没有这列，代码四处写死空串（交付包发现 #7），
    # 导致泰语用户拿到的站点名永远为空。
    name_th: Mapped[str | None] = mapped_column(Text)
    name_th_source: Mapped[str | None] = mapped_column(String(24))
    category: Mapped[str] = mapped_column(String(12), nullable=False)
    lat: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    lng: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    address_zh: Mapped[str | None] = mapped_column(Text)
    # 多城支持：城市维度用于候选集地理过滤（此前候选集是全库扫描）。
    # city 存中文城市名（如「桂林市」），与前端 destinations.ts / scenic/*.json 一致。
    city: Mapped[str | None] = mapped_column(String(32), index=True)
    district: Mapped[str | None] = mapped_column(String(32))
    # 公开评分（高德 biz_ext.rating）。只用于「推荐排序」，不参与排程可行性。
    rating: Mapped[float | None] = mapped_column(Numeric(3, 1))
    # 台账主题（自然山水 / 历史人文 / 主题乐园 / 红色 / 工业 / 乡村 / 其他）。
    # **不要与 category 混用**：category 是排程类别（scenic/market/food），
    # theme 是台账分类，首页「文化」入口按它过滤历史人文。
    theme: Mapped[str | None] = mapped_column(String(16))
    # A 级景区等级（5A / 4A / 3A / 2A）。只用于推荐卡徽章展示，不参与排程。
    level: Mapped[str | None] = mapped_column(String(8))
    # 前端台账 id（`web/src/data/scenic/index.ts` 的 getScenicId 产物，
    # 形如 `guilin-xiufeng-0i7igkw`）。`scenic-details/<id>.json` 就是按它命名的，
    # 门票/营业时间的导入靠它精确关联（地址精确匹配命中率只有 ~10%）。
    scenic_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    open_windows: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    ticket: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    stay_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    walk_intensity: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=2)
    lang_service: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="active")
    review_due_at: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    # ---------- 以下来自《POI 数据标注交付包 2026-12-18》（规范 v1.1 §10 字段映射）----------
    # 副标签，分号分隔（古镇/溶洞/温泉/漂流/山水…），补充 category 无法表达的特征。
    tags: Mapped[str | None] = mapped_column(Text)
    # 核心游览区域室内外属性：indoor/outdoor/mixed/unknown。天气适配与 swap_indoor 依赖它。
    indoor: Mapped[str] = mapped_column(String(8), nullable=False, default="unknown")
    # 建议停留区间。stay_minutes 保留为区间中值，兼容既有排程调用。
    stay_min: Mapped[int | None] = mapped_column(Integer)
    stay_max: Mapped[int | None] = mapped_column(Integer)
    # 闭馆日规则：none/mon/tue/mon,tue/daily/lunar:<节日>/statutory_holiday_open/unknown
    closed_days: Mapped[str | None] = mapped_column(String(24))
    closed_days_note: Mapped[str | None] = mapped_column(Text)
    # 标注给出的 13 类主类别。**与 category 并存**：category 仍是排程口径
    # （scenic/market/food），改它会破坏 solver/recommend 的分支判断。
    category_annotated: Mapped[str | None] = mapped_column(String(16))
    # 坐标来源与定位可信度（与 status 解耦：status=active 不等于坐标已验证）。
    coord_source: Mapped[str | None] = mapped_column(String(32))
    locate_status: Mapped[str | None] = mapped_column(String(16))
    locate_note: Mapped[str | None] = mapped_column(Text)
    # 「景区兼度假住宿」拆分：sight/lodge 两侧都指向同一个原对象。
    # split_from 存库内 pois.id（可解析、可 JOIN）；split_from_ledger_id 存标注包
    # 的 gxled_* 台账 id，仅作溯源（台账 id 与库里 amap_id 不同源，不能用来查询）。
    split_from: Mapped[str | None] = mapped_column(String(64))
    split_from_ledger_id: Mapped[str | None] = mapped_column(String(64))
    split_role: Mapped[str | None] = mapped_column(String(8))
    split_note: Mapped[str | None] = mapped_column(Text)
    # 溯源与质检。
    source_url: Mapped[str | None] = mapped_column(Text)
    source_type: Mapped[str | None] = mapped_column(String(16))
    confidence: Mapped[str | None] = mapped_column(String(8))
    annotator: Mapped[str | None] = mapped_column(String(32))
    annotated_at: Mapped[date | None] = mapped_column(Date)
    qa_status: Mapped[str | None] = mapped_column(String(16))
    qa_note: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (Index("ix_poi_cat_status", "category", "status"),
                      Index("ix_poi_split_from", "split_from"),
                      Index("ix_poi_locate_status", "locate_status"),
                      Index("ix_poi_name_trgm", "name_zh", postgresql_using="gin", postgresql_ops={"name_zh": "gin_trgm_ops"}))


# ---------- 事实台账 ----------
class FactSource(Base):
    __tablename__ = "fact_sources"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    publisher: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(String(10), nullable=False, default="official")
    fetched_at: Mapped[datetime] = mapped_column(_ts(), nullable=False)


class FactRecord(Base):
    __tablename__ = "fact_records"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    fact_key: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(10), nullable=False)
    poi_id: Mapped[int | None] = mapped_column(ForeignKey("pois.id"))
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    answer_text: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[int] = mapped_column(ForeignKey("fact_sources.id"), nullable=False)
    source_quote: Mapped[str] = mapped_column(Text, nullable=False)
    locator: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(_ts(), nullable=False)
    valid_until: Mapped[date | None] = mapped_column(Date)
    review_due_at: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="active")
    conflict_group: Mapped[str | None] = mapped_column(String(128))
    verified_level: Mapped[str] = mapped_column(String(1), nullable=False, default="A")
    constraint_grade: Mapped[str] = mapped_column(String(10), nullable=False, default="reference")
    search_tokens: Mapped[str | None] = mapped_column(Text)
    translations: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    __table_args__ = (
        CheckConstraint("category IN ('ticket','hours','taboo','transfer','market')", name="ck_fact_cat"),
        CheckConstraint("status IN ('active','review','expired','conflict','offline')", name="ck_fact_status"),
        CheckConstraint("verified_level IN ('A','B','C')", name="ck_fact_level"),
        CheckConstraint("constraint_grade IN ('hard','reference','blocked')", name="ck_fact_grade"),
        Index("ix_fact_key_status", "fact_key", "status"),
        Index("ix_fact_cat_status", "category", "status"),
        Index("ix_fact_review_due", "review_due_at", postgresql_where=text("status = 'active'")),
        Index("ix_fact_conflict", "conflict_group", postgresql_where=text("conflict_group IS NOT NULL")),
    )


# ---------- 行程 ----------
class Itinerary(Base):
    __tablename__ = "itineraries"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger)
    guest_id: Mapped[str | None] = mapped_column(String(64))
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversations.id", ondelete="SET NULL"))
    locale: Mapped[str] = mapped_column(String(10), nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    request_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    plan_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(15), nullable=False, default="draft")
    solver_stats: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    validator_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    facts_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    share_token: Mapped[str | None] = mapped_column(String(32), unique=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    __table_args__ = (
        CheckConstraint("user_id IS NOT NULL OR guest_id IS NOT NULL", name="ck_itin_owner"),
        CheckConstraint("status IN ('draft','validated','unverified','reference_based','failed','offline_saved')", name="ck_itin_status"),
        Index("ix_itin_user_created", "user_id", "created_at"),
        Index("ix_itin_guest_created", "guest_id", "created_at"),
    )


class ItineraryDay(Base):
    __tablename__ = "itinerary_days"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    itinerary_id: Mapped[int] = mapped_column(ForeignKey("itineraries.id", ondelete="CASCADE"), nullable=False)
    day_index: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[str | None] = mapped_column(String(5))
    end_time: Mapped[str | None] = mapped_column(String(5))
    walk_minutes: Mapped[int | None] = mapped_column(Integer)
    cost_cny: Mapped[float | None] = mapped_column(Numeric(8, 2))
    stops: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    __table_args__ = (Index("ix_itinday", "itinerary_id", "day_index"),)


class ItineraryLock(Base):
    __tablename__ = "itinerary_locks"
    itinerary_id: Mapped[int] = mapped_column(ForeignKey("itineraries.id", ondelete="CASCADE"), primary_key=True)
    poi_id: Mapped[int] = mapped_column(ForeignKey("pois.id"), primary_key=True)
    day_index: Mapped[int | None] = mapped_column(SmallInteger)
    pinned_order: Mapped[int | None] = mapped_column(Integer)


# ---------- 缓存 ----------
class RouteCache(Base):
    __tablename__ = "route_cache"
    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    mode: Mapped[str] = mapped_column(String(10), nullable=False)
    duration_s: Mapped[int | None] = mapped_column(Integer)
    distance_m: Mapped[int | None] = mapped_column(Integer)
    polyline: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(String(10), nullable=False, default="amap")
    fetched_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    expires_at: Mapped[datetime] = mapped_column(_ts(), nullable=False)
    __table_args__ = (Index("ix_route_expire", "expires_at"),)


class PoiCache(Base):
    __tablename__ = "poi_cache"
    amap_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    raw_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    expires_at: Mapped[datetime] = mapped_column(_ts(), nullable=False)


# ---------- 后台 / 反馈 / 评测 / 审计 ----------
class ImportBatch(Base):
    __tablename__ = "import_batches"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(4), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ok_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    __table_args__ = (CheckConstraint("kind IN ('csv','md')", name="ck_import_kind"),)


class FactFeedback(Base):
    __tablename__ = "fact_feedback"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    fact_id: Mapped[int | None] = mapped_column(ForeignKey("fact_records.id"))
    itinerary_id: Mapped[int | None] = mapped_column(BigInteger)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(String(15), nullable=False)
    user_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="pending")
    reviewed_by: Mapped[int | None] = mapped_column(BigInteger)
    reviewed_at: Mapped[datetime | None] = mapped_column(_ts())
    created_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    __table_args__ = (Index("ix_feedback_status", "status", "created_at"), Index("ix_feedback_fact", "fact_id"))


class EvalCase(Base):
    __tablename__ = "eval_cases"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    case_no: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(String(10), nullable=False)
    kind: Mapped[str] = mapped_column(String(15), nullable=False)
    prompt_zh: Mapped[str] = mapped_column(Text, nullable=False)
    required_fact_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    notes: Mapped[str | None] = mapped_column(Text)
    dataset_version: Mapped[str] = mapped_column(String(10), nullable=False, default="v1")


class EvalRun(Base):
    __tablename__ = "eval_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tier: Mapped[str] = mapped_column(String(10), nullable=False)
    dataset_version: Mapped[str] = mapped_column(String(10), nullable=False)
    started_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
    finished_at: Mapped[datetime | None] = mapped_column(_ts())
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    operator_id: Mapped[int | None] = mapped_column(BigInteger)


class EvalItem(Base):
    __tablename__ = "eval_items"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"), nullable=False)
    case_id: Mapped[int] = mapped_column(ForeignKey("eval_cases.id"), nullable=False)
    output_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    verdict: Mapped[str] = mapped_column(String(12), nullable=False, default="unjudged")
    judged_by: Mapped[str | None] = mapped_column(Text)
    judged_at: Mapped[datetime | None] = mapped_column(_ts())


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor_id: Mapped[int | None] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(_ts(), nullable=False, server_default=UTC_NOW)
