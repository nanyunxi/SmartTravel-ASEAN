"""重建 RAG 评测集：修正「同句多义」缺陷，改用可区分的真实查询。

原种子集的缺陷（实测）
----------------------
`seed_rag_eval_cases.py` 直接拿 `source_quote` 的机翻当查询，导致
「Free admission」「Miễn phí vào cửa」「เข้าชมฟรี」各重复 5 次，
却分别期望命中 5 个不同 fact。这类查询在语义上**无法区分**目标事实
（都是"免费"），向量检索也不可能命中——评测结果会系统性低估。

修正原则
--------
- 查询必须**带景点名**，能唯一定位一条事实；
- 优先用 `fact.question`（中文，天然带景点名）；
- 外文查询用「景点名 + 该语种的问法模板」拼装，**景点名用译名**，
  避免退化成通用短句；
- 保留 `required_fact_ids` 作为判定标准。

用法：
    python scripts/reseed_rag_eval_cases.py --dry-run
    python scripts/reseed_rag_eval_cases.py
"""
from __future__ import annotations

import argparse
import json
import os

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import sys as _sys
from pathlib import Path as _Path

from sqlalchemy.orm import Session  # noqa: E402

# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))

from app.core.db import get_engine  # noqa: E402
from app.models import EvalCase, FactRecord, Poi  # noqa: E402

#: 按 category 的问法模板。占位符 {poi} 用景点名（外文用译名）。
TEMPLATES = {
    "ticket": {
        "zh-CN": "{poi}的门票多少钱？",
        "en": "How much is the ticket for {poi}?",
        "vi-VN": "Vé vào {poi} bao nhiêu tiền?",
        "th-TH": "ค่าเข้าชม {poi} เท่าไหร่",
    },
    "hours": {
        "zh-CN": "{poi}几点开门？",
        "en": "What time does {poi} open?",
        "vi-VN": "{poi} mở cửa lúc mấy giờ?",
        "th-TH": "{poi} เปิดกี่โมง",
    },
    "taboo": {
        "zh-CN": "{poi}有什么注意事项？",
        "en": "What should I know before visiting {poi}?",
        "vi-VN": "Cần lưu ý gì khi đến {poi}?",
        "th-TH": "ต้องระวังอะไรเมื่อไป {poi}",
    },
    "transfer": {
        "zh-CN": "{poi}怎么去？",
        "en": "How do I get to {poi}?",
        "vi-VN": "Đi đến {poi} bằng cách nào?",
        "th-TH": "ไป {poi} อย่างไร",
    },
}

LOCALES = ("zh-CN", "en", "vi-VN", "th-TH")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--per-locale", type=int, default=12)
    args = ap.parse_args()

    s = Session(get_engine())
    try:
        pois = {p.id: p for p in s.query(Poi).all()}
        facts = (s.query(FactRecord)
                 .filter(FactRecord.status == "active",
                         FactRecord.poi_id.isnot(None))
                 .order_by(FactRecord.id).all())

        # 优先选有 poi 且有译名的（外文查询需要景点译名）
        picked: list[tuple[FactRecord, str, str]] = []
        for locale in LOCALES:
            n = 0
            for f in facts:
                if n >= args.per_locale:
                    break
                poi = pois.get(f.poi_id)
                if poi is None:
                    continue
                tmpl = TEMPLATES.get(f.category, {}).get(locale)
                if not tmpl:
                    continue
                if locale == "zh-CN":
                    name = poi.name_zh
                elif locale == "en":
                    name = poi.name_en
                elif locale == "vi-VN":
                    name = poi.name_vi or poi.name_en
                else:
                    name = poi.name_en
                if not name:
                    continue
                q = tmpl.format(poi=name)
                # 同一 fact 在同一语种只取一次
                if any(p[0].id == f.id and p[1] == locale for p in picked):
                    continue
                picked.append((f, locale, q))
                n += 1

        print(f"生成 {len(picked)} 条（{len(LOCALES)} 语 × 最多 {args.per_locale}）")

        if not args.dry_run:
            # 清掉旧种子（dataset_version 前缀 v1-seed 的）
            old = s.query(EvalCase).filter(EvalCase.dataset_version == "v1-seed").all()
            for c in old:
                s.delete(c)
            s.flush()

            for i, (f, locale, q) in enumerate(picked, start=1):
                s.add(EvalCase(
                    case_no=i,
                    category=f.category,
                    kind="cross_lingual" if locale != "zh-CN" else "colloquial",
                    prompt_zh=f.question,
                    required_fact_ids=[f.id],
                    notes=json.dumps({
                        "locale": locale,
                        "query": q,
                        "difficulty": "cross_lingual" if locale != "zh-CN" else "colloquial",
                        "seed": "reseed_v2_disambiguated",
                        "source_fact_key": f.fact_key,
                    }, ensure_ascii=False),
                    dataset_version="v2",
                ))
            s.commit()
            print(f"已写入 {len(picked)} 条（dataset_version=v2），旧 v1-seed 已清理")
        else:
            for p in picked[:6]:
                print(f"  [{p[1]}] {p[2]}")
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
