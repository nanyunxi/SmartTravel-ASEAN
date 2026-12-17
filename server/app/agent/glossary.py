"""多语关键术语表（重构提示词 §5 Stage 5.1）。

按 `zh-CN / en / vi-VN / th-TH` 分别维护**入境游关键术语**（签证、支付、交通、
应急、货币），**不用机翻硬凑**——每条都是人工核对过的常用说法，供：
- 系统提示词按当前语种注入，让 Agent 用用户的语言组织回答；
- 联网检索构造**本地化查询词**（用目标语种搜，命中率远高于中文直搜）；
- 事实工具的参数归一（多语问法映射到同一工具语义）。

扩展新语种/新主题时，只需在 `GLOSSARY` 里加一条，其余代码自动跟随。
"""
from __future__ import annotations

from app.schemas.slots import Locale

#: 主题 → 各语种术语（顺序固定：zh-CN, en, vi-VN, th-TH）。
GLOSSARY: dict[str, dict[Locale, list[str]]] = {
    "visa": {
        "zh-CN": ["签证", "免签", "入境", "护照", "海关"],
        "en": ["visa", "visa-free", "entry", "passport", "customs"],
        "vi-VN": ["thị thực", "miễn thị thực", "nhập cảnh", "hộ chiếu", "hải quan"],
        "th-TH": ["วีซ่า", "visa", "การเข้าเมือง", "พาสปอร์ต", "ศุลกากร"],
    },
    "payment": {
        "zh-CN": ["支付", "付款", "支付宝", "微信支付", "刷卡", "现金", "兑换"],
        "en": ["payment", "pay", "Alipay", "WeChat Pay", "card", "cash", "exchange"],
        "vi-VN": ["thanh toán", "cột tiền", "Alipay", "WeChat Pay", "thẻ", "tiền mặt", "đổi tiền"],
        "th-TH": ["การชำระเงิน", "จ่ายเงิน", "Alipay", "WeChat Pay", "บัตร", "เงินสด", "แลกเงิน"],
    },
    "transport": {
        "zh-CN": ["交通", "怎么去", "怎么走", "地铁", "公交", "班车", "打车", "高铁"],
        "en": ["transport", "how to get", "subway", "bus", "shuttle", "taxi", "train"],
        "vi-VN": ["giao thông", "đi thế nào", "xe buýt", "xe trung chuyển", "taxi", "tàu hỏa"],
        "th-TH": ["การเดินทาง", "ไปอย่างไร", "รถไฟฟ้า", "รถบัส", "รถรับส่ง", "แท็กซี่", "รถไฟ"],
    },
    "emergency": {
        "zh-CN": ["应急", "紧急", "报警", "急救", "求助", "联系方式"],
        "en": ["emergency", "police", "ambulance", "help", "contact"],
        "vi-VN": ["khẩn cấp", "cảnh sát", "cấp cứu", "cứu giúp", "liên hệ"],
        "th-TH": ["ฉุกเฉิน", "ตำรวจ", "รถพยาบาล", "ขอความช่วยเหลือ", "ติดต่อ"],
    },
    "currency": {
        "zh-CN": ["汇率", "货币", "人民币", "兑换", "元"],
        "en": ["exchange rate", "currency", "RMB", "CNY", "convert"],
        "vi-VN": ["tỷ giá", "tiền tệ", "nhân dân tệ", "đổi tiền", "nhân dân tệ"],
        "th-TH": ["อัตราแลกเปลี่ยน", "สกุลเงิน", "หยวน", "จีน", "แลก"],
    },
}

#: 主题的中文名（用于提示词与日志，避免硬编码英文 key 给用户看）。
TOPIC_LABELS: dict[str, str] = {
    "visa": "签证入境",
    "payment": "支付兑换",
    "transport": "交通出行",
    "emergency": "应急联系",
    "currency": "货币汇率",
}

#: 主题 → 中文说明（提示词里告诉模型每类问题该查什么）。
TOPIC_GUIDE: dict[str, str] = {
    "visa": "签证/入境政策属于实时信息，必须用联网检索，并标注查询时间与来源；只给方向，不做承诺。",
    "payment": "支付方式与兑换属实时信息，用联网检索；本地台账没有的支付细节不编造。",
    "transport": "交通出行优先查本地台账（fact_transfer）；本地没有或问「最新班次」时用联网检索。",
    "emergency": "应急联系方式用联网检索并标注来源；不编造具体电话号码。",
    "currency": "汇率是实时信息，用联网检索并标注查询时点；不自行估算或编造数字。",
}

_LOCALE_ORDER: tuple[Locale, ...] = ("zh-CN", "en", "vi-VN", "th-TH")


def terms(topic: str, locale: str) -> list[str]:
    """取某主题在某语种下的术语；未知主题/语种返回空（不猜）。"""
    row = GLOSSARY.get(topic)
    if not row:
        return []
    return list(row.get(locale, []) or [])


def all_locales() -> tuple[Locale, ...]:
    return _LOCALE_ORDER


def topics() -> list[str]:
    return list(GLOSSARY)


def build_query(topic: str, locale: str, hint: str = "") -> str:
    """用目标语种术语 + 用户提示构造联网检索查询词。

    优先用用户原话里的关键信息（城市/景点），再拼术语，保证检索命中率。
    """
    terms_list = terms(topic, locale)
    parts = [hint.strip()] if hint and hint.strip() else []
    parts.extend(terms_list)
    return " ".join(p for p in parts if p).strip()[:120]


def glossary_block(locale: str) -> str:
    """把当前语种的关键术语渲染成提示词片段（按主题分组）。"""
    lines: list[str] = []
    for topic, row in GLOSSARY.items():
        terms_list = row.get(locale, []) or []
        if not terms_list:
            continue
        lines.append(f"- {TOPIC_LABELS.get(topic, topic)}：{'、'.join(terms_list)}")
    return "\n".join(lines)
