"""通用地名/店名词表：把「中文类型词 + 拼音专名」转成英/越/泰译名。

适用范围（**只用于名称，不用于描述文本**）
----------------------------------------
- 景区名：`广西壮族自治区南宁市宾阳县古辣稻花香里旅游区`
  → `Gula Daohuaxiangli Tourist Area`（英文）/ 越南语/泰语同理
- 餐厅名：`大师傅金奖啤酒鱼(优享店)` → `Master Gold Award Beer Fish (Youxiang Branch)`

为什么不能整体机翻
------------------
机翻会把专名也"翻译"掉（`遇龙河` → `Sông Yulong` 用拼音，而当地人说 `Sông Ngọc Long`），
且同一专名多次翻译结果不稳定。**专名必须用拼音音译，类型词才翻译**——这是
中国地名英译的国家标准做法（GB/T 30240），越/泰语处理中国地名的通行做法亦然。

设计取舍
--------
- 专名（人名/地名主体）走**拼音**，保证跨语种一致（`Gula` 在 en/vi/th 里都是 `Gula`）；
- 类型词（旅游区/景区/餐厅/米粉店…）按语种翻译；
- 行政区前缀（广西壮族自治区XX市XX县）**整体去掉**，只留核心景点名——
  用户说「古辣稻花香里」不会说全称，索引里带前缀反而稀释语义；
- 查不到类型词时退化为纯拼音（不猜类型）。

已知局限
--------
拼音音译对英语用户可读性一般（`Daohuaxiangli`），但**优于机翻的错译**，
且与官方中文名的对应关系可逆。后续有官方译名时以官方表为准（`official_names.py`）。
"""
from __future__ import annotations

import re

from pypinyin import Style, lazy_pinyin

#: 行政区前缀（整体剥离，不参与音译）。按长度降序匹配。
_ADMIN_PREFIXES = (
    "广西壮族自治区", "广西壮族自治区", "广西",
)
_ADMIN_RE = re.compile(
    r"^(?:广西壮族自治区|广西)?"
    r"(?:[\u4e00-\u9fff]{2,8}(?:市|自治州))?"
    r"(?:[\u4e00-\u9fff]{2,10}(?:自治县|县|区|市))?"
)

#: 景区类型词 -> 三语。**按长度降序匹配**，避免「旅游区」被「区」先吃掉。
SCENIC_TYPES: dict[str, dict[str, str]] = {
    "旅游度假区": {"en": "Tourist Resort", "vi": "Khu nghỉ dưỡng du lịch", "th": "เขตพักผ่อนท่องเที่ยว"},
    "生态旅游区": {"en": "Ecotourism Area", "vi": "Khu du lịch sinh thái", "th": "เขตท่องเที่ยวเชิงนิเวศ"},
    "国家森林公园": {"en": "National Forest Park", "vi": "Vườn quốc gia", "th": "อุทยานแห่งชาติ"},
    "森林公园": {"en": "Forest Park", "vi": "Vườn rừng", "th": "สวนป่า"},
    "主题乐园": {"en": "Theme Park", "vi": "Công viên chủ đề", "th": "สวนสนุกธีม"},
    "旅游景区": {"en": "Tourist Area", "vi": "Khu du lịch", "th": "เขตท่องเที่ยว"},
    "旅游区": {"en": "Tourist Area", "vi": "Khu du lịch", "th": "เขตท่องเที่ยว"},
    "度假区": {"en": "Resort", "vi": "Khu nghỉ dưỡng", "th": "เขตพักผ่อน"},
    "风景区": {"en": "Scenic Area", "vi": "Khu danh thắng", "th": "พื้นที่ท่องเที่ยว"},
    "景区": {"en": "Scenic Area", "vi": "Khu danh thắng", "th": "พื้นที่ท่องเที่ยว"},
    "古镇": {"en": "Ancient Town", "vi": "Phố cổ", "th": "เมืองโบราณ"},
    "古城": {"en": "Ancient City", "vi": "Cố thành", "th": "เมืองโบราณ"},
    "古村": {"en": "Ancient Village", "vi": "Làng cổ", "th": "หมู่บ้านโบราณ"},
    "博物馆": {"en": "Museum", "vi": "Bảo tàng", "th": "พิพิธภัณฑ์"},
    "纪念馆": {"en": "Memorial Hall", "vi": "Nhà tưởng niệm", "th": "อนุสรณ์สถาน"},
    "纪念园": {"en": "Memorial Park", "vi": "Vườn tưởng niệm", "th": "สวนอนุสรณ์"},
    "文化园": {"en": "Cultural Park", "vi": "Công viên văn hóa", "th": "สวนวัฒนธรรม"},
    "生态园": {"en": "Ecological Park", "vi": "Công viên sinh thái", "th": "สวนนิเวศ"},
    "公园": {"en": "Park", "vi": "Công viên", "th": "สวนสาธารณะ"},
    "溶洞": {"en": "Karst Cave", "vi": "Hang karst", "th": "ถ้ำคาร์สต์"},
    "天坑": {"en": "Karst Tiankeng", "vi": "Hố sụt karst", "th": "หลุมยุบคาร์สต์"},
    "瀑布": {"en": "Waterfall", "vi": "Thác nước", "th": "น้ำตก"},
    "温泉": {"en": "Hot Spring", "vi": "Suối nước nóng", "th": "บ่อน้ำร้อน"},
    "梯田": {"en": "Rice Terraces", "vi": "Ruộng bậc thang", "th": "นาขั้นบันได"},
    "峡谷": {"en": "Canyon", "vi": "Hẻm núi", "th": "หุบเขา"},
    "漂流": {"en": "Rafting", "vi": "Đi bè", "th": "ล่องแพ"},
    "茶园": {"en": "Tea Garden", "vi": "Vườn chè", "th": "สวนชา"},
    "庄园": {"en": "Manor", "vi": "Trang viên", "th": "คฤหาสน์"},
    "山庄": {"en": "Mountain Villa", "vi": "Biệt thự núi", "th": "วิลล่าภูเขา"},
    "长廊": {"en": "Corridor", "vi": "Hành lang", "th": "ทางเดินยาว"},
    "乐园": {"en": "Amusement Park", "vi": "Công viên giải trí", "th": "สวนสนุก"},
    "洞": {"en": "Cave", "vi": "Hang", "th": "ถ้ำ"},
    "湖": {"en": "Lake", "vi": "Hồ", "th": "ทะเลสาบ"},
    "山": {"en": "Mountain", "vi": "Núi", "th": "ภูเขา"},
    "河": {"en": "River", "vi": "Sông", "th": "แม่น้ำ"},
    "江": {"en": "River", "vi": "Sông", "th": "แม่น้ำ"},
    "岛": {"en": "Island", "vi": "Đảo", "th": "เกาะ"},
    "湾": {"en": "Bay", "vi": "Vịnh", "th": "อ่าว"},
    "寺": {"en": "Temple", "vi": "Chùa", "th": "วัด"},
    "庙": {"en": "Temple", "vi": "Đền", "th": "ศาลเจ้า"},
    "塔": {"en": "Pagoda", "vi": "Tháp", "th": "เจดีย์"},
    "桥": {"en": "Bridge", "vi": "Cầu", "th": "สะพาน"},
    "园": {"en": "Garden", "vi": "Vườn", "th": "สวน"},
}

#: 餐厅类型词 -> 三语。
FOOD_TYPES: dict[str, dict[str, str]] = {
    "米粉店": {"en": "Rice Noodle Shop", "vi": "Quán bún gạo", "th": "ร้านก๋วยเตี๋ยวข้าว"},
    "米粉": {"en": "Rice Noodle", "vi": "Bún gạo", "th": "ก๋วยเตี๋ยวข้าว"},
    "啤酒鱼": {"en": "Beer Fish", "vi": "Cá bia", "th": "ปลาเบียร์"},
    "农家菜": {"en": "Farmhouse Dishes", "vi": "Món nông gia", "th": "อาหารชาวนา"},
    "家常菜": {"en": "Home-style Dishes", "vi": "Món nhà làm", "th": "อาหารบ้านๆ"},
    "餐厅": {"en": "Restaurant", "vi": "Nhà hàng", "th": "ร้านอาหาร"},
    "餐吧": {"en": "Restaurant & Bar", "vi": "Nhà hàng & Bar", "th": "ร้านอาหารและบาร์"},
    "饭店": {"en": "Restaurant", "vi": "Nhà hàng", "th": "ร้านอาหาร"},
    "酒楼": {"en": "Restaurant", "vi": "Tửu lâu", "th": "ภัตตาคาร"},
    "小吃": {"en": "Snacks", "vi": "Đồ ăn vặt", "th": "ของว่าง"},
    "咖啡": {"en": "Cafe", "vi": "Quán cà phê", "th": "คาเฟ่"},
    "茶餐厅": {"en": "Cha Chaan Teng", "vi": "Quán trà", "th": "ร้านชา"},
}

#: 门店分店后缀 -> 三语。
BRANCH_WORDS: dict[str, dict[str, str]] = {
    "总店": {"en": "Main Branch", "vi": "Chi nhánh chính", "th": "สาขาหลัก"},
    "分店": {"en": "Branch", "vi": "Chi nhánh", "th": "สาขา"},
    "旗舰店": {"en": "Flagship Store", "vi": "Cửa hàng flagship", "th": "สาขาใหญ่"},
    "优享店": {"en": "Youxiang Branch", "vi": "Chi nhánh Youxiang", "th": "สาขา Youxiang"},
    "壹号店": {"en": "No.1 Branch", "vi": "Chi nhánh số 1", "th": "สาขาหมายเลข 1"},
}


def _strip_admin(name: str) -> str:
    """去掉行政区前缀，只留核心名。

    为什么要剥离：用户说「古辣稻花香里」不会说「广西壮族自治区南宁市宾阳县古辣
    稻花香里」；索引里带全称前缀会稀释语义、且让不同景点共享大量相同 token。

    逐段剥：广西壮族自治区 → XX市 → XX县/区/市。剥到不足以继续为止。
    """
    n = (name or "").strip()
    # 省级
    for p in ("广西壮族自治区", "广西"):
        if n.startswith(p) and len(n) > len(p) + 2:
            n = n[len(p):]
            break
    # 市级 / 县级 / 区级：最多剥两段
    for _ in range(2):
        m = re.match(r"^[\u4e00-\u9fff]{2,10}?(?:自治县|自治州|县|区|市)", n)
        if not m:
            break
        rest = n[m.end():]
        # 剥完至少还剩 2 字才剥（否则「XX市」本身就是名字）
        if len(rest) < 2:
            break
        n = rest
    return n.strip() or (name or "").strip()


def _pinyin(text: str) -> str:
    """中文 -> 拼音（首字母大写、音节连写）。

    连写而非驼峰：`Guladaohuaxiangli` 而不是 `GuLaDaoHuaXiangLi`——
    后者把每个音节首字母大写，看起来像多个词，实际是一个专名。
    这是 GB/T 30240 对中国地名罗马化的要求（专名连写）。
    """
    if not text:
        return ""
    parts = lazy_pinyin(text, style=Style.NORMAL, errors="default")
    buf: list[str] = []
    cap_next = True
    for p in parts:
        if not p:
            continue
        if re.fullmatch(r"[a-zA-Z]+", p):
            buf.append(p.capitalize() if cap_next else p.lower())
            cap_next = False
        else:
            # 数字/符号：原样保留，且下一个音节重新大写
            buf.append(p)
            cap_next = True
    return "".join(buf)


def _split_type(name: str, types: dict[str, dict[str, str]]) -> tuple[str, dict[str, str] | None]:
    """把名字拆成 (专名, 类型词条目)。类型词按长度降序匹配末尾。

    要处理**复合后缀**，但顺序有讲究：
    - `后龙山森林公园景区` → 专名 `后龙山` + 类型 `森林公园` + `景区`
      → `Houlongshan Forest Park Scenic Area` ✅
    - `水源洞景区` → 专名 `水源` + 类型 `洞` + `景区`
      → 越南语会拼成 `Hang Khu danh thắng Shuiyuan`（**重复且语序乱**）❌

    区别在于：`洞`/`山`/`湖` 这类**单字地貌词**是专名的一部分（水源洞=地名），
    不是独立的类型词。只有**多字类型词**（森林公园/旅游区/古镇…）才拆。

    所以规则改为：**只拆多字类型词（≥2 字），单字地貌词并入专名**。
    """
    n = (name or "").strip()
    found: list[dict[str, str]] = []
    for _ in range(2):
        hit = None
        for word in sorted(types, key=len, reverse=True):
            # 单字类型词（山/河/湖/洞/寺…）不拆：它们通常是地名本体的一部分
            if len(word) < 2:
                continue
            if n.endswith(word) and len(n) > len(word):
                hit = (word, types[word])
                break
        if hit is None:
            break
        word, entry = hit
        found.insert(0, entry)
        n = n[: -len(word)]
    if not found:
        return (name or "").strip(), None
    # 复合类型词的语序：
    # - 英文：修饰在前、核心在后（Forest Park Scenic Area）
    # - 越南语/泰语：**核心词在前**，修饰在后（Khu danh thắng Vườn rừng）。
    #   越南语「Khu danh thắng」（景区）是中心词，「Vườn rừng」（森林公园）是定语，
    #   定语后置才自然；照英文顺序拼会得到「Vườn rừng Khu danh thắng」这种别扭说法。
    merged = {
        "en": " ".join(e["en"] for e in found),
        "vi": " ".join(reversed([e["vi"] for e in found])),
        "th": " ".join(reversed([e["th"] for e in found])),
    }
    return n, merged


def translate_scenic(name_zh: str) -> dict[str, str] | None:
    """景区名 -> {en, vi, th}。无法处理时返回 None（不猜）。"""
    core = _strip_admin(name_zh)
    if not core:
        return None
    proper, typ = _split_type(core, SCENIC_TYPES)
    py = _pinyin(proper or core)
    if not py:
        return None
    if typ is None:
        # 没有可识别的类型词：纯音译（不猜类型）
        return {"en": py, "vi": py, "th": py}
    return {
        "en": f"{py} {typ['en']}".strip(),
        "vi": f"{typ['vi']} {py}".strip(),
        "th": f"{typ['th']} {py}".strip(),
    }


def _split_branch(name: str) -> tuple[str, str | None]:
    """拆出括号里的分店名。"""
    m = re.search(r"[（(]([^）)]+)[）)]\s*$", name or "")
    if m:
        return (name[: m.start()].strip(), m.group(1).strip())
    return ((name or "").strip(), None)


def translate_food(name_zh: str) -> dict[str, str] | None:
    """餐厅名 -> {en, vi, th}。

    餐厅名多为「品牌 + 类型词 + (分店)」，如「大师傅金奖啤酒鱼(优享店)」。
    品牌走拼音、类型词翻译、分店名走拼音。

    分店词的两种写法都要处理：
    - 括号内：`大师傅金奖啤酒鱼(优享店)`
    - 末尾直接跟：`61号餐吧总店`、`XX米粉店(铁西店)`
    """
    base, branch = _split_branch(name_zh)
    if not base:
        return None

    # 分店词在末尾（无括号）：先剥离，再识别类型词
    tail_branch: str | None = None
    if not branch:
        for w in sorted(BRANCH_WORDS, key=len, reverse=True):
            if base.endswith(w) and len(base) > len(w):
                tail_branch = w
                base = base[: -len(w)]
                break

    proper, typ = _split_type(base, FOOD_TYPES)
    py = _pinyin(proper or base)
    if not py:
        return None

    branch_word = branch or tail_branch
    out: dict[str, str] = {}
    for loc in ("en", "vi", "th"):
        t = typ[loc] if typ else ""
        if loc == "en":
            s = f"{py} {t}".strip() if t else py
            if branch_word:
                b = BRANCH_WORDS.get(branch_word, {}).get("en") or _pinyin(branch_word)
                s = f"{s} ({b})"
        else:
            s = f"{t} {py}".strip() if t else py
            if branch_word:
                b = BRANCH_WORDS.get(branch_word, {}).get(loc) or _pinyin(branch_word)
                s = f"{s} ({b})"
        out[loc] = s
    return out
