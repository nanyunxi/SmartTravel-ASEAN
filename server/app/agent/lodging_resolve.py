"""住宿意图判定：用户指定了酒店 vs 还没定。

为什么要单独一层
----------------
住宿当前是「6 个封闭区域」的枚举（决策 A：只做区域级建议）。用户说
「定了象山酒店」「象山」时，任何一个枚举都对不上 → 抽取为空 → 同一句
「想住在哪个区域」原样再问一遍 → 用户体感是「它听不懂我说话」（实测）。

这里把「用户到底在说什么」拆干净：
- `named`：他说出了一家具体的酒店/民宿 → **以用户为准**，去查坐标；
- `undecided`：他说「还没定 / 你推荐」→ 按目的地推荐一个区域；
- `None`：没有任何住宿信号（这句话不是在答住宿）。

纯文本判定，不碰网络（坐标查询在 `services/lodging.py:locate`），方便单测。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

#: 住宿类场所后缀（中文口语几乎都以这些结尾）
HOTEL_SUFFIX = r"(?:酒店|宾馆|民宿|客栈|饭店|度假村|公寓|青旅)"

#: 住处信号：出现这些词才认为这句话在说住宿
LODGING_HINT = re.compile(r"住|酒店|宾馆|民宿|客栈|落脚|过夜|入住|订房|定了|订了")

#: 「定了象山酒店」「住西街的民宿」「入住悦榕庄」
_NAMED = re.compile(
    rf"(?:定了|订了|选择|选择了|就住|住在|住|入住)\s*"
    rf"([\u4e00-\u9fa5A-Za-z0-9·\-（）()]{{1,24}}?{HOTEL_SUFFIX})"
    rf"|([\u4e00-\u9fa5A-Za-z0-9·\-（）()]{{2,24}}?{HOTEL_SUFFIX})"
)

#: 「还没定」「你推荐」「随便」「都行」——用户把选择权交给系统
_UNDECIDED = re.compile(
    r"还没定|没定|还没订|没订|不确定|没想好|不知道住哪|随便|你推荐|推荐一下|"
    r"你看着|听你的|都可以|都行|无所谓|看你的"
)

#: 用户明确说「不限 / 不用管住宿」
ANY_AREA = re.compile(r"不限|不指定|不用管|不需要|跳过")

#: 明显的「出发」句：此时本文不是在说住宿（防「从桂林出发去阳朔」被当成住宿区域）
_ORIGIN_HINT = re.compile(r"从.{1,8}(?:出发|启程|走)")

#: 判断「整句是不是一个区域名」时要剥掉的前缀（「住在阳朔」→「阳朔」）
_AREA_STRIP = re.compile(r"^(?:我)?(?:就|想|打算|准备|已经|已)?(?:住在|住到|住|定在|订在|在)?\s*")

#: 区县名 → 项目支持的住宿区域（与 `slot_policy.LODGING_AREAS` 同口径）
_DISTRICT_TO_AREA: dict[str, str] = {
    "阳朔县": "阳朔县", "阳朔": "阳朔县",
    "兴坪镇": "兴坪镇", "兴坪": "兴坪镇",
    "遇龙河": "遇龙河",
    "秀峰区": "桂林市区", "象山区": "桂林市区", "七星区": "桂林市区",
    "叠彩区": "桂林市区", "雁山区": "桂林市区", "临桂区": "桂林市区",
    "桂林市": "桂林市区", "桂林": "桂林市区",
    "南宁市": "南宁市区", "南宁": "南宁市区",
    "北海市": "北海市区", "北海": "北海市区",
}


@dataclass(frozen=True)
class LodgingIntent:
    """这句话在住宿上的意图。

    kind:
    - `named`      用户说了一家具体酒店/民宿（以用户为准）
    - `area`       用户说了一个能对上区域的写法（「象山」「阳朔」「桂林市区」）
    - `undecided`  还没定 / 你推荐 → 按目的地给建议
    - `any`        不限 / 不用管
    - `unknown`    明显在说住宿，但认不出具体是哪 → 由调用方追问（摊开可选项）
    """

    kind: str           # named | area | undecided | any | unknown
    name: str = ""      # named 时的场所名（用户原话片段）
    area: str = ""      # area 时归一后的住宿区域


def classify(text: str, pending: str | None = None) -> LodgingIntent | None:
    """判定住宿意图；没有住宿信号返回 None。

    `pending` 是当前正在追问的槽位：当它等于 `lodging_area` 时，
    「还没定」「象山」这种脱离上下文看不出来的回答，才敢按住宿理解。
    """
    t = (text or "").strip()
    if not t:
        return None

    if ANY_AREA.search(t):
        return LodgingIntent("any")

    m = _NAMED.search(t)
    if m:
        name = (m.group(1) or m.group(2) or "").strip()
        if name:
            return LodgingIntent("named", name)

    if _ORIGIN_HINT.search(t):
        return None

    # **先看语境再看内容**：没有住宿语境（没提住宿、也没正在问住宿）时，
    # 「象山」就是一个地名，不该被当成住宿回答（实测：它把用户定的酒店起点覆盖了）。
    hint = bool(LODGING_HINT.search(t)) or pending == "lodging_area"
    if not hint:
        return None

    if _UNDECIDED.search(t):
        return LodgingIntent("undecided")

    # 整句就是一个区域名/区县名（「象山」「住在阳朔」「桂林市区」）
    area = _area_of_phrase(t)
    if area:
        return LodgingIntent("area", area=area)
    return LodgingIntent("unknown")


def _area_of_phrase(t: str) -> str | None:
    """整句是否就是一个住宿区域（剥掉「住在」这类前缀后按区县名匹配）。"""
    body = _AREA_STRIP.sub("", t).strip()
    if not body or len(body) > 8:
        return None
    for cand in (body, body + "区", body + "县", body + "市"):
        hit = area_of_district(cand)
        if hit:
            return hit
    return None


def area_of_district(district: str, city: str | None = None) -> str | None:
    """区县/市名 → 项目支持的住宿区域；对不上返回 None（不猜）。"""
    d = (district or "").strip()
    if d in _DISTRICT_TO_AREA:
        return _DISTRICT_TO_AREA[d]
    for key, area in _DISTRICT_TO_AREA.items():
        if key and d.startswith(key):
            return area
    if city:
        c = city.strip()
        if c in _DISTRICT_TO_AREA:
            return _DISTRICT_TO_AREA[c]
        for key, area in _DISTRICT_TO_AREA.items():
            if key and c.startswith(key):
                return area
    return None


def area_of_place(name: str) -> str | None:
    """从「象山酒店」这类场所名推断所属住宿区域（逐级截断，命中即返回）。

    为什么需要：用户说的酒店名往往含区县前缀（「象山…」→ 象山区 → 桂林市区），
    这正是把「封闭枚举」和「用户原话」接起来的那座桥。
    """
    base = (name or "").strip()
    if not base:
        return None
    for i in range(len(base), 1, -1):
        prefix = base[:i]
        for cand in (prefix, prefix + "区", prefix + "县", prefix + "市"):
            hit = area_of_district(cand)
            if hit:
                return hit
    return None
