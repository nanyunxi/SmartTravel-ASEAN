"""真实口语检索评测集：不按模板、不提全名、模拟真实游客提问。

为什么要这一套（与 `v2` 模板集的区别）
--------------------------------------
`seed_rag_eval_cases.py` 的 39 条是「景点全名 + 问法模板」生成，与索引里的
锚点字面高度重合，**本质是近似字符串匹配**，测出 100% 不代表真实可用。

本套的设计原则：
1. **不提景点全名**——用「那个玻璃栈道」「坐竹筏」这类指代；
2. **口语化**——「老人能坐吗」而不是「限乘人群有哪些」；
3. **四语覆盖**——中/英/越/泰各若干，用真实游客会说的表达；
4. **含反例**——库里没有的事实（如「西街门票多少」），期望返回空/低分，
   这是「无出处不输出」的正面测试。

判定口径
--------
- `expect_hit`: 期望命中的 fact_id 列表（任一命中即算对）
- `expect_empty`: True 表示**期望检索不到**（反例），命中反而算错

用法：
    python scripts/seed_realistic_eval.py --dry-run
    python scripts/seed_realistic_eval.py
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
from app.models import EvalCase, FactRecord  # noqa: E402

#: 口语用例：(locale, query, expect_fact_ids, difficulty, note)
#: difficulty: colloquial=口语 / indirect=指代 / cross=跨语言 / negative=反例
CASES: list[tuple[str, str, list[int], str, str]] = [
    # ---------- 中文口语 ----------
    ("zh-CN", "老人能坐竹筏吗", [456, 458], "colloquial", "不提名，问限乘"),
    ("zh-CN", "带小孩去坐竹筏安全吗", [456, 457], "colloquial", "儿童+安全"),
    ("zh-CN", "那个玻璃栈道要穿什么鞋", [459], "indirect", "指代「那个玻璃栈道」"),
    ("zh-CN", "恐高能上玻璃栈道吗", [459], "colloquial", "恐高"),
    ("zh-CN", "下雨天还能漂流吗", [468, 457], "colloquial", "天气+漂流"),
    ("zh-CN", "梯田那边路好走吗", [463], "indirect", "指代梯田"),
    ("zh-CN", "去少数民族村寨要注意什么", [464], "colloquial", "习俗禁忌"),
    ("zh-CN", "看日出要几点出发", [465], "colloquial", "不提名，问日出"),
    ("zh-CN", "坐船游江要穿救生衣吗", [466, 457], "colloquial", "游船安全"),
    ("zh-CN", "海边游泳危险吗", [470], "indirect", "指代海边"),
    ("zh-CN", "上岛要提前买船票吗", [471], "colloquial", "涠洲岛乘船"),
    ("zh-CN", "边境那边要注意什么", [472], "indirect", "指代边境"),
    ("zh-CN", "古镇石板路好走吗", [473], "indirect", "指代古镇"),
    ("zh-CN", "峡谷里台阶陡吗", [474], "indirect", "指代峡谷"),
    ("zh-CN", "溶洞里冷吗", [462], "colloquial", "溶洞温度"),
    ("zh-CN", "西街打车方便吗", [460], "colloquial", "打车"),
    ("zh-CN", "演出能拍照吗", [467], "colloquial", "演出拍照"),

    # ---------- 英文口语 ----------
    ("en", "can elderly people ride the bamboo raft", [456, 458], "colloquial", "老人+竹筏"),
    ("en", "is it safe for kids on the raft", [456, 457], "colloquial", "儿童安全"),
    ("en", "do I need shoe covers for the glass walkway", [459], "colloquial", "鞋套"),
    ("en", "can we still go rafting when it rains", [468, 457], "colloquial", "雨天漂流"),
    ("en", "what should I wear to the rice terraces", [463], "colloquial", "梯田着装"),
    ("en", "any taboos in the minority villages", [464], "colloquial", "村寨禁忌"),
    ("en", "what time should we leave for sunrise", [465], "colloquial", "日出时间"),
    ("en", "is swimming at the beach dangerous", [470], "colloquial", "海边游泳"),
    ("en", "do we need to book ferry tickets in advance", [471], "colloquial", "船票"),
    ("en", "what do I need for the border area", [472], "colloquial", "边境"),
    ("en", "is the cave cold inside", [462], "colloquial", "溶洞温度"),

    # ---------- 越南语口语 ----------
    ("vi-VN", "người già có đi bè được không", [456, 458], "cross", "老人+竹筏"),
    ("vi-VN", "trẻ em đi bè có an toàn không", [456, 457], "cross", "儿童安全"),
    ("vi-VN", "đi bè khi trời mưa được không", [468, 457], "cross", "雨天漂流"),
    ("vi-VN", "cần mang gì khi leo ruộng bậc thang", [463], "cross", "梯田着装"),
    ("vi-VN", "có điều cấm kỵ gì ở làng dân tộc không", [464], "cross", "村寨禁忌"),
    ("vi-VN", "mấy giờ xuất phát để ngắm bình minh", [465], "cross", "日出"),
    ("vi-VN", "tắm biển có nguy hiểm không", [470], "cross", "海边游泳"),
    ("vi-VN", "có cần đặt vé tàu trước không", [471], "cross", "船票"),
    ("vi-VN", "trong hang có lạnh không", [462], "cross", "溶洞温度"),

    # ---------- 泰语口语 ----------
    ("th-TH", "คนแก่ขึ้นแพได้ไหม", [456, 458], "cross", "老人+竹筏"),
    ("th-TH", "เด็กขึ้นแพปลอดภัยไหม", [456, 457], "cross", "儿童安全"),
    ("th-TH", "ฝนตกยังล่องแพได้ไหม", [468, 457], "cross", "雨天漂流"),
    ("th-TH", "ไปนาขั้นบันไดต้องเตรียมอะไร", [463], "cross", "梯田着装"),
    ("th-TH", "หมู่บ้านชนกลุ่มน้อยมีข้อห้ามอะไร", [464], "cross", "村寨禁忌"),
    ("th-TH", "ออกไปดูพระอาทิตย์ขึ้นกี่โมง", [465], "cross", "日出"),
    ("th-TH", "ว่ายน้ำทะเลอันตรายไหม", [470], "cross", "海边游泳"),
    ("th-TH", "ต้องจองตั๋วเรือล่วงหน้าไหม", [471], "cross", "船票"),
    ("th-TH", "ในถ้ำหนาวไหม", [462], "cross", "溶洞温度"),

    # ---------- 反例：库里没有的事实，期望检索不到 ----------
    ("zh-CN", "西街门票多少钱", [], "negative", "西街无 ticket 事实"),
    ("zh-CN", "遇龙河停车场收费吗", [], "negative", "无停车事实"),
    ("en", "how much is the ticket for West Street", [], "negative", "西街无票价"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    s = Session(get_engine())
    try:
        # 校验 expect_fact_ids 都存在
        valid_ids = {r.id for r in s.query(FactRecord.id).all()}
        bad = [(q, ids) for _, q, ids, _, _ in CASES
               if ids and not set(ids) <= valid_ids]
        if bad:
            print(f"[错误] 以下用例引用了不存在的事实：{bad}")
            return 1

        if not args.dry_run:
            old = s.query(EvalCase).filter(EvalCase.dataset_version == "v3-real").all()
            for c in old:
                s.delete(c)
            s.flush()

        from collections import Counter
        stat = Counter()
        for i, (loc, q, ids, diff, note) in enumerate(CASES, start=1):
            stat[loc] += 1
            if not args.dry_run:
                s.add(EvalCase(
                    case_no=2000 + i,
                    category=("反例" if diff == "negative" else "口语检索")[:10],
                    kind=("negative" if diff == "negative" else "realistic")[:15],
                    prompt_zh=q[:2000],
                    required_fact_ids=ids or None,
                    notes=json.dumps({
                        "locale": loc, "query": q,
                        "expect_fact_ids": ids,
                        "expect_empty": diff == "negative",
                        "difficulty": diff, "note": note,
                        "seed": "realistic_v3",
                    }, ensure_ascii=False)[:4000],
                    dataset_version="v3-real",
                ))
        if not args.dry_run:
            s.commit()
        tag = "[dry-run] " if args.dry_run else ""
        print(f"{tag}写入 {len(CASES)} 条真实口语用例")
        print(f"  语种分布：{dict(stat)}")
        print(f"  其中反例：{sum(1 for c in CASES if c[3] == 'negative')} 条")
        return 0
    finally:
        s.close()


if __name__ == "__main__":
    raise SystemExit(main())
