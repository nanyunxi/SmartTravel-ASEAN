"""init schema

Revision ID: 0001_init_schema_20261205082005
Revises:
Create Date: 2026-12-05T08:20:05.992312+00:00

离线生成（无 PG 连接）：由 Base.metadata 直接产出 DDL，结构与 app/models 一致。
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_init_schema_20261205082005"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
        op.execute(r"""CREATE TABLE audit_log (
	id BIGINT NOT NULL, 
	actor_id BIGINT, 
	action VARCHAR(64) NOT NULL, 
	target_type VARCHAR(32), 
	target_id VARCHAR(64), 
	payload JSONB, 
	created_at TIMESTAMP DEFAULT now() NOT NULL, 
	PRIMARY KEY (id)
)""")

        op.execute(r"""CREATE TABLE eval_cases (
	id BIGINT NOT NULL, 
	case_no INTEGER NOT NULL, 
	category VARCHAR(10) NOT NULL, 
	kind VARCHAR(15) NOT NULL, 
	prompt_zh TEXT NOT NULL, 
	required_fact_ids ARRAY, 
	notes TEXT, 
	dataset_version VARCHAR(10) NOT NULL, 
	PRIMARY KEY (id)
)""")

        op.execute(r"""CREATE TABLE eval_runs (
	id BIGINT NOT NULL, 
	tier VARCHAR(10) NOT NULL, 
	dataset_version VARCHAR(10) NOT NULL, 
	started_at TIMESTAMP DEFAULT now() NOT NULL, 
	finished_at TIMESTAMP, 
	metrics JSONB, 
	operator_id BIGINT, 
	PRIMARY KEY (id)
)""")

        op.execute(r"""CREATE TABLE fact_sources (
	id BIGINT NOT NULL, 
	title TEXT NOT NULL, 
	publisher TEXT, 
	url TEXT, 
	source_type VARCHAR(10) NOT NULL, 
	fetched_at TIMESTAMP NOT NULL, 
	PRIMARY KEY (id)
)""")

        op.execute(r"""CREATE TABLE import_batches (
	id BIGINT NOT NULL, 
	operator_id BIGINT, 
	filename TEXT NOT NULL, 
	kind VARCHAR(4) NOT NULL, 
	row_count INTEGER NOT NULL, 
	ok_count INTEGER NOT NULL, 
	error_count INTEGER NOT NULL, 
	errors JSONB, 
	created_at TIMESTAMP DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_import_kind CHECK (kind IN ('csv','md'))
)""")

        op.execute(r"""CREATE TABLE poi_cache (
	amap_id VARCHAR(64) NOT NULL, 
	raw_json JSONB NOT NULL, 
	fetched_at TIMESTAMP DEFAULT now() NOT NULL, 
	expires_at TIMESTAMP NOT NULL, 
	PRIMARY KEY (amap_id)
)""")

        op.execute(r"""CREATE TABLE pois (
	id BIGINT NOT NULL, 
	amap_id VARCHAR(64), 
	name_zh TEXT NOT NULL, 
	name_vi TEXT, 
	name_en TEXT, 
	category VARCHAR(12) NOT NULL, 
	lat NUMERIC(9, 6) NOT NULL, 
	lng NUMERIC(9, 6) NOT NULL, 
	address_zh TEXT, 
	open_windows JSONB, 
	ticket JSONB, 
	stay_minutes INTEGER NOT NULL, 
	walk_intensity SMALLINT NOT NULL, 
	lang_service BOOLEAN NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	review_due_at DATE, 
	created_at TIMESTAMP DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (amap_id)
)""")

        op.execute(r"""CREATE INDEX ix_poi_cat_status ON pois (category, status)""")

        op.execute(r"""CREATE INDEX ix_poi_name_trgm ON pois (name_zh)""")

        op.execute(r"""CREATE TABLE route_cache (
	cache_key VARCHAR(64) NOT NULL, 
	mode VARCHAR(10) NOT NULL, 
	duration_s INTEGER, 
	distance_m INTEGER, 
	polyline TEXT, 
	provider VARCHAR(10) NOT NULL, 
	fetched_at TIMESTAMP DEFAULT now() NOT NULL, 
	expires_at TIMESTAMP NOT NULL, 
	PRIMARY KEY (cache_key)
)""")

        op.execute(r"""CREATE INDEX ix_route_expire ON route_cache (expires_at)""")

        op.execute(r"""CREATE TABLE user_memory (
	id BIGINT NOT NULL, 
	user_id BIGINT NOT NULL, 
	kind VARCHAR(15), 
	content_md TEXT NOT NULL, 
	tags ARRAY, 
	evidence_message_ids ARRAY, 
	confidence NUMERIC(3, 2), 
	expires_at TIMESTAMP NOT NULL, 
	created_at TIMESTAMP DEFAULT now() NOT NULL, 
	PRIMARY KEY (id)
)""")

        op.execute(r"""CREATE INDEX ix_mem_user_tags ON user_memory (tags)""")

        op.execute(r"""CREATE TABLE users (
	id BIGINT NOT NULL, 
	email VARCHAR(255) NOT NULL, 
	password_hash TEXT NOT NULL, 
	role VARCHAR(10) NOT NULL, 
	display_name TEXT, 
	locale VARCHAR(10) NOT NULL, 
	memory_enabled BOOLEAN NOT NULL, 
	last_login_at TIMESTAMP, 
	created_at TIMESTAMP DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_users_role CHECK (role IN ('admin','user')), 
	CONSTRAINT ck_users_locale CHECK (locale IN ('zh-CN','vi-VN','en','th-TH')), 
	UNIQUE (email)
)""")

        op.execute(r"""CREATE TABLE conversations (
	id BIGINT NOT NULL, 
	user_id BIGINT, 
	title TEXT, 
	status VARCHAR(10) NOT NULL, 
	last_active_at TIMESTAMP DEFAULT now() NOT NULL, 
	summary_md TEXT, 
	guest_id VARCHAR(64), 
	slots JSONB, 
	ask_round SMALLINT NOT NULL, 
	created_at TIMESTAMP DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_conv_status CHECK (status IN ('active','archived')), 
	CONSTRAINT ck_conv_owner CHECK (user_id IS NOT NULL OR guest_id IS NOT NULL), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
)""")

        op.execute(r"""CREATE INDEX ix_conv_user_active ON conversations (user_id, last_active_at)""")

        op.execute(r"""CREATE TABLE eval_items (
	id BIGINT NOT NULL, 
	run_id BIGINT NOT NULL, 
	case_id BIGINT NOT NULL, 
	output_json JSONB, 
	verdict VARCHAR(12) NOT NULL, 
	judged_by TEXT, 
	judged_at TIMESTAMP, 
	PRIMARY KEY (id), 
	FOREIGN KEY(run_id) REFERENCES eval_runs (id) ON DELETE CASCADE, 
	FOREIGN KEY(case_id) REFERENCES eval_cases (id)
)""")

        op.execute(r"""CREATE TABLE fact_records (
	id BIGINT NOT NULL, 
	fact_key VARCHAR(128) NOT NULL, 
	category VARCHAR(10) NOT NULL, 
	poi_id BIGINT, 
	question TEXT NOT NULL, 
	answer_value JSONB, 
	answer_text TEXT, 
	source_id BIGINT NOT NULL, 
	source_quote TEXT NOT NULL, 
	locator TEXT, 
	fetched_at TIMESTAMP NOT NULL, 
	valid_until DATE, 
	review_due_at DATE, 
	status VARCHAR(10) NOT NULL, 
	conflict_group VARCHAR(128), 
	verified_level VARCHAR(1) NOT NULL, 
	constraint_grade VARCHAR(10) NOT NULL, 
	search_tokens TEXT, 
	translations JSONB NOT NULL, 
	created_at TIMESTAMP DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_fact_cat CHECK (category IN ('ticket','hours','taboo','transfer','market')), 
	CONSTRAINT ck_fact_status CHECK (status IN ('active','review','expired','conflict','offline')), 
	CONSTRAINT ck_fact_level CHECK (verified_level IN ('A','B','C')), 
	CONSTRAINT ck_fact_grade CHECK (constraint_grade IN ('hard','reference','blocked')), 
	FOREIGN KEY(poi_id) REFERENCES pois (id), 
	FOREIGN KEY(source_id) REFERENCES fact_sources (id)
)""")

        op.execute(r"""CREATE INDEX ix_fact_review_due ON fact_records (review_due_at)""")

        op.execute(r"""CREATE INDEX ix_fact_key_status ON fact_records (fact_key, status)""")

        op.execute(r"""CREATE INDEX ix_fact_cat_status ON fact_records (category, status)""")

        op.execute(r"""CREATE INDEX ix_fact_conflict ON fact_records (conflict_group)""")

        op.execute(r"""CREATE TABLE fact_feedback (
	id BIGINT NOT NULL, 
	fact_id BIGINT, 
	itinerary_id BIGINT, 
	user_id BIGINT NOT NULL, 
	kind VARCHAR(15) NOT NULL, 
	user_value JSONB, 
	note TEXT, 
	status VARCHAR(10) NOT NULL, 
	reviewed_by BIGINT, 
	reviewed_at TIMESTAMP, 
	created_at TIMESTAMP DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(fact_id) REFERENCES fact_records (id)
)""")

        op.execute(r"""CREATE INDEX ix_feedback_status ON fact_feedback (status, created_at)""")

        op.execute(r"""CREATE INDEX ix_feedback_fact ON fact_feedback (fact_id)""")

        op.execute(r"""CREATE TABLE itineraries (
	id BIGINT NOT NULL, 
	user_id BIGINT, 
	guest_id VARCHAR(64), 
	conversation_id BIGINT, 
	locale VARCHAR(10) NOT NULL, 
	title TEXT, 
	request_json JSONB NOT NULL, 
	plan_json JSONB NOT NULL, 
	status VARCHAR(15) NOT NULL, 
	solver_stats JSONB, 
	validator_report JSONB, 
	facts_snapshot JSONB, 
	share_token VARCHAR(32), 
	version INTEGER NOT NULL, 
	created_at TIMESTAMP DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_itin_owner CHECK (user_id IS NOT NULL OR guest_id IS NOT NULL), 
	CONSTRAINT ck_itin_status CHECK (status IN ('draft','validated','unverified','reference_based','failed','offline_saved')), 
	FOREIGN KEY(conversation_id) REFERENCES conversations (id) ON DELETE SET NULL, 
	UNIQUE (share_token)
)""")

        op.execute(r"""CREATE INDEX ix_itin_user_created ON itineraries (user_id, created_at)""")

        op.execute(r"""CREATE INDEX ix_itin_guest_created ON itineraries (guest_id, created_at)""")

        op.execute(r"""CREATE TABLE segments (
	id BIGINT NOT NULL, 
	conversation_id BIGINT NOT NULL, 
	marker TEXT, 
	start_message_id BIGINT NOT NULL, 
	end_message_id BIGINT NOT NULL, 
	collapsed BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(conversation_id) REFERENCES conversations (id) ON DELETE CASCADE
)""")

        op.execute(r"""CREATE INDEX ix_seg_conv ON segments (conversation_id, id)""")

        op.execute(r"""CREATE TABLE itinerary_days (
	id BIGINT NOT NULL, 
	itinerary_id BIGINT NOT NULL, 
	day_index SMALLINT NOT NULL, 
	date DATE NOT NULL, 
	start_time VARCHAR(5), 
	end_time VARCHAR(5), 
	walk_minutes INTEGER, 
	cost_cny NUMERIC(8, 2), 
	stops JSONB, 
	PRIMARY KEY (id), 
	FOREIGN KEY(itinerary_id) REFERENCES itineraries (id) ON DELETE CASCADE
)""")

        op.execute(r"""CREATE INDEX ix_itinday ON itinerary_days (itinerary_id, day_index)""")

        op.execute(r"""CREATE TABLE itinerary_locks (
	itinerary_id BIGINT NOT NULL, 
	poi_id BIGINT NOT NULL, 
	day_index SMALLINT, 
	pinned_order INTEGER, 
	PRIMARY KEY (itinerary_id, poi_id), 
	FOREIGN KEY(itinerary_id) REFERENCES itineraries (id) ON DELETE CASCADE, 
	FOREIGN KEY(poi_id) REFERENCES pois (id)
)""")

        op.execute(r"""CREATE TABLE messages (
	id BIGINT NOT NULL, 
	conversation_id BIGINT NOT NULL, 
	role VARCHAR(10) NOT NULL, 
	content_json JSONB NOT NULL, 
	locale VARCHAR(10), 
	detected_locale VARCHAR(10), 
	segment_id BIGINT, 
	created_at TIMESTAMP DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(conversation_id) REFERENCES conversations (id) ON DELETE CASCADE, 
	FOREIGN KEY(segment_id) REFERENCES segments (id)
)""")

        op.execute(r"""CREATE INDEX ix_msg_content_gin ON messages (content_json)""")

        op.execute(r"""CREATE INDEX ix_msg_conv_created ON messages (conversation_id, created_at)""")



def downgrade() -> None:
    pass
