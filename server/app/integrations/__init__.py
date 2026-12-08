"""外部集成：高德地图。密钥只从环境变量读取。

DeepSeek 模型调用已迁至 `app.llm.agent`（pydantic-ai 统一出口），本包不再包含 deepseek 模块。
"""
from app.integrations import amap

__all__ = ["amap"]
