"""集中配置（设计文档附录 A）。环境变量缺失或非法时启动即失败。"""
from __future__ import annotations

import os
import sys

REQUIRED = ["APP_SECRET", "DATABASE_URL", "REDIS_URL"]


class Settings:
    """只读单例；未配置的必填项在首次导入时抛错（快速失败）。"""

    def __init__(self) -> None:
        missing = [k for k in REQUIRED if not os.environ.get(k)]
        if missing:
            raise RuntimeError(f"缺少必填环境变量: {', '.join(missing)}（见 deploy/.env.example）")

        self.app_env: str = os.environ.get("APP_ENV", "prod")
        self.app_secret: str = os.environ["APP_SECRET"]
        self.database_url: str = os.environ["DATABASE_URL"]
        self.redis_url: str = os.environ["REDIS_URL"]

        # 鉴权
        self.access_ttl: int = int(os.environ.get("ACCESS_TTL", "7200"))          # 2h
        self.refresh_ttl: int = int(os.environ.get("REFRESH_TTL", "604800"))      # 7d

        # 模型
        self.deepseek_api_key: str = os.environ.get("DEEPSEEK_API_KEY", "")
        self.deepseek_base_url: str = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
        self.deepseek_model: str = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
        self.llm_timeout: int = int(os.environ.get("LLM_TIMEOUT", "12"))
        self.llm_max_concurrency: int = int(os.environ.get("LLM_MAX_CONCURRENCY", "4"))

        # 地图
        self.amap_key: str = os.environ.get("AMAP_KEY", "")
        self.amap_daily_budget: int = int(os.environ.get("AMAP_DAILY_BUDGET", "800"))

        # 求解
        self.solver_timeout: int = int(os.environ.get("SOLVER_TIMEOUT", "3"))
        self.solver_pool_size: int = int(os.environ.get("SOLVER_POOL_SIZE", "1"))

        # 语言（§10.1 四种界面语言 + 内容承诺分层）
        self.supported_locales: list[str] = os.environ.get("SUPPORTED_LOCALES", "vi-VN,en,th-TH,zh-CN").split(",")
        self.content_locales: list[str] = os.environ.get("CONTENT_LOCALES", "vi-VN,en").split(",")
        self.ui_only_locales: list[str] = os.environ.get("UI_ONLY_LOCALES", "th-TH").split(",")
        self.source_locale: str = os.environ.get("SOURCE_LOCALE", "zh-CN")
        self.default_locale: str = os.environ.get("DEFAULT_LOCALE", "vi-VN")
        self.locale_detect_retry: int = int(os.environ.get("LOCALE_DETECT_RETRY", "1"))
        self.translation_cache_days: int = int(os.environ.get("TRANSLATION_CACHE_DAYS", "180"))

        # 匿名试用护栏（§13）
        self.anon_enabled: bool = os.environ.get("ANON_ENABLED", "true") == "true"
        self.anon_device_daily: int = int(os.environ.get("ANON_DEVICE_DAILY", "2"))
        self.anon_ip_daily: int = int(os.environ.get("ANON_IP_DAILY", "5"))
        self.anon_llm_daily_budget: int = int(os.environ.get("ANON_LLM_DAILY_BUDGET", "200"))

        # 记忆保留
        self.memory_retention_days: int = int(os.environ.get("MEMORY_RETENTION_DAYS", "7"))

        # 语音（P2，默认关）
        self.asr_enabled: bool = os.environ.get("ASR_ENABLED", "false") == "true"


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        try:
            _settings = Settings()
        except RuntimeError as exc:
            print(f"[config] {exc}", file=sys.stderr)
            raise SystemExit(1) from exc
    return _settings


def reload_settings() -> None:
    """测试用：重建单例。"""
    global _settings
    _settings = None
