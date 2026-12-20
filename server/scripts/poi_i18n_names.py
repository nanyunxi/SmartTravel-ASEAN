"""从项目已发布的 scenic-i18n 资产构建 POI 多语名查询表（只读，不改 DB）。

来源：
- web/src/data/scenic-i18n/names.json : {scenic_id: {en, vi, th}}，标 machineTranslated=true
- web/.i18n-work/names-input-*.json   : {id, name_zh, city, ...}（id 与上面 scenic_id 对应）
- web/src/data/scenic-i18n/glossary.json : 59 个 canonical 官方英文译名（zh -> en）

返回 name_zh -> {"en":..., "vi":..., "th":..., "source": "official_glossary"|"machine_i18n"}
优先级：glossary 官方译名 > machine_i18n。
"""
from __future__ import annotations

import glob
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCENIC_I18N = os.path.join(ROOT, "web", "src", "data", "scenic-i18n")
I18N_WORK = os.path.join(ROOT, "web", ".i18n-work", "out")


def _load(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_name_map() -> dict[str, dict]:
    result: dict[str, dict] = {}

    # ① 机翻（names.json）：id -> zh 映射来自 names-input-*.json
    zh_by_id: dict[str, str] = {}
    for path in glob.glob(os.path.join(ROOT, "web", ".i18n-work", "names-input-*.json")):
        for row in _load(path):
            if row.get("id") and row.get("name"):
                zh_by_id[row["id"]] = row["name"].strip()

    names_path = os.path.join(SCENIC_I18N, "names.json")
    if os.path.exists(names_path):
        items = _load(names_path).get("items", {})
        for sid, tr in items.items():
            zh = zh_by_id.get(sid)
            if not zh or not isinstance(tr, dict):
                continue
            result[zh] = {
                "en": (tr.get("en") or "").strip(),
                "vi": (tr.get("vi") or "").strip(),
                "th": (tr.get("th") or "").strip(),
                "source": "machine_i18n",
            }

    # ② glossary 官方译名覆盖 en
    glossary_path = os.path.join(SCENIC_I18N, "glossary.json")
    if os.path.exists(glossary_path):
        canonical = _load(glossary_path).get("scenic", {})
        for zh, en in canonical.items():
            if not zh or not en:
                continue
            # 精确名优先；同时给"X景区"这类带后缀名做包含匹配
            entry = result.setdefault(zh, {"en": "", "vi": "", "th": "", "source": "official_glossary"})
            entry["en"] = en
            if entry["source"] == "machine_i18n":
                entry["source"] = "official_glossary"

    return result


def effective_names(poi, name_map: dict[str, dict]) -> dict:
    """返回 POI 的最终 en/vi 与来源标注。DB 已有官方名优先。"""
    zh = (poi.name_zh or "").strip()
    hit = name_map.get(zh) or {}
    en = (poi.name_en or "").strip() or hit.get("en") or ""
    vi = (poi.name_vi or "").strip() or hit.get("vi") or ""
    source = "official_db" if (poi.name_en or "").strip() else (hit.get("source") or "")
    return {"en": en or None, "vi": vi or None, "source": source or None}
