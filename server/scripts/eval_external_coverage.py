"""用 20 条人工审核行程评测校验器的覆盖率。

回答一个具体问题：**人工指出的问题，我的校验器能抓出多少？**

方法（不做过度设计）：
1. 读 `external_trips_v1.jsonl`（人工批判已打标签）；
2. 把每条人工批判的标签，映射到「理论上应该由哪个 ruleId 负责」；
3. 输出两类结果：
   - **有规则覆盖**：该 ruleId 在现有体系里存在（说明"能力有，只是没跑在这些数据上"）；
   - **无规则覆盖**：现有体系里根本没有对应检查（真缺口，需要新增）。

为什么不做"跑一遍 validate 看实际命中"：
这 20 条是**文字攻略**，不是 `plan_json`——没有 arrive/leave 时刻、没有 poi_id、
没有车程矩阵。硬塞进 `validate()` 只能得到一堆"缺字段"，没有信息量。
真正可做的是**规则覆盖度盘点**，据此决定补哪些规则。

用法：
    python scripts/eval_external_coverage.py
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parents[1] / "data" / "eval"
DATA = EVAL_DIR / "external_trips_v1.jsonl"

#: 人工问题标签 → 负责的 ruleId（空 = 现有体系无覆盖，属真缺口）
#:
#: 2026-12-19 更新：
#: - 第一批补 `return_anchor_missing` / `advance_booking_missing`（67% → 84%）
#: - 第二批补 `poi_type_repeated` / `daytime_idle` / `walk_cap_exceeded`（84% → 96%）
#: - 仅剩「商业软文」无覆盖，且它**不是排程问题**（内容审核），刻意不做成 ruleId
TAG_TO_RULES: dict[str, list[str]] = {
    "transfer_time_missing": ["max_drive_per_day", "travel_anomaly", "cross_city_day_trip"],
    "too_rushed": ["time_overflow", "max_drive_per_day"],
    "opening_hours_unverified": ["open_hours_conflict"],
    "weather_dependent": ["weather_outdoor_conflict"],
    "hotel_change_baggage": ["hotel_anchor_conflict"],
    "meal_not_planned": ["meal_missing"],
    "advance_booking_missing": ["advance_booking_missing"],
    "return_anchor_missing": ["return_anchor_missing"],
    "poi_type_repeated": ["poi_type_repeated"],
    "daytime_idle": ["daytime_idle"],
    "walk_too_much": ["walk_cap_exceeded"],
    # ---- 刻意不覆盖：内容审核问题，不是排程问题 ----
    "commercial_content": [],
}

#: 标签的中文说明（报告可读性）
TAG_LABELS: dict[str, str] = {
    "transfer_time_missing": "接驳/车程没留",
    "weather_dependent": "依赖天气/潮汐/船班",
    "opening_hours_unverified": "开放时间/闭馆未核",
    "too_rushed": "太赶/时间不够",
    "advance_booking_missing": "预约/抢票未提示",
    "return_anchor_missing": "返程时间没锚点",
    "poi_type_repeated": "景点类型重复",
    "hotel_change_baggage": "换酒店带行李",
    "commercial_content": "商业软文",
    "walk_too_much": "步行量过大",
    "daytime_idle": "白天空置",
    "meal_not_planned": "没写午餐",
}


def load() -> list[dict]:
    if not DATA.exists():
        raise SystemExit(f"缺少评测数据：{DATA}\n先运行 scripts/import_external_eval.py")
    return [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> None:
    records = load()
    tag_counts: Counter = Counter()
    for rec in records:
        tag_counts.update(rec.get("issue_tags") or [])

    covered: list[tuple[str, int, list[str]]] = []
    gaps: list[tuple[str, int]] = []
    for tag, n in tag_counts.most_common():
        rules = TAG_TO_RULES.get(tag, [])
        if rules:
            covered.append((tag, n, rules))
        else:
            gaps.append((tag, n))

    total = sum(tag_counts.values())
    covered_n = sum(n for _, n, _ in covered)
    gap_n = sum(n for _, n in gaps)

    print("=" * 74)
    print(f"外部行程评测：{len(records)} 条人工审核攻略，共 {total} 处人工批判")
    print("=" * 74)

    print(f"\n【已有规则覆盖】{covered_n}/{total} 处（{covered_n * 100 // max(total, 1)}%）")
    for tag, n, rules in covered:
        label = TAG_LABELS.get(tag, tag)
        print(f"  {label:<18} {n:>2} 处  → {', '.join(rules)}")

    print(f"\n【无规则覆盖 · 真缺口】{gap_n}/{total} 处（{gap_n * 100 // max(total, 1)}%）")
    for tag, n in gaps:
        label = TAG_LABELS.get(tag, tag)
        print(f"  {label:<18} {n:>2} 处")

    print("\n" + "=" * 74)
    print("按城市看问题分布")
    print("=" * 74)
    by_city: dict[str, Counter] = defaultdict(Counter)
    for rec in records:
        city = (rec.get("city") or "?").split("+")[0].split("（")[0]
        by_city[city].update(rec.get("issue_tags") or [])
    for city, cnt in sorted(by_city.items(), key=lambda kv: -sum(kv[1].values())):
        top = "、".join(TAG_LABELS.get(t, t) for t, _ in cnt.most_common(3))
        print(f"  {city:<10} 共 {sum(cnt.values()):>2} 处   主要：{top}")

    print("\n" + "=" * 74)
    print("建议新增的规则（按人工提及次数排序）")
    print("=" * 74)
    for tag, n in gaps:
        if tag == "commercial_content":
            print(f"  - {TAG_LABELS[tag]}（{n} 处）：**非排程问题**，属内容审核，不建议做成 ruleId")
            continue
        print(f"  - {TAG_LABELS[tag]}（{n} 处）")


if __name__ == "__main__":
    main()
