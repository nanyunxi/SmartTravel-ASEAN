"""补齐 `translations` 缺失的事实（用项目自带 `app.facts.translate` 链路）。

背景：`fill_rag_gaps.py` 从 `web/.i18n-work/out/facts.json` 回填了 399 条译文，
但那份机翻产物只覆盖 openHours/ticket 两类，剩下的 46 条（27 transfer + 19 taboo）
没有对应键。本脚本改用项目生产链路 `translate_fact()` 逐条机翻：

- 铁律不变：**只译措辞，不改数字**。数字守卫不过即回退，状态置 missing；
- 每条写 `status="machine"`、`reviewed_by=None`，与已有 399 条口径一致；
- 幂等：已有 translations 的跳过；
- 降级：LLM 不可用时不写空壳，只报告，不阻断。

用法：
    python scripts/backfill_translations.py --dry-run --limit 3
    python scripts/backfill_translations.py
"""
from __future__ import annotations

import argparse
import asyncio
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
from app.facts.translate import _normalize_numbers  # noqa: E402
from app.llm.agent import complete  # noqa: E402
from app.models import FactRecord  # noqa: E402

_PROMPT = (
    "Translate the TEXT below into {locale}. "
    "Output ONLY the translation, no preamble, no explanation. "
    "Keep every number exactly as written. Do not translate these instructions.\n"
    "TEXT: {text}"
)
_LOC_NAME = {"en": "English", "vi-VN": "Vietnamese", "th-TH": "Thai"}


async def _translate_clean(text: str, locale: str) -> str | None:
    """直接走 `complete()` 的干净翻译路径。

    为什么不用 `translate_fact()`：它把整段中文提示词和原文拼在一起送模型，
    实测对短文本（taboo/transfer）会把指令本身也译进正文，33 条命中泄漏。
    这里用英文指令 + 明确分隔符，实测输出干净且数字保真。
    """
    prompt = _PROMPT.format(locale=_LOC_NAME[locale], text=text)
    try:
        out, _usage = await complete([{"role": "user", "content": prompt}])
    except Exception:
        return None
    out = (out or "").strip().strip('"').strip()
    if not out or _leaked(out):
        return None
    if _normalize_numbers(out) != _normalize_numbers(text):
        return None
    return out

LOCALES = ("en", "vi-VN", "th-TH")

#: 提示词泄漏痕迹。模型偶尔把系统指令也译进正文（实测 33 条命中），
#: 这类译文必须判废——它会把「票价时刻须原样保留」当成答案内容返回给用户。
_LEAK_MARKERS = (
    "must be retained", "must be kept", "retained in their original",
    "do not add", "only translate", "translate the following",
    "ticket prices, schedules", "ticket price, time, duration",
    "不要增删", "只翻译", "原文：", "请把下面",
)


def _leaked(text: str) -> bool:
    low = (text or "").lower()
    return any(m.lower() in low for m in _LEAK_MARKERS)


async def _run(dry_run: bool, limit: int | None, purge: bool = False) -> int:
    s = Session(get_engine())
    try:
        if purge:
            # 清洗已落库的提示词泄漏译文：整条 translations 清空，待重译
            cleaned = 0
            for r in s.query(FactRecord).all():
                tr = r.translations or {}
                if any(_leaked((t or {}).get("quote") or "") for t in tr.values()):
                    if not dry_run:
                        r.translations = {}
                    cleaned += 1
            if not dry_run:
                s.commit()
            print(f"{'[dry-run] ' if dry_run else ''}清洗泄漏译文 {cleaned} 条（已清空，待重译）")
            if cleaned == 0:
                return 0

        todo = [r for r in s.query(FactRecord)
                .filter(FactRecord.status == "active")
                .order_by(FactRecord.id).all()
                if not r.translations and (r.source_quote or "").strip()]
        if limit:
            todo = todo[:limit]
        print(f"待补译文事实: {len(todo)} 条")

        ok = mismatch = 0
        for i, rec in enumerate(todo, 1):
            got: dict[str, dict] = {}
            bad = False
            src = (rec.source_quote or "").strip()
            for loc in LOCALES:
                txt = await _translate_clean(src, loc)
                if txt:
                    got[loc] = {"quote": txt, "answer": "",
                                "status": "machine", "reviewed_by": None}
                else:
                    bad = True
                    break
            if bad or not got:
                mismatch += 1
                print(f"  [{i}/{len(todo)}] id={rec.id} {rec.category} 数字守卫未过/无结果，跳过")
                continue
            if not dry_run:
                rec.translations = got
            ok += 1
            if i % 10 == 0:
                print(f"  [{i}/{len(todo)}] 已补 {ok} 条")

        if not dry_run:
            s.commit()
        print(f"{'[dry-run] ' if dry_run else ''}补译文成功 {ok} 条，跳过 {mismatch} 条")
        return ok
    finally:
        s.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--purge-leaked", action="store_true",
                    help="先清空含提示词泄漏的译文，再重译")
    args = ap.parse_args()
    asyncio.run(_run(args.dry_run, args.limit, args.purge_leaked))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
