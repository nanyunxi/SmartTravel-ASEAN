"""一次性脚本：从 `web/src/data/scenic/*.json` 生成 `app/agent/place_aliases.py`。

为什么要生成而不是运行时读 JSON
--------------------------------
1. 前端数据不该进后端运行时：部署镜像里没有 `web/` 目录，运行时读会直接崩；
2. 别名表要能进代码评审（diff 可见、可回滚），不是启动时算出来的隐式状态；
3. 运行时不允许多余 I/O，词表必须是常量。

口径
----
- 只取 `level in ('5A','4A')` 的景区，每城最多 `PER_CITY_CAP` 条；
- 从景区全名里剥掉省 / 市 / 县区前缀与通用后缀，再按 `·-－、/` 切段，
  得到用户口语里真正会说的短名（「独秀峰」「漓江」「银子岩」「涠洲岛」）；
- 同一个短名指向两个不同城市 → 直接丢弃（宁可认不出，也不要认错城市）；
- 与城市名 / 省名 / 纯通用词相同的丢弃。

用法（在 `server/` 下）：
    python -m scripts.build_place_aliases
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

#: 每城最多收录多少条景区（控制词表体积：别名进正则扫全文，越长越慢）
PER_CITY_CAP = 10

#: 输出路径
OUT = Path(__file__).resolve().parents[1] / "app" / "agent" / "place_aliases.py"

#: 景区全名 → 短名时要剥掉的通用后缀（长后缀优先）
_SUFFIXES = (
    "国家湿地公园", "湿地公园", "旅游度假区", "度假区", "生态旅游区", "文化旅游区",
    "风景名胜区", "名胜区", "旅游区", "风景区", "景区", "国家森林公园", "森林公园",
    "森林旅游区", "生态园", "博览园", "观光园", "纪念园", "文化园", "艺术园",
    "展览馆", "遗址公园", "遗址", "康养基地", "康养", "乐园", "小镇", "古镇",
    "古村", "古城", "园区", "度假村", "公园",
)

#: 后缀剥完还剩这些尾巴时继续剥（「青秀山风景名胜区」→「青秀山风景」→「青秀山」）
_TAIL = ("风景名胜", "风景", "旅游", "生态", "文化", "山地", "休闲",
         "国家地质", "国家矿山", "国家森林", "国家湿地", "国际", "水上",
         "儿童", "文旅", "文创")

#: 带这些词的短名是「泛称」而不是专名，不能当别名（「文化旅游艺术园」之类）
_GENERIC = ("规划", "文化", "生态", "旅游", "度假", "休闲", "康养", "博览", "展览",
            "服务", "游客", "中心", "广场", "公园", "遗址", "纪念", "小镇", "夜市",
            "商业街", "步行街")

#: 切段分隔符（「独秀峰-王城」「两江四湖·象山」「印象·1876」）
_SPLIT = re.compile(r"[·\-－—、/／《》「」()（）\s]+")

#: 纯行政区/通用词，不能当别名（会把「市中心」这类日常说法误判成某城市）
_STOP = frozenset({
    "广西", "广西壮族自治区", "老城", "古城", "新城", "市区", "中心", "广场",
    "公园", "古镇", "景区", "风光", "旅游", "度假", "湿地", "博物", "纪念",
    "文化", "乐园", "世界", "第一", "游客", "服务", "步行街", "商业街", "夜市",
    "自治县", "自治区", "中山", "印象", "红色", "书香", "科技馆",
})

#: 人工兜底：数据里没有、或剥不出短名，但用户口语里一定会说的。
#: 键是别名，值是 `pois.city` 口径的城市名。
_MANUAL: dict[str, str] = {
    "漓江": "桂林市",
    "象鼻山": "桂林市",
    "象山": "桂林市",
    "独秀峰": "桂林市",
    "西街": "桂林市",
    "阳朔": "桂林市",
    "遇龙河": "桂林市",
    "兴坪": "桂林市",
    "十里画廊": "桂林市",
    "龙脊梯田": "桂林市",
    "两江四湖": "桂林市",
    "涠洲岛": "北海市",
    "银滩": "北海市",
    "青秀山": "南宁市",
    "德天瀑布": "崇左市",
    "明仕田园": "崇左市",
    "巴马": "河池市",
    "程阳八寨": "柳州市",
    "三江": "柳州市",
}


def _strip_admin(raw: str, city: str, district: str) -> str:
    """剥掉省 / 市 / 县区前缀。

    **只剥带行政后缀的完整县区名**（「恭城瑶族自治县」「秀峰区」）。
    用简称（「青秀」）剥会误伤专名：`青秀区` + `青秀山风景名胜区`
    会被削成「山风景名胜区」（实测）。
    """
    for pref in ("广西壮族自治区", "广西"):
        if raw.startswith(pref):
            raw = raw[len(pref):]
            break
    for pref in (city, city[:2] if len(city) > 2 else city):
        if pref and raw.startswith(pref):
            raw = raw[len(pref):]
            break
    if district and raw.startswith(district) and len(raw) - len(district) >= 3:
        raw = raw[len(district):]
    return raw


def _trim(part: str) -> str:
    """反复剥通用后缀与尾部泛称词。"""
    cur = part
    changed = True
    while changed:
        changed = False
        for suf in _SUFFIXES:
            if cur.endswith(suf) and len(cur) - len(suf) >= 2:
                cur = cur[: -len(suf)]
                changed = True
                break
        if changed:
            continue
        for tail in _TAIL:
            if cur.endswith(tail) and len(cur) - len(tail) >= 2:
                cur = cur[: -len(tail)]
                changed = True
                break
    return cur


def _short_names(name: str, city: str, district: str) -> list[str]:
    raw = unicodedata.normalize("NFKC", name or "").strip()
    if not raw:
        return []
    raw = _strip_admin(raw, city, district)
    out: list[str] = []
    for part in _SPLIT.split(raw):
        part = part.strip()
        if not part:
            continue
        for cand in (_trim(part), part):
            c = cand.strip()
            if not (3 <= len(c) <= 6):
                continue
            if c in _STOP or any(g in c for g in _GENERIC):
                continue
            if c.isdigit():          # 「1876」这类纯数字不是地名
                continue
            if c.endswith(("景区", "度假区", "自治县")):
                continue
            if c not in out:
                out.append(c)
    return out


def build(root: Path) -> dict[str, str]:
    scenic_dir = root / "web" / "src" / "data" / "scenic"
    candidates: dict[str, set[str]] = defaultdict(set)
    cities = [p.stem for p in sorted(scenic_dir.glob("*.json")) if p.stem not in ("index", "quality-report")]

    for stem in cities:
        data = json.loads((scenic_dir / f"{stem}.json").read_text(encoding="utf-8"))
        items = [x for x in data if x.get("level") in ("5A", "4A")]
        # 5A 优先（用户更常说），其余保持原始顺序
        items.sort(key=lambda x: 0 if x.get("level") == "5A" else 1)
        picked = 0
        for x in items:
            if picked >= PER_CITY_CAP:
                break
            city = str(x.get("city") or "").strip()
            district = str(x.get("district") or "").strip()
            if not city:
                continue
            names = _short_names(str(x.get("name") or ""), city, district)
            if not names:
                continue
            picked += 1
            for n in names:
                candidates[n].add(city)

    alias: dict[str, str] = {}
    city_names = {c for c in cities}
    for name, city_set in candidates.items():
        if len(city_set) != 1:            # 跨城同名 → 丢弃，宁可不认
            continue
        city = next(iter(city_set))
        if name == city or name in city_names:
            continue
        alias[name] = city
    # 人工兜底覆盖生成结果（同一别名以人工为准）
    alias.update(_MANUAL)
    # 长名优先：扫描时先匹配长别名，避免「象山」抢掉「象鼻山」的位置
    return dict(sorted(alias.items(), key=lambda kv: (-len(kv[0]), kv[0])))


HEADER = '''"""景区别名 → 所属城市（`pois.city` 口径）。只放常量，运行时不读 JSON。

⚠️ 本文件由 `server/scripts/build_place_aliases.py` 从
`web/src/data/scenic/*.json`（各城 5A/4A 景区，每城 ≤10 条）静态生成，**请勿手改**。

为什么需要
----------
`trip_object_decision` 原先只认 14 个城市名与 6 个住宿区域，用户说
「去漓江」「住遇龙河」「涠洲岛」都被判成「不认识」→ 固定澄清 → 用户必须
按固定格式重说（实测问题 2）。这张表让景区级别的地名也能落到所属城市。

为什么不运行时读前端 JSON：部署镜像里没有 `web/` 目录，且别名表应进代码评审。
"""
from __future__ import annotations

#: 别名 → 城市名。按长度降序（长名优先匹配）。
PLACE_ALIASES: dict[str, str] = {
'''


def render(alias: dict[str, str]) -> str:
    lines = [f'    "{k}": "{v}",' for k, v in alias.items()]
    return HEADER + "\n".join(lines) + "\n}\n"


def main() -> None:
    root = Path(__file__).resolve().parents[2]
    alias = build(root)
    OUT.write_text(render(alias), encoding="utf-8")
    print(f"wrote {OUT} ({len(alias)} aliases)")


if __name__ == "__main__":
    main()
