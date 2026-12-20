"""补齐 RAG 数据集中「可由项目已有真实资产补齐」的缺口（幂等）。

对应 docs/RAG数据采集提示词_2026-12-18.md §4：
- P0-1 taboo：由 import_taboo_facts.py 已导入 DB 的 19 条真实禁忌事实导出 CSV；
- P0-2 景点名：用 scenic-i18n/glossary.json 的官方译名 + 已有 name_en；
  其余用 .i18n-work/out/names-*.json（机器译文，标 source_note=machine_i18n，需人工校对）；
- P0-3 transfer：给 27 条城市级交通事实补 city metadata（from_city/to_city，从 question 解析，不改出处）；
- P1-2 translations：用 .i18n-work/out/facts.json 的真实机翻，按 translate.py 的数字守卫校验后写入 rec.translations。

不做（无真实出处 / 需人工）：编造 taboo、编造官方译名、评测集人工标注、open_windows 抓取。
"""
from __future__ import annotations

import csv
import glob
import json
import os
import re

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sys as _sys
from pathlib import Path as _Path

from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.db import get_engine  # noqa: E402
from app.models import FactRecord, FactSource, Poi  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = os.path.join(ROOT, "server")
RAG_DIR = os.path.join(SERVER, "data", "rag_dataset")
I18N_OUT = os.path.join(ROOT, "web", ".i18n-work", "out")
GLOSSARY = os.path.join(ROOT, "web", "src", "data", "scenic-i18n", "glossary.json")

_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*(?::\d{1,2})?")

TABOO_HEADER = [
    "fact_key", "category", "poi_amap_id", "question", "answer_text",
    "source_title", "source_url", "source_quote", "locator", "fetched_at",
    "verified_level", "constraint_grade",
]
I18N_HEADER = ["poi_id", "amap_id", "name_zh", "name_en", "name_vi", "source_note"]


def _numbers(text: str) -> list[str]:
    out = []
    for raw in _NUMBER_RE.findall(text or ""):
        cleaned = raw.replace(",", "")
        try:
            v = float(cleaned)
            out.append(str(int(v)) if v.is_integer() else cleaned)
        except ValueError:
            out.append(cleaned)
    return sorted(out)


def _load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def fill_taboo_csv(s: Session) -> int:
    """从 DB 里已有的真实 taboo 事实导出交付 CSV（覆盖旧的空表头）。"""
    srcs = {x.id: x for x in s.query(FactSource).all()}
    pois = {p.id: p for p in s.query(Poi).all()}
    rows = (s.query(FactRecord)
            .filter(FactRecord.category == "taboo", FactRecord.status == "active")
            .order_by(FactRecord.id).all())
    path = os.path.join(RAG_DIR, "taboo_facts.csv")
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TABOO_HEADER)
        w.writeheader()
        for r in rows:
            src = srcs.get(r.source_id)
            poi = pois.get(r.poi_id)
            w.writerow({
                "fact_key": r.fact_key,
                "category": r.category,
                "poi_amap_id": (poi.amap_id if poi else "") or "",
                "question": r.question,
                "answer_text": r.answer_text or "",
                "source_title": (src.title if src else "") or "",
                "source_url": (src.url if src else "") or "",
                "source_quote": r.source_quote,
                "locator": r.locator or "",
                "fetched_at": r.fetched_at.date().isoformat() if r.fetched_at else "",
                "verified_level": r.verified_level,
                "constraint_grade": r.constraint_grade,
            })
    return len(rows)


def fill_transfer_city(s: Session) -> int:
    """从 question 解析 from_city/to_city 写入 answer_value（出处不动）。"""
    rows = (s.query(FactRecord)
            .filter(FactRecord.category == "transfer", FactRecord.poi_id.is_(None))
            .all())
    pat = re.compile(r"^(.+?市)到(.+?市)")
    changed = 0
    for r in rows:
        m = pat.match(r.question or "")
        if not m:
            continue
        av = dict(r.answer_value or {})
        frm, to = m.group(1), m.group(2)
        if av.get("from_city") == frm and av.get("to_city") == to:
            continue
        av["from_city"] = frm
        av["to_city"] = to
        av["mode"] = "rail"
        r.answer_value = av
        changed += 1
    if changed:
        s.commit()
    return changed


def fill_i18n_csv(s: Session) -> dict:
    """补 poi_names_i18n.csv：8 条官方 + glossary 官方译名 + 机器译文（标注）。"""
    glossary = _load_json(GLOSSARY).get("scenic", {})
    machine: dict[str, dict] = {}
    for path in glob.glob(os.path.join(I18N_OUT, "names-*.json")):
        machine.update(_load_json(path))

    pois = (s.query(Poi)
            .filter(Poi.status == "active", Poi.category == "scenic")
            .order_by(Poi.id).all())

    official = 0
    from_glossary = 0
    from_machine = 0
    path = os.path.join(RAG_DIR, "poi_names_i18n.csv")
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=I18N_HEADER)
        w.writeheader()
        for p in pois:
            en = (p.name_en or "").strip()
            vi = (p.name_vi or "").strip()
            # DB 现在已有回写的译名，但**来源必须看 name_i18n_source**：
            # 只有 official_db / official_glossary 才算官方，machine_i18n 仍需校对。
            db_src = (getattr(p, "name_i18n_source", None) or "").strip()
            if en or vi:
                if db_src in ("official_db", "official_glossary"):
                    note = db_src
                    official += 1
                elif db_src == "machine_i18n":
                    note = "machine_i18n need_review"
                    from_machine += 1
                else:
                    note = "existing_db_unknown_source"
            else:
                note = ""

            if not en:
                # ① 官方译名表：按中文名精确命中（含"阳朔西街"等别名）
                name_hit = None
                for zh, val in glossary.items():
                    if zh and zh in (p.name_zh or ""):
                        name_hit = val
                        break
                if name_hit:
                    en = name_hit
                    note = "official_glossary"
                    from_glossary += 1
                else:
                    # ② 项目机翻产出（需人工校对）
                    mt = machine.get(p.scenic_id or "", {})
                    mt_name = (mt.get("name") or {}) if isinstance(mt, dict) else {}
                    if mt_name.get("en"):
                        en = mt_name["en"]
                        note = "machine_i18n need_review"
                        from_machine += 1
            if not vi:
                mt = machine.get(p.scenic_id or "", {})
                mt_name = (mt.get("name") or {}) if isinstance(mt, dict) else {}
                if mt_name.get("vi"):
                    vi = mt_name["vi"]
                    if not note or note == "existing_db":
                        note = "machine_i18n need_review"

            w.writerow({
                "poi_id": p.id,
                "amap_id": p.amap_id or "",
                "name_zh": p.name_zh or "",
                "name_en": en,
                "name_vi": vi,
                "source_note": note,
            })
    return {"official": official, "from_glossary": from_glossary,
            "from_machine": from_machine, "total": len(pois)}


def fill_translations(s: Session) -> dict:
    """用项目机翻产出补 fact_records.translations，数字守卫不过的跳过。"""
    data = _load_i18n_facts()
    rows = s.query(FactRecord).all()
    written = 0
    skipped_number = 0
    skipped_no_mapping = 0
    for r in rows:
        if r.translations:
            continue
        quote = (r.source_quote or "").strip()
        tr = data.get(quote)
        if not tr:
            skipped_no_mapping += 1
            continue
        nums = _numbers(quote)
        rec_tr = {}
        bad = False
        for locale, key in (("en", "en"), ("vi-VN", "vi"), ("th-TH", "th")):
            text = (tr.get(key) or "").strip()
            if not text:
                continue
            if _numbers(text) != nums:
                bad = True
                break
            rec_tr[locale] = {
                "quote": text, "answer": "",
                "status": "machine", "reviewed_by": None,
            }
        if bad or not rec_tr:
            skipped_number += 1
            continue
        r.translations = rec_tr
        written += 1
    if written:
        s.commit()
    return {"written": written, "skipped_number_mismatch": skipped_number,
            "skipped_no_mapping": skipped_no_mapping}


def _load_i18n_facts() -> dict:
    out: dict[str, dict] = {}
    path = os.path.join(I18N_OUT, "facts.json")
    if not os.path.exists(path):
        return out
    data = _load_json(path)
    for group in data.values():
        if isinstance(group, dict):
            out.update(group)
    return out


def main() -> None:
    s = Session(get_engine())
    try:
        n_taboo = fill_taboo_csv(s)
        n_transfer = fill_transfer_city(s)
        i18n = fill_i18n_csv(s)
        tr = fill_translations(s)
        print(f"taboo_facts.csv     : {n_taboo} 条真实禁忌事实")
        print(f"transfer city meta  : {n_transfer} 条补 from_city/to_city")
        print(f"poi_names_i18n.csv  : {i18n['total']} 行（官方 {i18n['official']}，"
              f"glossary {i18n['from_glossary']}，machine {i18n['from_machine']}）")
        print(f"translations        : 写入 {tr['written']}；数字守卫跳过 {tr['skipped_number_mismatch']}；"
              f"无映射 {tr['skipped_no_mapping']}")
    finally:
        s.close()


if __name__ == "__main__":
    main()
