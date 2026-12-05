"""外部集成：DeepSeek 模型、高德地图。密钥只从环境变量读取。"""
from app.integrations import amap, deepseek

__all__ = ["amap", "deepseek"]
