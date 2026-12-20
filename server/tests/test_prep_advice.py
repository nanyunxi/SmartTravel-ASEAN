"""出行准备建议测试（产品化改造 任务2）。

覆盖：
- `is_preparation_question` 四语触发判定；
- `check_preparation` 硬验收：≥3 件事项、用上记忆、有出处、无空话；
- 记忆注入 qa_graph 的上下文块（带"仅作参考"与"推断"标注）。
"""
from __future__ import annotations

import os

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.prep_check import EMPTY_PHRASES, check_preparation, count_items  # noqa: E402
from app.agent.qa_graph import _build_context_block, is_preparation_question  # noqa: E402

# ---------------- 触发判定 ----------------

@pytest.mark.parametrize("text", [
    "下周带爸妈去阳朔，我该准备什么",
    "带老人去要注意什么",
    "去桂林需要准备什么",
    "要带什么东西",
    "What should I bring to Guilin?",
    "Đi Guilin cần chuẩn bị gì?",
    "ไปกุ้ยหลินต้องเตรียมอะไร",
])
def test_preparation_question_detected(text) -> None:
    assert is_preparation_question(text) is True, text


@pytest.mark.parametrize("text", [
    "西街几点开门",
    "帮我排个两天行程",
    "遇龙河竹筏多少钱",
    "",
])
def test_non_preparation_question(text) -> None:
    assert is_preparation_question(text) is False, text


# ---------------- 事项计数 ----------------

def test_count_items_numbered_list() -> None:
    answer = "1. 独秀峰 08:00 开门，上午去\n2. 遇龙河 70 岁以上限乘\n3. 西街夜间打车难"
    assert count_items(answer) == 3


def test_count_items_bullet_list() -> None:
    answer = "- 带伞，明天小雨\n- 提前预约竹筏\n- 备防滑鞋"
    assert count_items(answer) == 3


def test_count_items_plain_sentences() -> None:
    answer = "独秀峰 08:00 开门。遇龙河 70 岁以上不能坐竹筏。西街夜间打车难。"
    assert count_items(answer) == 3


def test_count_items_empty() -> None:
    assert count_items("") == 0


# ---------------- 硬验收 ----------------

_MEM = "[约束] 同行有老人，行动能力受限"
_GOOD = (
    "1. 独秀峰 08:00 开门、成人票 ¥60，建议上午去避开人流（出处：景区官网）\n"
    "2. 你带老人，遇龙河竹筏对 70 岁以上有限制，改走滨江步道\n"
    "3. 西街夜间打车难，建议住府前巷一带，步行 10 分钟到西街"
)


def test_check_passes_with_full_answer() -> None:
    check = check_preparation(_GOOD, memories=_MEM, citations=["景区官网"])
    assert check.item_count >= 3
    assert check.has_memory is True
    assert check.has_fact is True
    assert check.empty_phrases == []
    assert check.passed is True, check.reasons


def test_check_fails_when_too_few_items() -> None:
    check = check_preparation("注意安全。", memories=_MEM, citations=["x"])
    assert check.item_count < 3
    assert check.passed is False
    assert any("可执行事项" in r for r in check.reasons)


def test_check_fails_without_memory() -> None:
    answer = ("1. 独秀峰 08:00 开门\n2. 遇龙河限乘\n3. 西街打车难")
    check = check_preparation(answer, memories=_MEM, citations=["官网"])
    assert check.has_memory is False
    assert any("历史偏好" in r for r in check.reasons)


def test_anonymous_session_skips_memory_requirement() -> None:
    """匿名会话没有长期记忆（user_id is None），"未用上记忆"不算缺陷。

    实测场景：游客问「我该准备什么」，记忆系统整体不生效（无 user_id）。
    此时仍要求"用上记忆"等于把设计约束当 bug——只检查其余三项。
    """
    answer = ("1. 独秀峰 08:00 开门、成人票 ¥60（出处：景区官网）\n"
              "2. 遇龙河竹筏 70 岁以上限乘，改走滨江步道\n"
              "3. 西街夜间打车难，建议住府前巷")
    check = check_preparation(answer, memories="", citations=["景区官网"], anonymous=True)
    assert check.has_memory is False
    assert not any("历史偏好" in r for r in check.reasons), check.reasons
    assert check.passed is True, check.reasons


def test_anonymous_still_requires_items_and_facts() -> None:
    """匿名只放宽"记忆"一项，其余硬要求照旧。"""
    check = check_preparation("注意安全。", memories="", citations=[], anonymous=True)
    assert check.passed is False
    assert any("可执行事项" in r for r in check.reasons)
    assert any("出处" in r for r in check.reasons)


def test_check_fails_without_fact() -> None:
    answer = "1. 你带老人改走步道\n2. 建议住府前巷\n3. 避开人流高峰"
    check = check_preparation(answer, memories=_MEM, citations=[])
    assert check.has_fact is False
    assert any("出处" in r for r in check.reasons)


def test_check_flags_empty_phrases() -> None:
    answer = _GOOD + "\n4. 注意安全，保持礼貌"
    check = check_preparation(answer, memories=_MEM, citations=["官网"])
    assert "注意安全" in check.empty_phrases
    assert "保持礼貌" in check.empty_phrases
    assert check.passed is False


def test_check_empty_answer() -> None:
    check = check_preparation("", memories=_MEM, citations=["x"])
    assert check.passed is False
    assert "回答为空" in check.reasons


def test_empty_phrases_cover_four_languages() -> None:
    """空话黑名单必须覆盖四语（不能只拦中文）。"""
    joined = " ".join(EMPTY_PHRASES).lower()
    assert "注意安全" in joined
    assert "be safe" in joined
    assert "chú ý an toàn" in joined
    assert "ระวังความปลอดภัย" in joined


def test_trace_shape() -> None:
    check = check_preparation(_GOOD, memories=_MEM, citations=["官网"])
    trace = check.as_trace()
    assert trace["kind"] == "prep_check"
    assert "passed" in trace and "item_count" in trace


# ---------------- 上下文块注入 ----------------

def test_context_block_includes_memories_with_warning() -> None:
    block = _build_context_block(
        {"city": "阳朔"}, [{"role": "user", "text": "带爸妈去"}], _MEM)
    assert "历史偏好" in block
    assert "仅作参考" in block
    assert "老人" in block


def test_context_block_marks_inferred_memories() -> None:
    block = _build_context_block({}, [], "[偏好（推断）] 可能喜欢安静")
    assert "推断" in block
    assert "别当用户明说" in block


def test_context_block_without_memories_has_no_section() -> None:
    block = _build_context_block({"city": "桂林"}, [])
    assert "历史偏好" not in block
