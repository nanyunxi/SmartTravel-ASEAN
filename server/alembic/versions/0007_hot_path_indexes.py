"""补三个高频查询的缺失索引（数据量增长后的性能保障）

Revision ID: 0007_hot_path_indexes
Revises: 0006_poi_annotation
Create Date: 2026-12-20 01:00:00.000000+08:00

为什么需要（**交付前压测发现**）
--------------------------------
`scripts/check_scale.py` 实测：当前 6 个核心查询**全部走 Seq Scan**。
数据量小（pois 833 行）时耗时仅 0.3ms 看不出来，但这些都是**随数据线性劣化**
的全表扫描——POI 涨到几万行、事实涨到几万条后，每次问答都会明显变慢。

补齐的三个索引（都是真实查询热点）：

1. `pois.name_zh` —— `_resolve_poi_id` 按景点名定位，**每轮问答都调**
   （`qa_tools._answer_by_fact` / `prefetch_prep_facts` / 排程候选筛选）。
   注意：`name_zh` 是 `Text` 类型，普通 btree 索引可用（等值/前缀匹配都走它）；
   模糊 `LIKE '%x%'` 走不了 btree，但那条路径已有 `jieba` 分词 + `search_tokens` 兜底。

2. `fact_records.poi_id` —— 按 POI 取事实是**最高频**的查询
   （`fact_hours` / `fact_ticket` / `fact_taboo` / `fact_transfer` 全部走它）。
   现有索引是 `(category, status)` 和 `(fact_key, status)`，**都不含 poi_id**。

3. `user_memory.user_id` —— 记忆召回按用户查（`recall_memories`），
   每轮对话都会调；用户量增长后必然劣化。

设计要点
--------
- 全部 `CREATE INDEX IF NOT EXISTS`：**幂等**，可重复执行；
- 复合索引优先于单列：`fact_records` 的查询几乎总是
  `poi_id + category + status` 一起用，故建复合索引
  `(poi_id, category, status)`，覆盖 `_answer_by_fact` 的精确过滤；
- 不建 `answer_text` 的 GIN/trigram：关键词检索有 `jieba` + `search_tokens`
  的正规路径，`LIKE '%x%'` 只是降级兜底，不值得为它加索引维护成本。
"""
from __future__ import annotations

from alembic import op

revision = "0007_hot_path_indexes"
down_revision = "0006_poi_annotation"
branch_labels = None
depends_on = None

#: (索引名, 表, 列定义, 说明)
_INDEXES: tuple[tuple[str, str, str, str], ...] = (
    ("ix_pois_name_zh", "pois", "(name_zh)", "按景点名定位（每轮问答都调）"),
    ("ix_fact_poi_cat_status", "fact_records", "(poi_id, category, status)",
     "按 POI + 类别取事实（fact_* 工具主路径）"),
    ("ix_user_memory_user", "user_memory", "(user_id)", "记忆召回按用户查"),
)


def upgrade() -> None:
    for name, table, cols, _desc in _INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} {cols}")


def downgrade() -> None:
    for name, _table, _cols, _desc in _INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
