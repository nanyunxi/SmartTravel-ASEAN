"""导入《测评集人工审核交付包 2026-12-19》到 `eval_cases`。

来源文件
--------
- `03_关口4_T2.2_合理性标注_40条_已填.csv`：40 条行程合理性标注（真实 6 + 合成 34）
- `06_关口5_T2.3_正例重写_19条_已填.csv`：19 条人工修正正例

设计取舍（重要）
----------------
1. **这批是「行程评测」，不是「RAG 检索评测」**。`eval_cases` 表此前只有 RAG 用例
   （`dataset_version='v2'`，问句→期望命中 fact）。两类数据语义不同，必须靠
   `dataset_version` 区分：
   - RAG 检索：`v2`
   - 行程合理性：`v1-itinerary`（对应交付包的 dataset_version=v1）
   - 行程正例：`v1-golden`
2. **`source_kind` 是核心元数据**。34/40 是系统自己跑出来的合成样本，
   用它当「系统质量」的度量属循环论证。必须写进 `notes`，让下游知道
   这批数据的真实性质（缺陷发现集，而非质量基准）。
3. **真实 6 条不能当正例**：设计文档 §1.3 明确「历史行程会把错误一并学走」。
   `notes` 里标注 `real_history` 且 `usable_as_positive=false`。
4. `case_no` 用交付包的 `sample_id` 数字（IT-0025 → 25，SY-001 → 1001），
   避免与 RAG 用例的 1..39 冲突。

用法：
    python scripts/import_itinerary_eval.py --dry-run
    python scripts/import_itinerary_eval.py
"""
from __future__ import annotations

import argparse
import csv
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
from app.models import EvalCase  # noqa: E402

PKG = os.path.join(
    r"C:\Users\Nanxi_New\Documents\deepseek-harness\default-workspace",
    "交付包_2026-12-19", "测评集",
)
T22 = os.path.join(PKG, "03_关口4_T2.2_合理性标注_40条_已填.csv")
T23 = os.path.join(PKG, "06_关口5_T2.3_正例重写_19条_已填.csv")

VERDICT_MAP = {"合理": "reasonable", "不合理": "unreasonable", "存疑": "uncertain"}

#: `eval_cases.kind` 是 varchar(15)、`dataset_version` 是 varchar(10)，
#: 不能直接放长字符串。用短码 + notes 里放全称。
KIND_T22 = "itin_reason"      # itinerary_reasonableness
KIND_T23 = "itin_golden"      # itinerary_golden
VER_T22 = "v1-itin"           # 行程合理性标注
VER_T23 = "v1-golden"         # 人工修正正例


def _case_no(sample_id: str) -> int:
    """IT-0025 -> 25；SY-001 -> 1001（与 RAG 用例的 1..39 不冲突）。"""
    m = re.search(r"(\d+)", sample_id or "")
    if not m:
        return 9000
    n = int(m.group(1))
    return n if sample_id.upper().startswith("IT") else 1000 + n


def _read(path: str) -> list[dict]:
    if not os.path.exists(path):
        print(f"[警告] 缺少 {os.path.basename(path)}")
        return []
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def import_t22(s: Session, dry: bool) -> tuple[int, int]:
    rows = _read(T22)
    created = skipped = 0
    for r in rows:
        sid = (r.get("sample_id") or "").strip()
        if not sid:
            continue
        cno = _case_no(sid)
        exists = (s.query(EvalCase)
                  .filter(EvalCase.case_no == cno,
                          EvalCase.dataset_version == VER_T22).first())
        if exists:
            skipped += 1
            continue
        verdict_raw = (r.get("标注结论(合理/不合理/存疑)") or "").strip()
        verdict = VERDICT_MAP.get(verdict_raw, "unknown")
        source_kind = (r.get("source_kind") or "").strip()
        notes = json.dumps({
            "sample_id": sid,
            "source_kind": source_kind,          # 真实历史 / 合成
            "locale": (r.get("locale") or "").strip(),
            "city_cluster": (r.get("city_cluster") or "").strip(),
            "days_requested": (r.get("days请求") or "").strip(),
            "days_actual": (r.get("days实际") or "").strip(),
            "verdict": verdict,
            "reason_codes": (r.get("原因码") or "").strip(),
            "issue_location": (r.get("问题定位(第几日/第几站)") or "").strip(),
            "issue_desc": (r.get("问题描述") or "").strip(),
            "annotator": (r.get("标注人") or "").strip(),
            "annotated_at": (r.get("标注日期") or "").strip(),
            # 关键：真实历史不能当正例（设计文档 §1.3）
            "usable_as_positive": verdict == "reasonable" and source_kind != "真实历史",
            "caveat": ("合成样本由被测系统自身生成，用于发现缺陷而非度量质量"
                       if source_kind == "合成" else
                       "真实历史行程可能含旧系统缺陷，不可直接作为正例"),
        }, ensure_ascii=False)
        if not dry:
            s.add(EvalCase(
                case_no=cno,
                category=(r.get("city_cluster") or "行程")[:10],
                kind=KIND_T22,
                prompt_zh=(r.get("行程摘要") or sid)[:2000],
                required_fact_ids=None,
                notes=notes[:4000],
                dataset_version=VER_T22,
            ))
        created += 1
    return created, skipped


def import_t23(s: Session, dry: bool) -> tuple[int, int]:
    rows = _read(T23)
    created = skipped = 0
    for r in rows:
        sid = (r.get("sample_id") or "").strip()
        if not sid:
            continue
        cno = _case_no(sid) + 500   # 正例与标注错开编号
        exists = (s.query(EvalCase)
                  .filter(EvalCase.case_no == cno,
                          EvalCase.dataset_version == VER_T23).first())
        if exists:
            skipped += 1
            continue
        notes = json.dumps({
            "sample_id": sid,
            "locale": (r.get("locale") or "").strip(),
            "city_cluster": (r.get("city_cluster") or "").strip(),
            "days": (r.get("days(请求/实际)") or "").strip(),
            "original_summary": (r.get("原行程摘要") or "").strip(),
            "issues": (r.get("问题要点") or "").strip(),
            "fix_basis": (r.get("修正建议(PO确认口径)") or "").strip(),
            "corrected_plan": (r.get("修正稿(站点+时段,人工填写)") or "").strip(),
            "fix_reason": (r.get("修正理由") or "").strip(),
            "diff_id": (r.get("diff编号") or "").strip(),
            "rewriter": (r.get("重写人") or "").strip(),
            "rewritten_at": (r.get("日期") or "").strip(),
            "usable_as_positive": True,   # 人工逐条修正，是真正的 golden
            "caveat": "人工修正正例；站点时段已过机械校验",
        }, ensure_ascii=False)
        if not dry:
            s.add(EvalCase(
                case_no=cno,
                category=(r.get("city_cluster") or "行程")[:10],
                kind=KIND_T23,
                prompt_zh=(r.get("原行程摘要") or sid)[:2000],
                required_fact_ids=None,
                notes=notes[:4000],
                dataset_version=VER_T23,
            ))
        created += 1
    return created, skipped


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    s = Session(get_engine())
    try:
        c22, k22 = import_t22(s, args.dry_run)
        c23, k23 = import_t23(s, args.dry_run)
        if not args.dry_run:
            s.commit()
        tag = "[dry-run] " if args.dry_run else ""
        print(f"{tag}T2.2 合理性标注 : 新增 {c22}，跳过 {k22}")
        print(f"{tag}T2.3 正例重写   : 新增 {c23}，跳过 {k23}")
        if not args.dry_run:
            from collections import Counter
            allc = s.query(EvalCase).all()
            print("库内 eval_cases 分布:",
                  dict(Counter(c.dataset_version for c in allc)))
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
