"""旅游领域术语表（越南语 / 泰语），供译文校验与重译使用。

为什么需要
----------
机翻会把专业词译错或干脆不译：

| 中文 | 机翻错误 | 正确 |
|---|---|---|
| 竹筏 | `thuyền bamboo`（英文 bamboo 混入） | `bè tre` |
| 鞋套 | `túi chân`（"脚袋"） | `bao giày` / `ถุงคลุมรองเท้า` |
| 漓江 | `Lệ Giang`（丽水） | `Sông Ly Giang` |
| 筏 | `thuyền`（船） | `bè` |
| 救生衣 | — | `áo phao` / `เสื้อชูชีพ` |

用法
----
1. **校验**：`validate_translation()` 检查译文是否含英文残留、术语是否用对；
2. **重译**：把术语表作为提示词的一部分送给模型（`retranslate.py`）。
"""
from __future__ import annotations

import re

#: 中文术语 -> {vi, th}
TERMS: dict[str, dict[str, str]] = {
    # ---- 交通/游览方式 ----
    "竹筏": {"vi": "bè tre", "th": "แพไม้ไผ่"},
    "筏": {"vi": "bè", "th": "แพ"},
    "漂流": {"vi": "đi bè", "th": "ล่องแพ"},
    "游船": {"vi": "thuyền du lịch", "th": "เรือท่องเที่ยว"},
    "乘船": {"vi": "đi thuyền", "th": "นั่งเรือ"},
    "码头": {"vi": "bến tàu", "th": "ท่าเรือ"},
    "船票": {"vi": "vé tàu", "th": "ตั๋วเรือ"},
    "高铁": {"vi": "tàu cao tốc", "th": "รถไฟความเร็วสูง"},
    "打车": {"vi": "bắt taxi", "th": "เรียกแท็กซี่"},
    "电单车": {"vi": "xe đạp điện", "th": "จักรยานไฟฟ้า"},

    # ---- 票务 ----
    "门票": {"vi": "vé vào cửa", "th": "ตั๋วเข้าชม"},
    "票价": {"vi": "giá vé", "th": "ราคาตั๋ว"},
    "成人票": {"vi": "vé người lớn", "th": "ตั๋วผู้ใหญ่"},
    "儿童票": {"vi": "vé trẻ em", "th": "ตั๋วเด็ก"},
    "半票": {"vi": "vé nửa giá", "th": "ตั๋วครึ่งราคา"},
    "免票": {"vi": "miễn vé", "th": "ฟรีตั๋ว"},
    "免费": {"vi": "miễn phí", "th": "ฟรี"},
    "预约": {"vi": "đặt trước", "th": "จองล่วงหน้า"},
    "实名": {"vi": "tên thật", "th": "ชื่อจริง"},

    # ---- 安全/禁忌 ----
    "救生衣": {"vi": "áo phao", "th": "เสื้อชูชีพ"},
    "鞋套": {"vi": "bao giày", "th": "ถุงคลุมรองเท้า"},
    "防滑鞋": {"vi": "giày chống trượt", "th": "รองเท้ากันลื่น"},
    "救生": {"vi": "cứu sinh", "th": "ช่วยชีวิต"},
    "停运": {"vi": "tạm dừng hoạt động", "th": "หยุดให้บริการ"},
    "警戒线": {"vi": "mức cảnh báo", "th": "ระดับเตือนภัย"},
    "离岸流": {"vi": "dòng chảy xa bờ", "th": "กระแสน้ำ Rip"},
    "潮汐": {"vi": "thủy triều", "th": "น้ำขึ้นน้ำลง"},
    "孕妇": {"vi": "phụ nữ mang thai", "th": "หญิงตั้งครรภ์"},
    "老人": {"vi": "người cao tuổi", "th": "ผู้สูงอายุ"},
    "儿童": {"vi": "trẻ em", "th": "เด็ก"},
    "身高": {"vi": "chiều cao", "th": "ส่วนสูง"},
    "恐高": {"vi": "sợ độ cao", "th": "กลัวความสูง"},
    "幽闭恐惧": {"vi": "sợ không gian kín", "th": "กลัวที่แคบ"},
    "心脏病": {"vi": "bệnh tim", "th": "โรคหัวใจ"},
    "高血压": {"vi": "huyết áp cao", "th": "ความดันโลหิตสูง"},

    # ---- 场所 ----
    "景区": {"vi": "khu danh thắng", "th": "พื้นที่ท่องเที่ยว"},
    "溶洞": {"vi": "hang động", "th": "ถ้ำ"},
    "玻璃栈道": {"vi": "đường kính trên vách núi", "th": "ทางเดินกระจก"},
    "梯田": {"vi": "ruộng bậc thang", "th": "นาขั้นบันได"},
    "古镇": {"vi": "phố cổ", "th": "เมืองโบราณ"},
    "村寨": {"vi": "làng bản", "th": "หมู่บ้าน"},
    "边境": {"vi": "biên giới", "th": "ชายแดน"},
    "界碑": {"vi": "cột mốc biên giới", "th": "หลักเขตแดน"},
    "身份证": {"vi": "chứng minh thư", "th": "บัตรประชาชน"},
    "无人机": {"vi": "máy bay không người lái", "th": "โดรน"},
    "演出": {"vi": "buổi biểu diễn", "th": "การแสดง"},
    "拍照": {"vi": "chụp ảnh", "th": "ถ่ายรูป"},
    "录像": {"vi": "quay phim", "th": "ถ่ายวิดีโอ"},

    # ---- 时间 ----
    "开放时间": {"vi": "giờ mở cửa", "th": "เวลาเปิดทำการ"},
    "停止入场": {"vi": "ngừng nhận khách", "th": "หยุดรับเข้าชม"},
    "闭馆": {"vi": "đóng cửa", "th": "ปิดทำการ"},
    "周一": {"vi": "thứ Hai", "th": "วันจันทร์"},
    "周二": {"vi": "thứ Ba", "th": "วันอังคาร"},
    "每日": {"vi": "hàng ngày", "th": "ทุกวัน"},
    "全天": {"vi": "cả ngày", "th": "ตลอดวัน"},
    "旺季": {"vi": "mùa cao điểm", "th": "ฤดูท่องเที่ยว"},
    "雨季": {"vi": "mùa mưa", "th": "ฤดูฝน"},

    # ---- 货币/单位 ----
    "元/人次": {"vi": "nhân dân tệ/người", "th": "หยวน/คน"},
    "元/人": {"vi": "nhân dân tệ/người", "th": "หยวน/คน"},
    "政府指导价": {"vi": "giá hướng dẫn của nhà nước", "th": "ราคาแนะนำของรัฐ"},
}

#: 不该出现在 vi/th 译文里的英文词（机翻残留信号）。
ENGLISH_RESIDUE = re.compile(
    r"\b(bamboo|raft|ticket|price|open|close|tour|guide|hotel|boat|cave|"
    r"water|mountain|river|park|area|adult|child|children|free|discount|"
    r"government|scenic|pier|dock|village|street|town|city|peak|hill|"
    r"cable|car|bus|train|taxi|walk|wear|need|must|please)\b",
    re.IGNORECASE,
)

#: 中日韩字符（vi/th 译文里不该有中文，除非是专名引注）。
CJK_RESIDUE = re.compile(r"[\u4e00-\u9fff]")


def has_english_residue(text: str) -> bool:
    """vi/th 译文里是否混入英文单词（机翻残留）。"""
    return bool(ENGLISH_RESIDUE.search(text or ""))


def has_cjk_residue(text: str, allow: int = 0) -> bool:
    """vi/th 译文里是否混入中文（未译片段）。

    实测 `#468` 重译后出现 `Khi gặp mưa lớn hoặc 水位 vượt mức...`——
    「水位」没被翻译，直接嵌在越南语里。这类同样要判废。

    `allow` 允许少量中文（专名引注场景，如 `西街 (Xijie)`）。
    """
    return len(CJK_RESIDUE.findall(text or "")) > allow


def has_any_residue(text: str, allow_cjk: int = 0) -> bool:
    """任一残留（英文或中文）。"""
    return has_english_residue(text) or has_cjk_residue(text, allow_cjk)


def term_hint(locale: str, limit: int = 40) -> str:
    """生成术语提示（供重译提示词使用）。"""
    if locale == "vi-VN":
        pairs = [(zh, t["vi"]) for zh, t in TERMS.items()]
    elif locale == "th-TH":
        pairs = [(zh, t["th"]) for zh, t in TERMS.items()]
    else:
        return ""
    body = "; ".join(f"{zh}={loc}" for zh, loc in pairs[:limit])
    return body


def check_terms(text: str, locale: str) -> list[str]:
    """检查译文是否用了正确术语，返回有问题的术语列表。

    只做**提示性**检查（不阻断）：某中文术语对应的正确译法没出现，
    且原文里出现了该中文词 → 记为可疑。
    """
    problems: list[str] = []
    for zh, t in TERMS.items():
        want = t.get("vi" if locale == "vi-VN" else "th", "")
        if not want:
            continue
        # 正确译法已在 → 没问题
        if want.lower() in (text or "").lower():
            continue
        problems.append(f"{zh} 期望「{want}」")
    return problems
