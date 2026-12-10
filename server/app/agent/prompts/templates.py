"""受控模板加载与渲染（设计文档 §5.5 / §10.3）。

- 模板只允许 `{slot}` 占位符；服务端从 plan_json / facts 注入数字，**模板里不得出现硬编码数字**。
- 泰语不建内容模板，直接回退 en（§10.1）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_TEMPLATE_DIR = Path(__file__).parent / "templates"
_cache: dict[str, dict[str, str]] = {}

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def _load(locale: str) -> dict[str, str]:
    if locale in _cache:
        return _cache[locale]
    # zh-CN 有独立模板文件（语义归一层的回显/推荐文案必须说中文）；
    # 文件里只包含新键，旧键缺失时由调用方按 code 走前端 i18n。
    filename = {"en": "en.json", "vi-VN": "vi.json", "zh-CN": "zh-CN.json"}.get(locale, "en.json")
    path = _TEMPLATE_DIR / filename
    data = json.loads(path.read_text(encoding="utf-8"))
    _cache[locale] = data
    return data


def effective_template_locale(locale: str) -> str:
    return "en" if locale == "th-TH" else locale


def render(template_key: str, locale: str, **slots: Any) -> str:
    tpl = _load(effective_template_locale(locale)).get(template_key)
    if tpl is None:
        # 缺模板：通用兜底，标注"细节未能生成"（§5.7）
        return "(details could not be generated)"

    def _sub(match: re.Match) -> str:
        return str(slots.get(match.group(1), ""))

    return _PLACEHOLDER_RE.sub(_sub, tpl)


def has_template(template_key: str, locale: str) -> bool:
    return template_key in _load(effective_template_locale(locale))


def template_keys(locale: str) -> list[str]:
    return sorted(_load(effective_template_locale(locale)).keys())


def missing_slots(template_key: str, locale: str) -> list[str]:
    tpl = _load(effective_template_locale(locale)).get(template_key, "")
    return [m.group(1) for m in _PLACEHOLDER_RE.finditer(tpl)]


def find_hardcoded_digits(locale: str) -> list[tuple[str, str]]:
    """CI 规则：模板文本中出现独立数字即失败（日期占位符除外）。"""
    bad: list[tuple[str, str]] = []
    for key, text in _load(effective_template_locale(locale)).items():
        # 去掉占位符后检查是否残留数字
        stripped = _PLACEHOLDER_RE.sub("", text)
        if re.search(r"\d", stripped):
            bad.append((key, text))
    return bad
