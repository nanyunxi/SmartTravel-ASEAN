"""重翻质量不达标的译文（vi/th 里有英文残留的）。

问题
----
机翻对 vi/th 会**整段不译**或**混入英文单词**：
- `#456 [vi]` = `...ngồi trên thuyền bamboo...`（bamboo 未译）
- `#456 [th]` = `Children under 1 meter...`（整段是英文）
- `#465 [th]` = `Xianggong Mountain Sunrise Special Line...`（整段英文）

这些正是真实口语评测里越南语/泰语失败的根因——索引里是英文，用户说越南语。

修复
----
1. 用**术语提示**约束模型（`竹筏=bè tre`、`鞋套=bao giày`…）；
2. 重译后**检测英文残留**，仍有残留则判废（不写库）；
3. 数字守卫不变（数字必须一致）。

用法：
    python scripts/retranslate_bad.py --dry-run
    python scripts/retranslate_bad.py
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
from app.facts.glossary_terms import has_any_residue, term_hint  # noqa: E402
from app.facts.translate import _normalize_numbers  # noqa: E402
from app.llm.agent import complete  # noqa: E402
from app.models import FactRecord  # noqa: E402

LOCALES = ("vi-VN", "th-TH")
_LOC_NAME = {"vi-VN": "Vietnamese", "th-TH": "Thai"}

_PROMPT = (
    "Translate the Chinese text below into {locale}. "
    "Output ONLY the translation, no preamble, no explanation. "
    "Keep every number exactly as written (times, prices, distances). "
    "Use these tourism terms strictly: {terms}\n"
    "Do NOT leave any English words in the output.\n"
    "TEXT: {text}"
)


async def _retranslate(text: str, locale: str) -> str | None:
    prompt = _PROMPT.format(
        locale=_LOC_NAME[locale],
        terms=term_hint(locale),
        text=text,
    )
    try:
        out, _usage = await complete([{"role": "user", "content": prompt}])
    except Exception:
        return None
    out = (out or "").strip().strip('"').strip()
    if not out:
        return None
    # 英文残留 → 判废（这正是要修的问题，不能原样写回）
    if has_any_residue(out):
        return None
    # 数字守卫
    if _normalize_numbers(out) != _normalize_numbers(text):
        return None
    return out


async def _run(dry: bool) -> int:
    s = Session(get_engine())
    try:
        todo: list[tuple[FactRecord, str]] = []
        for r in s.query(FactRecord).filter(FactRecord.status == "active").all():
            for loc in LOCALES:
                q = ((r.translations or {}).get(loc) or {}).get("quote") or ""
                if q and has_any_residue(q):
                    todo.append((r, loc))
        print(f"待重翻：{len(todo)} 条")

        ok = fail = 0
        for i, (r, loc) in enumerate(todo, 1):
            src = (r.source_quote or "").strip()
            new = await _retranslate(src, loc)
            if new is None:
                fail += 1
                print(f"  [{i}/{len(todo)}] fact#{r.id} [{loc}] 重翻失败（残留/数字不符）")
                continue
            if not dry:
                tr = dict(r.translations or {})
                tr[loc] = {"quote": new, "answer": "", "status": "machine", "reviewed_by": None}
                r.translations = tr
            ok += 1
            if i % 3 == 0:
                print(f"  [{i}/{len(todo)}] 已重翻 {ok}")

        if not dry:
            s.commit()
        print(f"{'[dry-run] ' if dry else ''}成功 {ok}，失败 {fail}")
        return ok
    finally:
        s.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    asyncio.run(_run(args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
