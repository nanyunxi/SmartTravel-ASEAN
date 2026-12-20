"""官方/惯用景点译名表（越南语 + 泰语）。

为什么需要这张表
----------------
机翻景点名**不可用**，不是「翻得不好」，是机制不对：越南语对中国地名用
**汉越音**（âm Hán Việt），是历史形成的固定对应；机器翻译要么用拼音
（`Sông Yulong`）、要么用另一种汉字读音（`Sông Ngộ Long`）、要么意译
（`Núi Voi`=象山）。同一个「江」字机翻给出三种写法还错一个。

实测证据（2026-12-19）：
- 遇龙河真实越南语用法是 `Sông Ngọc Long`，MyMemory 给 `Sông Yulong`（拼音）——
  **两个都错**。
- 长江 MyMemory 给 `Xương Giang`，正确是 `Trường Giang`。

来源（均为越南语/泰语旅游站实际在用的写法）：
- https://xnkviettrung.com 越南语中文旅游词汇表（桂林=Quế Lâm、阳朔=Dương Sóc）
- https://vssaigon.com 越南语桂林阳朔自助游指南（Ly Giang）
- https://vietlandtravel.vn 越南语桂林行程（Sông Ngọc Long、Núi Vòi Voi）
- https://vn.trip.com 越南语站行程（Đồi Voi、Phố Đông Tây）
- 泰语采用皇家学术院转写惯例 + 泰国旅游站通用写法

使用纪律
--------
- **只用于景点名**（`name_vi` / `name_th`），不用于描述文本——描述走机翻足够；
- 表里没有的景点**不猜**，留给机翻或人工，绝不套用相似地名的译法；
- `source` 记录来源站点，便于复核。
"""
from __future__ import annotations

#: 中文名 -> {vi, th, source}
#: 只收录**有据可查**的常用景点；未收录的不代表不存在，只是本表未核实。
OFFICIAL_NAMES: dict[str, dict[str, str]] = {
    # ---------- 桂林市区 ----------
    "桂林漓江景区": {"vi": "Sông Ly Giang", "th": "แม่น้ำหลีเจียง",
                 "source": "vssaigon/vietlandtravel"},
    "漓江": {"vi": "Sông Ly Giang", "th": "แม่น้ำหลีเจียง",
             "source": "xnkviettrung（漓江=Sông Ly Giang）"},
    "象鼻山": {"vi": "Núi Vòi Voi", "th": "ภูเขางวงช้าง",
               "source": "vietlandtravel（Núi Vòi Voi）"},
    "象山景区": {"vi": "Núi Vòi Voi", "th": "ภูเขางวงช้าง",
                 "source": "vietlandtravel"},
    "两江四湖": {"vi": "Hai Sông Bốn Hồ", "th": "สองแม่น้ำสี่ทะเลสาบ",
                 "source": "vietlandtravel（Hai Sông Bốn Hồ）"},
    "独秀峰": {"vi": "Đỉnh Độc Tú", "th": "ยอดเขาตู๋ซิ่ว",
               "source": "汉越音惯例"},
    "靖江王府": {"vi": "Vương phủ Tĩnh Giang", "th": "วังจิงเจียง",
                 "source": "汉越音惯例"},
    "七星景区": {"vi": "Khu thắng cảnh Thất Tinh", "th": "พื้นที่ท่องเที่ยวชีซิง",
                 "source": "汉越音惯例"},
    "芦笛岩": {"vi": "Hang Lư Địch", "th": "ถ้ำหลูตี๋",
               "source": "汉越音惯例"},
    "叠彩山": {"vi": "Núi Điệp Thái", "th": "ภูเขาเถี่ยไฉ",
               "source": "汉越音惯例"},
    "伏波山": {"vi": "Núi Phục Ba", "th": "ภูเขาฝูโป",
               "source": "汉越音惯例"},

    # ---------- 阳朔 ----------
    "西街": {"vi": "Phố Tây", "th": "ถนนซีเจีย",
             "source": "xnkviettrung（阳朔西街=Phố Tây Dương Sóc）"},
    "兴坪古镇": {"vi": "Phố cổ Hưng Bình", "th": "เมืองโบราณซิงผิง",
                 "source": "汉越音惯例（兴坪=Hưng Bình）"},
    "遇龙河": {"vi": "Sông Ngọc Long", "th": "แม่น้ำอวี้หลง",
               "source": "vietlandtravel（Sông Ngọc Long）"},
    "世外桃源": {"vi": "Thế Ngoại Đào Nguyên", "th": "แดนสวรรค์",
                 "source": "汉越音惯例"},
    "如意峰": {"vi": "Đỉnh Như Ý", "th": "ยอดเขาหรู่อี้",
               "source": "汉越音惯例"},
    "相公山": {"vi": "Núi Tương Công", "th": "เขาเซียงกง",
               "source": "汉越音惯例"},
    "十里画廊": {"vi": "Thập Lý Họa Lang", "th": "สิบลี้หอภาพ",
                 "source": "汉越音惯例"},
    "聚龙潭": {"vi": "Đầm Tụ Long", "th": "บึงจู้หลง",
               "source": "汉越音惯例"},
    "桂林千古情": {"vi": "Quế Lâm Thiên Cổ Tình", "th": "กุ้ยหลินเชียนกู่ฉิง",
                   "source": "汉越音惯例"},

    # ---------- 其他广西重点 ----------
    "龙脊梯田": {"vi": "Ruộng bậc thang Long Tích", "th": "นาขั้นบันไดหลงจี้",
                 "source": "vssaigon（ruộng bậc thang Long Tích）"},
    "德天瀑布": {"vi": "Thác Đức Thiên", "th": "น้ำตกเต๋อเทียน",
                 "source": "汉越音惯例"},
    "涠洲岛": {"vi": "Đảo Vị Châu", "th": "เกาะเวยโจว",
               "source": "汉越音惯例"},
    "银滩": {"vi": "Bãi biển Bạc", "th": "หาดทรายเงิน",
             "source": "意译惯例"},
    "北海银滩": {"vi": "Bãi biển Bạc Bắc Hải", "th": "หาดทรายเงินเป่ยไห่",
                 "source": "意译惯例"},
    "青秀山": {"vi": "Núi Thanh Tú", "th": "ภูเขาชิงซิ่ว",
               "source": "汉越音惯例"},
    "黄姚古镇": {"vi": "Phố cổ Hoàng Diêu", "th": "เมืองโบราณหวงเหยา",
                 "source": "汉越音惯例"},
    "银子岩": {"vi": "Hang Ngân Tử", "th": "ถ้ำเงิน",
               "source": "汉越音惯例"},
}

#: 城市名（智能体回复里「今天在哪个城市」也会用到）。
CITY_NAMES: dict[str, dict[str, str]] = {
    "桂林市": {"vi": "Quế Lâm", "th": "กุ้ยหลิน", "source": "xnkviettrung"},
    "阳朔县": {"vi": "Dương Sóc", "th": "หยางซั่ว", "source": "xnkviettrung"},
    "南宁市": {"vi": "Nam Ninh", "th": "หนานหนิง", "source": "xnkviettrung"},
    "柳州市": {"vi": "Liễu Châu", "th": "หลิ่วโจว", "source": "汉越音惯例"},
    "北海市": {"vi": "Bắc Hải", "th": "เป่ยไห่", "source": "汉越音惯例"},
    "崇左市": {"vi": "Sùng Tả", "th": "ฉงจั่ว", "source": "vn.trip.com"},
    "河池市": {"vi": "Hà Trì", "th": "เหอฉือ", "source": "汉越音惯例"},
    "梧州市": {"vi": "Ngô Châu", "th": "อู๋โจว", "source": "汉越音惯例"},
    "钦州市": {"vi": "Khâm Châu", "th": "ชินโจว", "source": "汉越音惯例"},
    "贵港市": {"vi": "Quý Cảng", "th": "กุ้ยก่าง", "source": "汉越音惯例"},
    "玉林市": {"vi": "Ngọc Lâm", "th": "ยวี่หลิน", "source": "汉越音惯例"},
    "百色市": {"vi": "Bách Sắc", "th": "ไป่เซ่อ", "source": "汉越音惯例"},
    "贺州市": {"vi": "Hạ Châu", "th": "เฮ่อโจว", "source": "汉越音惯例"},
    "来宾市": {"vi": "Lai Tân", "th": "ไหลปิน", "source": "汉越音惯例"},
    "防城港市": {"vi": "Phòng Thành Cảng", "th": "ฝางเฉิงก่าง", "source": "汉越音惯例"},
}


def lookup(name_zh: str) -> dict[str, str] | None:
    """按中文名查官方译名；查不到返回 None（**不猜**）。"""
    return OFFICIAL_NAMES.get((name_zh or "").strip())


def lookup_city(city_zh: str) -> dict[str, str] | None:
    return CITY_NAMES.get((city_zh or "").strip())
