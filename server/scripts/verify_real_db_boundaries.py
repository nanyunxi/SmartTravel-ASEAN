"""真实 PG 库边界数据端到端校验（12-24 Task 6.3）。

在 dev PG 的事务内临时插入（结束时 rollback，不留任何数据）：
- 临时来源；针对评测集首条 single 题的真实 POI，插入：
  - 两条同 conflict_group 的 ticket FactRecord（888 / 999 元，未过期）；
  - 一条 valid_until 已过期的 ticket FactRecord（777 元）；
  并为三条复制该题 gold fact 的真实 embedding（保证向量召回命中）。

验证：
1. `hybrid_search(valid_only=True)` 过滤掉过期事实、保留两条冲突事实；
2. `generate_rag_answer`（LLM 强制超时 → 确定性拼装）产出冲突提示答案：
   含 888 与 999、不含 777、intent=部分可回答、citations 2 条；
3. rollback 后临时数据清零。

权限分级：当前库 FactRecord 无 access_level 字段、`chunks_from_hits` 恒标 public，
真实非 public 数据仍不可造 → 保持「权限分级 fixture 已验证，真实库未验证」。

用法：python scripts/verify_real_db_boundaries.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:59486/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("EVAL_ISOLATE_BUDGET", "true")

OUT = ROOT / "data" / "eval" / "real_db_boundaries.json"
DATASET = ROOT / "data" / "eval" / "rag_eval_v1.jsonl"


async def run() -> dict:
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.agent.rag_generation import generate_rag_answer
    from app.core.db import get_engine
    from app.facts import vector
    from app.models import FactRecord, FactSource, Poi

    engine = get_engine()
    db = Session(engine)
    out: dict = {"checks": {}, "note": ""}
    try:
        case = json.loads(DATASET.read_text(encoding="utf-8").splitlines()[0])
        gold_id = int(case["expect_fact_ids"][0])
        gold = db.get(FactRecord, gold_id)
        if gold is None:
            out["error"] = f"gold fact {gold_id} not found"
            return out
        poi = db.get(Poi, gold.poi_id) if gold.poi_id else None
        if poi is None:
            out["error"] = "gold fact has no poi"
            return out
        query = case["query"]
        poi_name = poi.name_zh
        emb_row = db.execute(text(
            "SELECT ref_id FROM rag_embeddings WHERE source='fact' AND ref_id = :r "
            "ORDER BY id LIMIT 1"), {"r": gold_id}).fetchone()
        if not emb_row:
            out["error"] = f"no embedding for gold fact {gold_id}"
            return out
        emb_src = int(emb_row[0])

        now = datetime.now(timezone.utc)
        today = date.today()
        tmp_src = FactSource(title="临时校验来源（事务回滚）", publisher="test",
                             url="https://example.invalid/tmp", source_type="official",
                             fetched_at=now)
        db.add(tmp_src)
        db.flush()

        def _rec(text_, valid, conflict=None, key=""):
            return FactRecord(
                fact_key=f"tmp_r24_{key}_{datetime.now().timestamp():.6f}",
                category="ticket", poi_id=poi.id,
                question=f"{poi_name}门票多少钱",
                answer_text=text_, source_id=tmp_src.id, source_quote=text_,
                fetched_at=now, valid_until=valid,
                status="active", conflict_group=conflict, translations={})

        rec_a = _rec(f"{poi_name}门票 888 元/人", today + timedelta(days=30),
                     "tmp-conflict-r24", "a")
        rec_b = _rec(f"{poi_name}门票 999 元/人", today + timedelta(days=30),
                     "tmp-conflict-r24", "b")
        rec_c = _rec(f"{poi_name}门票 777 元/人（已过期）", today - timedelta(days=1),
                     None, "c")
        db.add_all([rec_a, rec_b, rec_c])
        db.flush()

        for rec in (rec_a, rec_b, rec_c):
            res_ins = db.execute(text(
                "INSERT INTO rag_embeddings (source, ref_id, locale, category, text, embedding, updated_at) "
                "SELECT 'fact', :rid, 'zh-CN', 'ticket', :txt, embedding, now() "
                "FROM rag_embeddings WHERE source='fact' AND ref_id = :src LIMIT 1"),
                {"rid": int(rec.id), "txt": rec.answer_text, "src": emb_src})
            if res_ins.rowcount != 1:
                raise RuntimeError("failed to copy embedding")
        db.flush()

        hits_valid = vector.hybrid_search(db, query, top_n=20, limit=5, locale="zh-CN",
                                          valid_only=True, max_age_months=24)
        ids_valid = [int(h["id"]) for h in hits_valid]
        hits_all = vector.hybrid_search(db, query, top_n=20, limit=5, locale="zh-CN",
                                        valid_only=False, max_age_months=24)
        ids_all = [int(h["id"]) for h in hits_all]
        out["query"] = query
        out["poi"] = poi_name
        out["temp_ids"] = {"a": int(rec_a.id), "b": int(rec_b.id), "c": int(rec_c.id)}
        out["hits_valid_ids"] = ids_valid
        out["hits_all_ids"] = ids_all
        out["checks"]["valid_only_filters_expired"] = (
            int(rec_a.id) in ids_valid and int(rec_b.id) in ids_valid
            and int(rec_c.id) not in ids_valid)
        out["checks"]["expired_visible_without_filter"] = int(rec_c.id) in ids_all

        async def _timeout(*_a, **_k):
            raise RuntimeError("SIMULATED_TIMEOUT for deterministic compose")

        res = await generate_rag_answer(db, query, user_lang="zh-CN", user_id=None,
                                        access_level="public", user_preferences="无",
                                        complete_fn=_timeout)
        ans = res.answer or ""
        cited = [c.get("chunk_id") for c in (res.citations or [])]
        out["result"] = {
            "answer_source": res.answer_source, "intent_type": res.intent_type,
            "fallback": res.fallback, "answer": ans[:500], "citations": cited,
            "issues": list(res.issues or []), "confidence": res.confidence,
        }
        out["checks"]["compose_used"] = res.answer_source == "deterministic_rag"
        out["checks"]["conflict_intent_partial"] = res.intent_type == "部分可回答"
        out["checks"]["answer_has_both_sides"] = ("888" in ans and "999" in ans)
        out["checks"]["answer_excludes_expired"] = "777" not in ans
        out["checks"]["citations_two"] = len(cited) == 2
        # 确定性拼装路径会保留「LLM 调用失败」来源标记（非守卫违例），排除后应无违例
        guard_violations = [i for i in (res.issues or [])
                            if not str(i).startswith("LLM 调用失败")]
        out["checks"]["no_guard_violations"] = not guard_violations
        out["checks"]["no_fallback"] = not res.fallback
    except Exception as ex:
        out["error"] = str(ex)[:300]
    finally:
        try:
            db.rollback()
        finally:
            db.close()

    with engine.connect() as c:
        n_fact = c.execute(text(
            "SELECT count(*) FROM fact_records WHERE fact_key LIKE 'tmp_r24_%'")).scalar()
        n_src = c.execute(text(
            "SELECT count(*) FROM fact_sources WHERE title LIKE '临时校验来源%'")).scalar()
        n_emb = c.execute(text(
            "SELECT count(*) FROM rag_embeddings WHERE ref_id IN (SELECT id FROM fact_records "
            "WHERE fact_key LIKE 'tmp_r24_%')")).scalar()
    out["after_rollback"] = {"fact": int(n_fact or 0), "source": int(n_src or 0),
                             "embedding": int(n_emb or 0)}
    out["checks"]["rolled_back_clean"] = (int(n_fact or 0) == 0 and int(n_src or 0) == 0
                                           and int(n_emb or 0) == 0)
    out["permission_note"] = ("FactRecord 无 access_level 字段、chunks_from_hits 恒标 "
                              "public → 真实权限分级未验证（保持 fixture 结论）")
    return out


def main() -> int:
    out = asyncio.run(run())
    Path(OUT).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
