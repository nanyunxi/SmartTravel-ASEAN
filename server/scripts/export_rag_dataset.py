"""导出 RAG 数据集（供 RAG 建索引使用）。

用法（在项目根执行）：

    $env:PYTHONPATH = "<项目根>\\server"
    $env:PYTHONIOENCODING = "utf-8"
    & "<项目根>\\server\\.venv\\Scripts\\python.exe" server/scripts/export_rag_dataset.py

产出目录：`server/data/rag_dataset/`
- facts.jsonl          事实语料（RAG 主数据）
- pois.jsonl           景点语料
- eval_cases.jsonl     评测集（表为空时产出空文件 + 提示）
- stats.json           统计快照
- taboo_facts.csv      禁忌事实采集表（仅不存在时创建，绝不覆盖人工采集结果）
- poi_names_i18n.csv   多语名采集表（仅不存在时创建，绝不覆盖人工采集结果）

纪律（与主项目铁律一致）：
- 只导出 `status='active'`、未过期、`constraint_grade != 'blocked'` 的记录；
- `source_quote` 为空的记录**不导出**（无出处不输出）；
- 不修改任何业务代码、不改表结构；
- 采集表只给表头 + 库中已有的真实数据，绝不编造 source_quote / source_url。
"""
from __future__ import annotations

import csv
import json
import os
from datetime import date, datetime, timezone

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sys as _sys
from pathlib import Path as _Path

from poi_i18n_names import build_name_map, effective_names  # noqa: E402
from sqlalchemy import func  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.db import get_engine  # noqa: E402
from app.models import EvalCase, FactRecord, FactSource, Poi  # noqa: E402

OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "rag_dataset")

# 与提示词 §4 P0-1 的 CSV 模板列完全一致。
TABOO_HEADER = [
    "fact_key", "category", "poi_amap_id", "question", "answer_text",
    "source_title", "source_url", "source_quote", "locator", "fetched_at",
    "verified_level", "constraint_grade",
]
I18N_HEADER = ["poi_id", "amap_id", "name_zh", "name_en", "name_vi", "source_note"]


def _ensure_dir() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)


def _text_for_fact(question: str, answer: str, extra: str = "") -> str:
    """构造用于向量化的文本：问题 + 答案（+ 可选补充）。

    为什么需要 `extra`：单看答案文本常常**不含主体**——例如 hours 事实的
    译文只有 "08:00-18:00"，用户问「某景区几点开门」在向量空间里匹配不上。
    实测 1780 行里只有 408 行含景点名，导致「按景点提问」大量漏召回。
    `extra` 用于补入景点名/城市等锚点，让查询能对上主体。
    """
    parts = [p.strip() for p in (question, answer, extra) if p and p.strip()]
    return "\n".join(parts)


def _text_for_poi_names(p: Poi, names: dict) -> str:
    """构造 POI 的向量化文本：中英越名 + 地址 + 主题 + 等级。"""
    parts = [p.name_zh or "", names.get("en") or "", names.get("vi") or "",
             p.address_zh or "", p.theme or "", p.level or ""]
    return " ".join(x for x in parts if x).strip()


def _anchor_for(poi: "Poi | None", locale: str) -> str:
    """按语种拼景点名锚点（中文名 + 该语种官方译名）。

    为什么必须按语种：锚点用错语种等于没锚。
    实测教训——越南语查询「Đi phố Tây」召回不到西街，因为索引里写的是
    `西街 West Street`（英文名），而越南语用户说的是 `Phố Tây`。
    官方译名（`app/facts/official_names.py`）补进 DB 后，必须让**对应语种**
    的锚点进对应语种的索引行，否则模型无从对齐。
    """
    if poi is None:
        return ""
    zh = poi.name_zh or ""
    if locale == "zh-CN":
        return zh
    if locale == "en":
        return f"{zh} {poi.name_en or ''}".strip()
    if locale == "vi-VN":
        return f"{zh} {poi.name_vi or poi.name_en or ''}".strip()
    if locale == "th-TH":
        return f"{zh} {poi.name_th or poi.name_en or ''}".strip()
    return f"{zh} {poi.name_en or ''}".strip()


def export_facts(s: Session) -> tuple[list[dict], dict]:
    """导出事实语料。返回 (记录列表, 统计)。

    每条 active 事实产出一行中文记录；若 `translations` 已有可用译文，
    按提示词 §5.2 为每种语言额外产出一行（`text_for_embedding` 用目标语言）。
    """
    today = date.today()
    sources = {src.id: src for src in s.query(FactSource).all()}
    pois = {p.id: p for p in s.query(Poi).all()}
    rows = s.query(FactRecord).filter(FactRecord.status == "active").all()

    out: list[dict] = []
    base_count = 0
    skipped_no_quote = 0
    skipped_blocked = 0
    skipped_expired = 0
    for r in rows:
        if r.constraint_grade == "blocked":
            skipped_blocked += 1
            continue
        if r.valid_until is not None and r.valid_until < today:
            skipped_expired += 1
            continue
        quote = (r.source_quote or "").strip()
        if not quote:
            skipped_no_quote += 1
            continue
        src = sources.get(r.source_id)
        poi = pois.get(r.poi_id)
        base = {
            "id": r.id,
            "fact_key": r.fact_key,
            "category": r.category,
            "poi_id": r.poi_id,
            # 提示词 §5.2 要求带上游景点信息，便于按景点/城市做硬过滤。
            "poi_name_zh": (poi.name_zh if poi else None),
            "poi_name_en": (poi.name_en if poi else None),
            "city": (poi.city if poi else None),
            "question": r.question,
            "answer_text": r.answer_text or "",
            "answer_value": r.answer_value or {},
            "source_quote": quote,
            "source_title": (src.title if src else "") or "",
            "source_url": (src.url if src else None),
            "locator": r.locator,
            "fetched_at": r.fetched_at.date().isoformat() if r.fetched_at else None,
            "valid_until": r.valid_until.isoformat() if r.valid_until else None,
            "verified_level": r.verified_level,
            "constraint_grade": r.constraint_grade,
            "conflict_group": r.conflict_group,
            "search_tokens": r.search_tokens,
            "translations": r.translations or {},
            "locale": "zh-CN",
            "text_for_embedding": _text_for_fact(
                r.question, r.answer_text or "", _anchor_for(poi, "zh-CN")),
        }
        out.append(base)
        base_count += 1

        # translations 形状（见 app/facts/translate.py）：
        #   {locale: {"quote": ..., "answer": ..., "status": ..., "reviewed_by": ...}}
        for locale, t in (r.translations or {}).items():
            if not isinstance(t, dict) or t.get("status") == "missing":
                continue
            t_quote = (t.get("quote") or "").strip()
            t_answer = (t.get("answer") or "").strip()
            if not t_quote and not t_answer:
                continue
            translated = dict(base)
            translated["locale"] = locale
            translated["translation_status"] = t.get("status")
            # 译文行补**该语种**的景点名锚点：外文译文常不含主体（如 "08:00-18:00"），
            # 且越南语/泰语必须用官方译名（`Phố Tây`），用英文名锚不上。
            translated["text_for_embedding"] = _text_for_fact(
                t_quote, t_answer, _anchor_for(poi, locale))
            out.append(translated)

    stats = {
        "facts_active_total": len(rows),
        "facts_distinct": base_count,
        "facts_exported": len(out),          # = facts.jsonl 行数（含译文行）
        "facts_translation_rows": len(out) - base_count,
        # 各语种导出行数（2026-12-21 补）：便于核对「th 缺口」这类覆盖问题。
        # 期望值 = facts_active_total（每条事实每个语种一行）；低于该值即为缺失。
        "facts_by_locale": {loc: sum(1 for r in out if r.get("locale") == loc)
                            for loc in ("zh-CN", "en", "vi-VN", "th-TH")},
        "skipped_blocked": skipped_blocked,
        "skipped_expired": skipped_expired,
        "skipped_no_source_quote": skipped_no_quote,
        "facts_missing_source_quote": skipped_no_quote,
        "facts_expired_skipped": skipped_expired,
    }
    return out, stats


def export_pois(s: Session) -> tuple[list[dict], dict]:
    """导出景点语料（scenic + food，仅 active）。

    多语名：DB 已有官方名优先；否则用项目已发布的 scenic-i18n/names.json
    按中文名回填，并标 `name_i18n_source`（official_db / official_glossary /
    machine_i18n）。机器译文需人工校对，不冒充官方译名。
    """
    total = s.query(func.count(Poi.id)).scalar() or 0
    all_by_cat = {c: n for c, n in
                  s.query(Poi.category, func.count()).group_by(Poi.category).all()}
    rows = s.query(Poi).filter(Poi.status == "active").all()
    name_map = build_name_map()
    out: list[dict] = []
    for p in rows:
        names = effective_names(p, name_map)
        out.append({
            "id": p.id,
            "name_zh": p.name_zh,
            "name_vi": names["vi"],
            "name_en": names["en"],
            # 泰语名：DB 里已回填 382 条（来自 scenic-i18n 机翻，标 machine_i18n）
            "name_th": (p.name_th or None),
            "name_th_source": (p.name_th_source or None),
            "name_i18n_source": names["source"],
            "category": p.category,
            # 标注交付包 2026-12-18：13 类主类别，与排程口径 category 并存
            "category_annotated": p.category_annotated,
            "tags": p.tags,
            "city": p.city,
            "district": p.district,
            "address_zh": p.address_zh,
            "theme": p.theme,
            "level": p.level,
            "rating": float(p.rating) if p.rating is not None else None,
            # 五字段：室内外 / 停留区间 / 闭馆日
            "indoor": p.indoor,
            "stay_minutes": p.stay_minutes,
            "stay_min": p.stay_min,
            "stay_max": p.stay_max,
            "closed_days": p.closed_days,
            "closed_days_note": p.closed_days_note,
            "open_windows": p.open_windows,
            # 坐标可信度（与 status 解耦）
            "locate_status": p.locate_status,
            "coord_source": p.coord_source,
            # 「景区兼度假住宿」拆分：split_from 是库内父对象 id（可解析）
            "split_from": p.split_from,
            "split_role": p.split_role,
            "lat": float(p.lat) if p.lat is not None else None,
            "lng": float(p.lng) if p.lng is not None else None,
            "text_for_embedding": _text_for_poi_names(p, names),
        })
    missing_en = sum(1 for o in out if not o["name_en"])
    missing_vi = sum(1 for o in out if not o["name_vi"])
    missing_indoor = sum(1 for o in out if not o["indoor"] or o["indoor"] == "unknown")
    missing_hours = sum(1 for o in out if not o["open_windows"])
    stats = {
        "pois_total": total,
        "pois_all_by_category": all_by_cat,
        "pois_active_total": len(rows),
        "pois_exported": len(out),
        "pois_missing_name_en": missing_en,
        "pois_missing_name_vi": missing_vi,
        "pois_missing_indoor": missing_indoor,
        "pois_missing_open_windows": missing_hours,
    }
    return out, stats


def export_eval_cases(s: Session) -> tuple[list[dict], dict]:
    """导出评测集（表为空时返回空列表并提示）。

    修正：原实现读取了 EvalCase 上不存在的 `verdict` / `output` 字段
    （它们属于 EvalItem），导致即便表里有数据也会导出全空记录。
    """
    try:
        rows = s.query(EvalCase).order_by(EvalCase.case_no).all()
    except Exception:
        rows = []
    out: list[dict] = []
    for r in rows:
        out.append({
            "id": r.id,
            "case_no": r.case_no,
            "category": r.category,
            "kind": r.kind,
            "prompt_zh": r.prompt_zh,
            "required_fact_ids": list(r.required_fact_ids or []),
            "notes": r.notes,
            "dataset_version": r.dataset_version,
        })
    return out, {"eval_cases": len(out)}


def ensure_collection_csvs(s: Session) -> dict:
    """确保两份采集表存在；已存在则原样保留（不覆盖人工采集结果）。

    - taboo_facts.csv：当前库里 taboo 事实为 0，只写表头，等真实采集；
    - poi_names_i18n.csv：把所有 active scenic 列出来，已有官方英文名填入并标注来源。
    """
    taboo_path = os.path.join(OUT_DIR, "taboo_facts.csv")
    if not os.path.exists(taboo_path):
        with open(taboo_path, "w", encoding="utf-8", newline="") as f:
            csv.DictWriter(f, fieldnames=TABOO_HEADER).writeheader()

    i18n_path = os.path.join(OUT_DIR, "poi_names_i18n.csv")
    if not os.path.exists(i18n_path):
        pois = (s.query(Poi)
                .filter(Poi.status == "active", Poi.category == "scenic")
                .order_by(Poi.id).all())
        with open(i18n_path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=I18N_HEADER)
            w.writeheader()
            for p in pois:
                has_name = bool((p.name_en or "").strip() or (p.name_vi or "").strip())
                w.writerow({
                    "poi_id": p.id,
                    "amap_id": p.amap_id or "",
                    "name_zh": p.name_zh or "",
                    "name_en": p.name_en or "",
                    "name_vi": p.name_vi or "",
                    "source_note": "existing_db" if has_name else "",
                })

    def _rows(path: str) -> int:
        with open(path, "r", encoding="utf-8", newline="") as f:
            return max(sum(1 for _ in csv.reader(f)) - 1, 0)

    return {
        "taboo_facts_rows": _rows(taboo_path),
        "poi_names_i18n_rows": _rows(i18n_path),
    }


def _write_jsonl(path: str, records: list[dict]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main() -> None:
    _ensure_dir()
    s = Session(get_engine())
    try:
        facts, fstats = export_facts(s)
        pois, pstats = export_pois(s)
        evals, estats = export_eval_cases(s)
        csv_stats = ensure_collection_csvs(s)

        by_cat = {c: n for c, n in
                  s.query(FactRecord.category, func.count())
                  .filter(FactRecord.status == "active")
                  .group_by(FactRecord.category).all()}
        by_poi_cat = {c: n for c, n in
                      s.query(Poi.category, func.count())
                      .filter(Poi.status == "active")
                      .group_by(Poi.category).all()}
        facts_total = s.query(func.count(FactRecord.id)).scalar() or 0

        _write_jsonl(os.path.join(OUT_DIR, "facts.jsonl"), facts)
        _write_jsonl(os.path.join(OUT_DIR, "pois.jsonl"), pois)
        _write_jsonl(os.path.join(OUT_DIR, "eval_cases.jsonl"), evals)

        stats = {
            "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
            "source_db": "postgresql://127.0.0.1:54735/zhiyou",
            "facts_total": facts_total,
            "facts_by_category": by_cat,
            "facts_exported": len(facts),
            "pois_total": pstats["pois_total"],
            "pois_by_category": by_poi_cat,
            "pois_exported": len(pois),
            "pois_missing_name_en": pstats["pois_missing_name_en"],
            "pois_missing_name_vi": pstats["pois_missing_name_vi"],
            "eval_cases": len(evals),
            **fstats, **pstats, **estats, **csv_stats,
        }
        with open(os.path.join(OUT_DIR, "stats.json"), "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)

        print(f"导出完成 → {OUT_DIR}")
        print(f"  facts.jsonl       {len(facts)} 行（其中译文行 {fstats['facts_translation_rows']}）")
        print(f"  pois.jsonl        {len(pois)} 条")
        print(f"  eval_cases.jsonl  {len(evals)} 条")
        print(f"  按类别 facts: {by_cat}")
        if fstats["skipped_no_source_quote"]:
            print(f"  ⚠ 因缺 source_quote 跳过 {fstats['skipped_no_source_quote']} 条")
        if not evals:
            print("  ⚠ eval_cases 为空：需人工标注评测集（见提示词 §4 P2）")
        if not csv_stats["taboo_facts_rows"]:
            print("  ⚠ taboo_facts.csv 只有表头：需采集带真实出处的禁忌事实（见 §4 P0-1）")
    finally:
        s.close()


if __name__ == "__main__":
    main()
