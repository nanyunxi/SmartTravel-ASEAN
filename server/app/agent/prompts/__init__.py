"""提示词与结构化输出契约：schema（两次调用）+ 受控模板 + 三阶段提示词加载器。"""
from app.agent.prompts import loader, schema, templates

__all__ = ["schema", "templates", "loader"]
