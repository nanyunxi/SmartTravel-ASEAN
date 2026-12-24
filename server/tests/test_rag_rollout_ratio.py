"""12-24 Task 1：RAG 快路径比例分流（RAG_FAST_PATH 总闸 + RAG_FAST_PATH_RATIO 稳定分桶）。"""
from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("APP_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://zy:zy@localhost:5432/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

import pytest  # noqa: E402

from app.agent.rag_router import (  # noqa: E402
    rollout_key_for,
    rollout_state,
    should_use_rag,
    stable_rollout_bucket,
)


def _intent(kind: str = "fact_query"):
    return SimpleNamespace(intent=kind, confidence=0.9, payload={})


@pytest.fixture(autouse=True)
def _poi(monkeypatch):
    from app.agent import rag_generation

    monkeypatch.setattr(rag_generation, "known_poi_mentioned",
                        lambda db, q: any(n in (q or "") for n in
                                          ("遇龙河", "银子岩", "南宁", "北海")))
    yield


Q_TICKET = "遇龙河门票多少钱？"
Q_HOURS = "遇龙河几点开门？"
Q_TABOO = "遇龙河有什么注意事项？"
Q_TRANSFER = "从南宁到北海怎么去？"


def test_flag_off_is_master_switch_even_ratio_one(_poi) -> None:
    for q in (Q_TICKET, Q_HOURS):
        assert should_use_rag(text=q, intent=_intent(), flag=False, ratio=1.0) is False


def test_ratio_zero_never_enables(_poi) -> None:
    for q in (Q_TICKET, Q_HOURS, Q_TABOO, Q_TRANSFER):
        assert should_use_rag(text=q, intent=_intent(), flag=True, ratio=0.0,
                              bucket_key="user:1") is False


def test_ratio_one_enables_all_fact_queries(_poi) -> None:
    for q in (Q_TICKET, Q_HOURS, Q_TABOO, Q_TRANSFER):
        assert should_use_rag(text=q, intent=_intent(), flag=True, ratio=1.0,
                              bucket_key="user:1") is True


def test_same_identity_stable_across_calls(_poi) -> None:
    """同一标识多次判定结果一致（避免会话内来回切换）。"""
    for uid in range(200):
        k = f"user:{uid}"
        results = {should_use_rag(text=Q_TICKET, intent=_intent(), flag=True,
                                  ratio=0.1, bucket_key=k) for _ in range(5)}
        assert len(results) == 1, uid


def test_bucket_distribution_approximates_ratio() -> None:
    ratio = 0.2
    n = 4000
    hits = sum(1 for i in range(n) if stable_rollout_bucket(f"user:{i}") < ratio)
    share = hits / n
    assert 0.17 <= share <= 0.23, share
    # 极端比例：1.0 全命中
    assert sum(1 for i in range(500) if stable_rollout_bucket(f"user:{i}") < 1.0) == 500


def test_rollout_state_fields_and_hit_consistency() -> None:
    key = rollout_key_for(text=Q_TICKET, user_id=7)[0]
    assert key == "user:7"
    st = rollout_state(text=Q_TICKET, bucket_key=key, flag=True, ratio=1.0)
    assert st["enabled"] is True and st["bucket_hit"] is True
    assert st["rollout_ratio"] == 1.0
    assert 0.0 <= st["bucket"] < 1.0
    # 命中规则 = bucket < ratio
    b = stable_rollout_bucket(key)
    # 构造 ratio 恰为 bucket 的判定：边界按 < 严格比较
    st_exact = rollout_state(text=Q_TICKET, bucket_key=key, flag=True, ratio=b)
    assert st_exact["bucket_hit"] is False
    st_over = rollout_state(text=Q_TICKET, bucket_key=key, flag=True, ratio=min(1.0, b + 1e-7))
    assert st_over["bucket_hit"] is True


def test_rollout_key_priority() -> None:
    assert rollout_key_for(text="q", user_id=5, guest_id="g", conv_id=9)[0] == "user:5"
    assert rollout_key_for(text="q", user_id=None, guest_id="g", conv_id=9)[0] == "guest:g"
    assert rollout_key_for(text="q", user_id=None, guest_id=None, conv_id=9)[0] == "conv:9"
    k, kind = rollout_key_for(text="q")
    assert k.startswith("query:") and kind == "query_hash"
    # query 兜底稳定
    assert rollout_key_for(text="q")[0] == rollout_key_for(text="q")[0]


def test_ratio_clamped() -> None:
    st = rollout_state(text="q", bucket_key="user:1", flag=True, ratio=3.0)
    assert st["rollout_ratio"] == 1.0 and st["bucket_hit"] is True
    st2 = rollout_state(text="q", bucket_key="user:1", flag=True, ratio=-1.0)
    assert st2["rollout_ratio"] == 0.0 and st2["bucket_hit"] is False


def test_original_rejections_still_hold_under_ratio_one(_poi) -> None:
    """原有路由拒绝条件在 ratio=1 下不回退。"""
    # 裸问题
    for q in ("门票多少钱", "几点开门", "How much is the ticket?"):
        assert should_use_rag(text=q, intent=_intent(), flag=True, ratio=1.0) is False, q
    # 天气 / 推荐 / 复合 / 指代 / pending_ask / 非 fact intent
    assert should_use_rag(text="遇龙河天气怎么样？", intent=_intent(),
                          flag=True, ratio=1.0) is False
    assert should_use_rag(text="推荐几个桂林景点", intent=_intent(),
                          flag=True, ratio=1.0) is False
    assert should_use_rag(text="遇龙河门票多少钱？几点开门？", intent=_intent(),
                          flag=True, ratio=1.0) is False
    assert should_use_rag(text="它几点开门？", intent=_intent(),
                          flag=True, ratio=1.0) is False
    assert should_use_rag(text=Q_TICKET, intent=_intent(), flag=True, ratio=1.0,
                          pending_ask="同行人") is False
    assert should_use_rag(text=Q_TICKET, intent=_intent("recommend"),
                          flag=True, ratio=1.0) is False
    # 超长
    assert should_use_rag(text="遇龙河门票多少钱？" + "补充" * 300, intent=_intent(),
                          flag=True, ratio=1.0) is False


def test_config_default_ratio_zero() -> None:
    """默认配置：flag=false、ratio=0（任何比例都不启用，灰度靠环境变量）。"""
    from app.core.config import get_settings

    cur = get_settings()
    assert getattr(cur, "rag_fast_path", False) is False
    assert float(getattr(cur, "rag_fast_path_ratio", 0.0)) == 0.0
    # 源码默认值（未被 env 覆盖时）
    import inspect

    from app.core import config

    src = inspect.getsource(config)
    assert 'os.environ.get("RAG_FAST_PATH", "false")' in src
    assert 'os.environ.get("RAG_FAST_PATH_RATIO", "0")' in src


def test_rag_router_fallback_state_on_bad_ratio() -> None:
    st = rollout_state(text="q", bucket_key="user:1", flag=True, ratio="bad")  # type: ignore[arg-type]
    assert st["bucket_hit"] is False
