"""集中配置（设计文档附录 A）。环境变量缺失或非法时启动即失败。"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

REQUIRED = ["APP_SECRET", "DATABASE_URL", "REDIS_URL"]

# 本地开发的 .env 文件（按优先级从低到高，后者覆盖前者）。
# 只在"环境变量尚未提供该键"时填入，绝不覆盖已显式设置的环境变量——
# 这样 `$env:DEEPSEEK_API_KEY=...` 这类临时覆盖仍然优先生效。
# 这些文件都在 .gitignore 里（`.env` / `.env.*`），不会入库。
_LOCAL_ENV_FILES = (".env", ".env.local")


def _load_local_env() -> None:
    """把 server/.env 与 server/.env.local 读进 os.environ（不覆盖已有值）。

    为什么需要这个函数：app/ 原本**只读 os.environ**，从不加载 .env 文件
    （python-dotenv 只是 pydantic 的间接依赖，项目并未使用）。也就是说
    放一个 .env.local 在 server/ 下**不会自动生效**，必须显式加载。
    这里在 Settings 构造前调用，让本地开发可以用文件配置，生产仍走真实环境变量。
    """
    try:
        from dotenv import dotenv_values
    except ImportError:  # 未装 python-dotenv 时静默跳过，保持原有行为
        return

    root = Path(__file__).resolve().parents[2]  # server/
    for name in _LOCAL_ENV_FILES:
        path = root / name
        if not path.is_file():
            continue
        try:
            values = dotenv_values(path)
        except Exception:  # 解析失败不应阻断启动（生产不依赖该文件）
            continue
        for key, value in values.items():
            if value is None:
                continue
            os.environ.setdefault(key, value)


_load_local_env()

# APP_SECRET 占位符：deploy/.env.example 的模板值及常见写法（比较前去掉大小写与分隔符差异）。
# 生产环境出现即拒绝启动——占位符可被任何人用来签发 admin token。
PLACEHOLDER_SECRETS = {"changeme32bytesrandom", "changeme", "placeholder", "yoursecrethere", "replaceme", "secret", "pleasechangeme"}
MIN_SECRET_LEN = 32
PRODUCTION_ENVS = {"prod", "production"}


class Settings:
    """只读单例；未配置的必填项在首次导入时抛错（快速失败）。"""

    def __init__(self) -> None:
        missing = [k for k in REQUIRED if not os.environ.get(k)]
        if missing:
            raise RuntimeError(f"缺少必填环境变量: {', '.join(missing)}（见 deploy/.env.example）")

        self.app_env: str = os.environ.get("APP_ENV", "prod")
        # CORS（FIX-18）：逗号分隔的来源白名单；留空=关闭跨域。
        # 非 prod 且留空时，main.create_app 会放行 http://localhost:5173（Vite 开发服务器）。
        self.cors_origins: str = os.environ.get("CORS_ORIGINS", "")
        self.app_secret: str = os.environ["APP_SECRET"]
        self._check_secret()
        self.database_url: str = os.environ["DATABASE_URL"]
        self.redis_url: str = os.environ["REDIS_URL"]

        # 鉴权
        self.access_ttl: int = int(os.environ.get("ACCESS_TTL", "7200"))          # 2h
        self.refresh_ttl: int = int(os.environ.get("REFRESH_TTL", "604800"))      # 7d
        # 「记住我」勾选时的 refresh 有效期（决策 D5-A）：默认 30 天。
        # 不勾选时仍用上面的 refresh_ttl（7d），且前端存 sessionStorage。
        self.refresh_ttl_remember: int = int(
            os.environ.get("REFRESH_TTL_REMEMBER", "2592000")
        )  # 30d

        # 模型
        self.deepseek_api_key: str = os.environ.get("DEEPSEEK_API_KEY", "")
        self.deepseek_base_url: str = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
        self.deepseek_model: str = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
        self.llm_timeout: int = int(os.environ.get("LLM_TIMEOUT", "12"))
        self.llm_max_concurrency: int = int(os.environ.get("LLM_MAX_CONCURRENCY", "4"))

        # 地图（预留：路径规划 HTTP 尚未接入，配置后不生效；当前所有腿走估算降级）
        self.amap_key: str = os.environ.get("AMAP_KEY", "")
        self.amap_daily_budget: int = int(os.environ.get("AMAP_DAILY_BUDGET", "800"))

        # 求解
        self.solver_timeout: int = int(os.environ.get("SOLVER_TIMEOUT", "3"))
        self.solver_pool_size: int = int(os.environ.get("SOLVER_POOL_SIZE", "1"))

        # 部署档位（FIX-05）：single = 允许求解池故障时降级进程内直解；
        # multi = 多实例部署，禁止静默直解（互斥/排队在多实例下失效，会打爆 CPU）。
        self.deployment_mode: str = os.environ.get("DEPLOYMENT_MODE", "single")
        if self.deployment_mode not in ("single", "multi"):
            raise ValueError(f"DEPLOYMENT_MODE 必须是 single 或 multi，当前为 {self.deployment_mode!r}")

        # 语言（§10.1 四种界面语言 + 内容承诺分层）
        self.supported_locales: list[str] = os.environ.get("SUPPORTED_LOCALES", "vi-VN,en,th-TH,zh-CN").split(",")
        self.content_locales: list[str] = os.environ.get("CONTENT_LOCALES", "vi-VN,en").split(",")
        self.ui_only_locales: list[str] = os.environ.get("UI_ONLY_LOCALES", "th-TH").split(",")
        self.source_locale: str = os.environ.get("SOURCE_LOCALE", "zh-CN")
        self.default_locale: str = os.environ.get("DEFAULT_LOCALE", "vi-VN")
        self.locale_detect_retry: int = int(os.environ.get("LOCALE_DETECT_RETRY", "1"))
        self.translation_cache_days: int = int(os.environ.get("TRANSLATION_CACHE_DAYS", "180"))

        # 数据库连接池（2026-12-20 压测修复：原先硬编码 5+5，8 并发就打挂）
        # SSE 是长连接，每个在途请求占一个连接 → 连接数直接决定可承载并发。
        self.db_pool_size: int = int(os.environ.get("DB_POOL_SIZE", "10"))
        self.db_max_overflow: int = int(os.environ.get("DB_MAX_OVERFLOW", "20"))
        # 池满时的等待上限。从 30s 降到 10s：快速失败比让用户干等更友好。
        self.db_pool_timeout: int = int(os.environ.get("DB_POOL_TIMEOUT", "10"))
        # 定期回收连接，避免 PG/防火墙掐断空闲连接后拿到坏连接。
        self.db_pool_recycle: int = int(os.environ.get("DB_POOL_RECYCLE", "1800"))

        # 匿名试用护栏（§13）
        self.anon_enabled: bool = os.environ.get("ANON_ENABLED", "true") == "true"
        # 每设备每日生成次数。默认 10：一轮完整规划要 5 条（同行人/时间/住宿/
        # 用餐/确认），旧默认 2 意味着访客第 3 句就被 429，永远走不到生成行程
        # （真机实测：前端按设计回滚乐观气泡，用户看到的是「发了消息没反应」）。
        self.anon_device_daily: int = int(os.environ.get("ANON_DEVICE_DAILY", "10"))
        # 每 IP 每日上限随设备额度一起放宽，否则同一出口 IP 的第 3 个访客就被拦。
        self.anon_ip_daily: int = int(os.environ.get("ANON_IP_DAILY", "30"))
        self.anon_llm_daily_budget: int = int(os.environ.get("ANON_LLM_DAILY_BUDGET", "200"))

        # 登录用户 / 游客突发限流（FIX-08）
        self.user_rate_per_min: int = int(os.environ.get("USER_RATE_PER_MIN", "10"))
        self.user_daily: int = int(os.environ.get("USER_DAILY", "100"))
        self.guest_burst_per_min: int = int(os.environ.get("GUEST_BURST_PER_MIN", "10"))
        self.guest_session_per_hour: int = int(os.environ.get("GUEST_SESSION_PER_HOUR", "10"))
        # 登录用户每日 LLM 预算（超限走规则兜底，不硬失败）
        self.user_llm_daily_budget: int = int(os.environ.get("USER_LLM_DAILY_BUDGET", "50"))

        # 记忆保留
        self.memory_retention_days: int = int(os.environ.get("MEMORY_RETENTION_DAYS", "7"))

        # 语音（P2，默认关）
        self.asr_enabled: bool = os.environ.get("ASR_ENABLED", "false") == "true"

        # ---- 智能体（落地设计 §17.1，蓝图 §13.1）----
        self.travel_agent_mode: bool = os.environ.get("TRAVEL_AGENT_MODE", "true") == "true"
        #: 架构重构灰度开关（重构提示词 §5 Stage 3）：true 走「单一 LangGraph 对话 Agent +
        #: 确定性规划服务」新链路；false（默认）走旧 FSM 主控，行为完全不变，可一键回滚。
        self.agent_v2: bool = os.environ.get("AGENT_V2", "false") == "true"
        self.agent_max_steps: int = int(os.environ.get("TRAVEL_AGENT_MAX_STEPS", "10"))
        self.agent_total_timeout_s: float = float(os.environ.get("TRAVEL_AGENT_TOTAL_TIMEOUT_S", "300"))
        self.agent_solve_timeout_s: float = float(os.environ.get("TRAVEL_SOLVE_TIMEOUT_S", "3"))
        # 上下文压缩（默认关闭，蓝图 §9.3）
        self.context_compression_enabled: bool = os.environ.get("TRAVEL_CONTEXT_COMPRESSION_ENABLED", "false") == "true"
        self.context_compression_trigger_tokens: int = int(os.environ.get("TRAVEL_CONTEXT_COMPRESSION_TRIGGER_TOKENS", "12000"))
        self.context_protected_turns: int = int(os.environ.get("TRAVEL_CONTEXT_PROTECTED_TURNS", "4"))
        # 记忆
        self.memory_enabled_agent: bool = os.environ.get("TRAVEL_MEMORY_ENABLED", "true") == "true"
        self.memory_recall_limit: int = int(os.environ.get("TRAVEL_MEMORY_RECALL_LIMIT", "5"))
        self.conversation_retention_days: int = int(os.environ.get("TRAVEL_CONVERSATION_RETENTION_DAYS", "7"))
        # 抽取上下文限定（app/agent/context_builder.py）：
        # 只给必要状态、按 P0→P6 确定性裁剪，不启用 CompressionService（那要再调一次 LLM）。
        # 默认值保守：2500 字符 / 2 条记忆 / 1 轮短答。
        self.extract_context_max_chars: int = int(os.environ.get("TRAVEL_EXTRACT_CONTEXT_MAX_CHARS", "2500"))
        self.extract_memory_max_items: int = int(os.environ.get("TRAVEL_EXTRACT_MEMORY_MAX_ITEMS", "2"))
        self.extract_previous_turns: int = int(os.environ.get("TRAVEL_EXTRACT_PREVIOUS_TURNS", "1"))
        # 语种重试置信度阈值
        self.locale_retry_confidence: float = float(os.environ.get("TRAVEL_LOCALE_RETRY_CONFIDENCE", "0.7"))
        # 槽位抽取置信度阈值（设计 §5.4：低于该值不静默采用，转追问）
        self.slot_confidence_threshold: float = float(os.environ.get("TRAVEL_SLOT_CONFIDENCE", "0.6"))
        # 多渠道 LLM（可选，蓝图 §13.1；缺省仅 DeepSeek 单渠道）
        self.litellm_model: str = os.environ.get("LITELLM_MODEL", "")
        self.llm1_provider: str = os.environ.get("LLM_1_PROVIDER", "")
        self.llm1_base_url: str = os.environ.get("LLM_1_BASE_URL", "")
        self.llm1_api_key: str = os.environ.get("LLM_1_API_KEY", "")
        self.llm1_models: str = os.environ.get("LLM_1_MODELS", "")
        # 温度（多渠道共用）
        self.llm_temperature: float = float(os.environ.get("LLM_TEMPERATURE", "0.2"))

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() in PRODUCTION_ENVS

    def _check_secret(self) -> None:
        """APP_SECRET 占位符检测：生产拒绝启动；非生产只告警，开发/测试仍可用占位符。"""
        secret = self.app_secret.strip()
        normalized = re.sub(r"[^a-z0-9]", "", secret.lower())
        is_placeholder = normalized.startswith("changeme") or normalized in PLACEHOLDER_SECRETS
        if is_placeholder:
            if self.is_production:
                raise RuntimeError(
                    "APP_SECRET 仍为占位符，生产环境（APP_ENV=prod）拒绝启动。"
                    "请用 python -c \"import secrets; print(secrets.token_urlsafe(32))\" 生成随机值后写入环境变量"
                )
            print("[config] 警告：APP_SECRET 为占位符，仅限本地开发使用", file=sys.stderr)
        elif self.is_production and len(secret) < MIN_SECRET_LEN:
            print(f"[config] 警告：生产环境 APP_SECRET 短于 {MIN_SECRET_LEN} 字节，建议更换为随机值", file=sys.stderr)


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
