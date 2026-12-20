"""把人工审核的 20 条外部行程脚本解析成结构化评测基准（JSONL）。

输入：`外部公开行程脚本_20条_v1.xlsx`（人工逐条批判）
输出：`server/data/eval/external_trips_v1.jsonl` + `external_trips_stats.json`

为什么值得做（2026-12-19 评估）
--------------------------------
这 20 条是**真实公开行程 + 人工逐条批判**，正是项目一直缺的 ground truth：
- 有人工判定「合理在哪、不合理在哪」；
- 覆盖桂林/北海/南宁/柳州/崇左/河池/钦州 7 个片区；
- 批判集中在「接驳没留」「返程没锚点」「预约没提示」等真实痛点。

有了它才能回答「我的校验器到底能抓出多少人工指出的问题」——
这是任何规则改动的前提基线。

结构化字段
----------
- `id` / `platform` / `city` / `days_label`
- `core_pois`: 核心点位列表
- `daily_plan`: 逐日行程原文（D1/D2… 拆成 list）
- `reference_scene`: 人工标注的"适合参考的场景"
- `human_verdict`: 人工"合理评判"
- `human_issues`: 人工"不合理批判理由及建议"
- `issue_tags`: 从批判文本里确定性打标签（用于覆盖率统计）
- `human_ok`: 是否整体合理（从"合理评判"首词判定）
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from openpyxl import load_workbook

SRC = Path(
    r"C:\Users\Nanxi_New\Documents\xwechat_files"
    r"\wxid_doa1u2p90s7522_85e6\temp\RWTemp\2026-12"
    r"\0f7b19b7dbf5a6af412b6ce97e5acc67\外部公开行程脚本_20条_v1.xlsx"
)
OUT_DIR = Path(
    r"C:\Users\Nanxi_New\Documents\Qoder\2026-11-25\c900c43c\SmartTravel-ASEAN\server\data\eval"
)

#: 人工批判文本 → 问题标签（确定性正则，人工复核过语义）
ISSUE_PATTERNS: dict[str, str] = {
    "too_rushed": r"偏赶|太赶|很赶|赶时间|时间紧|紧极|压成|连轴|来不及|走不完|逛不完",
    "transfer_time_missing": r"车程|接驳|转场|方向折返|回头路|跨区|跨县|跨城",
    "weather_dependent": r"潮汐|天气|海况|船班|停航|涨潮|备选|备用日|延误",
    "opening_hours_unverified": r"闭馆|开放时间|入馆|停运|运营时间|场次|核对",
    "poi_type_repeated": r"重复|审美",
    "daytime_idle": r"空置|大段空|白天.{0,6}空",
    "walk_too_much": r"步行量|走不动|体力",
    "return_anchor_missing": r"返程.{0,8}(时间|没写|锚点)|误车|赶不上.{0,4}车|高铁会赶",
    "hotel_change_baggage": r"换酒店|带行李|行李寄存",
    "commercial_content": r"推广|软文|广告|店名忽略",
    "meal_not_planned": r"午餐|餐食|没写.{0,4}吃",
    "advance_booking_missing": r"预约|抢票|网上购票|二维码",
}

#: 人工"合理评判"开头 → 是否整体合理
_VERDICT_LEVEL = (
    ("较合理", "mostly_ok"),
    ("整体较合理", "mostly_ok"),
    ("部分合理", "partly_ok"),
    ("合理", "ok"),
)


def _split_daily(text: str) -> list[str]:
    """把「D1：…；D2：…」拆成 list。"""
    src = (text or "").strip()
    if not src:
        return []
    parts = re.split(r"(?=D\d+[：:])", src)
    return [p.strip() for p in parts if p.strip()]


def _tags(text: str) -> list[str]:
    return [label for label, pat in ISSUE_PATTERNS.items() if re.search(pat, text or "")]


def _verdict_level(text: str) -> str:
    src = (text or "").strip()
    for prefix, level in _VERDICT_LEVEL:
        if src.startswith(prefix):
            return level
    return "unknown"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    wb = load_workbook(SRC, data_only=True)
    ws = wb[wb.sheetnames[0]]
    header = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
    col = {h: i + 1 for i, h in enumerate(header)}

    records: list[dict] = []
    for r in range(2, ws.max_row + 1):
        def get(name: str):
            return ws.cell(row=r, column=col[name]).value

        issues_text = str(get("不合理批判理由及建议") or "").strip()
        pois_raw = str(get("核心点位") or "")
        pois = [p.strip() for p in re.split(r"[、,，]", pois_raw) if p.strip()]
        rec = {
            "id": str(get("编号") or "").strip(),
            "platform": str(get("平台") or "").strip(),
            "title": str(get("标题") or "").strip(),
            "author": str(get("作者/账号") or "").strip(),
            "published_at": str(get("发布时间") or "").strip(),
            "url": str(get("链接") or "").strip(),
            "city": str(get("城市/区域") or "").strip(),
            "days_label": str(get("天数") or "").strip(),
            "daily_plan": _split_daily(str(get("逐日行程") or "")),
            "core_pois": pois,
            "reference_scene": str(get("适合参考的场景") or "").strip(),
            "verify_note": str(get("核验备注") or "").strip(),
            "human_verdict": str(get("合理评判") or "").strip(),
            "human_verdict_level": _verdict_level(str(get("合理评判") or "")),
            "human_issues": issues_text,
            "issue_tags": _tags(issues_text),
        }
        records.append(rec)

    out = OUT_DIR / "external_trips_v1.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    tag_counter: Counter = Counter()
    for rec in records:
        tag_counter.update(rec["issue_tags"])
    city_counter: Counter = Counter(rec["city"].split("+")[0].split("（")[0]
                                    for rec in records)
    level_counter: Counter = Counter(rec["human_verdict_level"] for rec in records)

    stats = {
        "source": SRC.name,
        "total": len(records),
        "by_city": dict(city_counter),
        "by_verdict_level": dict(level_counter),
        "issue_tag_counts": dict(tag_counter),
        "issues_total_mentions": sum(tag_counter.values()),
        "records_with_issues": sum(1 for r in records if r["issue_tags"]),
    }
    (OUT_DIR / "external_trips_stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"已写出 {out}（{len(records)} 条）")
    print(f"城市分布: {dict(city_counter)}")
    print(f"人工判定: {dict(level_counter)}")
    print(f"问题标签分布（共 {sum(tag_counter.values())} 处）:")
    for tag, n in tag_counter.most_common():
        print(f"  {tag:<26} {n}")


if __name__ == "__main__":
    main()
