"""coresight-g — settings (env-driven)."""
import logging
import os
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("uvicorn.error")

_env_file = f".env.{os.getenv('ENV', 'local')}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_env_file, extra="ignore")

    app_name: str = "coresight-g"  # [CUSTOMIZE]
    env: str = "local"

    # Database
    database_url: str = "sqlite:///./local.db"

    # Redis
    redis_url: str = "redis://localhost:6379"

    # Prometheus (관측 데이터 계층 — GPU/HW 메트릭·알람 조회)
    prometheus_url: str = "http://localhost:9090"

    # Loki (로그 수집·검색 — PRD P1)
    loki_url: str = "http://localhost:3100"

    # OpenTelemetry 트레이스 (PRD P1 — 자체 수집 파이프라인 관측)
    otel_enabled: bool = False
    otel_exporter_otlp_endpoint: str = "http://localhost:4318"
    otel_service_name: str = "coresight-g-api"
    jaeger_url: str = "http://localhost:16686"  # 조회 API (trace-monitor addon 사용)

    # Alertmanager webhook 수신 (PRD P0 알림 채널)
    alert_webhook_token: str = "coresight-webhook-token"  # docker-compose.yml alertmanager 와 같은 env 사용
    notify_webhook_url: str = ""  # 설정 시 수신 알람을 외부 채널(webhook)로 중계

    # Auth
    jwt_secret_key: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    # 로그인 실패 제한 — 같은 IP+계정이 창(초) 안에서 N회 실패하면 429 (0 이하 = 제한 없음)
    login_max_failures: int = 10
    login_failure_window_sec: int = 300

    # Claude API (Orchestrator + Domain Agents)
    anthropic_api_key: str = ""
    orchestrator_model: str = "claude-sonnet-4-6"
    domain_agent_model: str = "claude-haiku-4-5-20251001"

    # OpenAI (선택)
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Google Gemini (선택)
    google_api_key: str = ""
    google_model: str = "gemini-1.5-flash"

    # Ollama (로컬 LLM 폴백)
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"

    # CORS
    cors_origins: list[str] = ["http://localhost:4100"]

    # Setup Wizard
    setup_completed: bool = False

    # Default admin (첫 구동 시 시드) — 미설정 시 생성 안 함
    default_admin_user_id: str | None = None
    default_admin_password: str | None = None

    # MCP URL 외부 노출 호스트 (Docker/NAT 환경에서 host IP 명시)
    mcp_host: str = ""

    # Standalone Agent (F12)
    agent_standalone: bool = False
    agent_key: str = ""
    agent_port: int = 8001
    agent_base_url: str = "http://localhost:8001"
    agent_expose_protocol: str = ""  # "a2a,mcp" or ""


# 플레이스홀더 JWT 키를 허용하는 개발 환경 — 그 외 ENV 는 모두 운영으로 간주
_DEV_ENVS = {"local", "dev", "development"}
# 코드 기본값 + .env.example / 문서에 공개된 예시 값
_PLACEHOLDER_JWT_KEYS = {
    "",
    "change-me",
    "change-me-in-production",
    "change_me_32_chars_minimum",
    "your-32-char-random-secret-here",
    "<32자 이상 랜덤>",
}


# 저장소에 공개된 Alertmanager webhook 토큰 예시 값
_PLACEHOLDER_WEBHOOK_TOKENS = {"", "coresight-webhook-token"}


def _check_placeholder(s: Settings, name: str, value: str, placeholders: set[str]) -> None:
    """공개된 플레이스홀더 시크릿 차단 — 개발 환경은 경고, 그 외는 기동 실패."""
    # docker --env-file 은 인라인 주석을 값에 포함하므로 " #" 이후는 제외하고 비교
    if value.split(" #", 1)[0].strip().lower() not in placeholders:
        return
    if s.env.strip().lower() not in _DEV_ENVS:
        raise RuntimeError(
            f"{name} 가 플레이스홀더 값입니다 (ENV={s.env}). "
            "`openssl rand -hex 32` 등으로 생성한 값을 설정한 뒤 다시 기동하세요."
        )
    logger.warning("[config] %s 가 플레이스홀더 값입니다 — 개발 환경에서만 허용됩니다", name)


def check_jwt_secret(s: Settings) -> None:
    _check_placeholder(s, "JWT_SECRET_KEY", s.jwt_secret_key, _PLACEHOLDER_JWT_KEYS)


def check_webhook_token(s: Settings) -> None:
    _check_placeholder(s, "ALERT_WEBHOOK_TOKEN", s.alert_webhook_token, _PLACEHOLDER_WEBHOOK_TOKENS)


# .env.example 에 공개된 기본 관리자 비밀번호
_PLACEHOLDER_ADMIN_PASSWORDS = {"admin123!", "change_me"}


def check_default_admin(s: Settings) -> None:
    """기본 관리자를 새로 만들 때 공개된 예시 비밀번호 차단 — 개발 환경은 경고, 그 외는 기동 실패."""
    if (s.default_admin_password or "").split(" #", 1)[0].strip().lower() not in _PLACEHOLDER_ADMIN_PASSWORDS:
        return
    if s.env.strip().lower() not in _DEV_ENVS:
        raise RuntimeError(
            f"DEFAULT_ADMIN_PASSWORD 가 공개된 예시 값입니다 (ENV={s.env}). "
            "다른 값으로 바꾸거나, 비워 두고 Setup Wizard 로 관리자를 만드세요."
        )
    logger.warning("[config] DEFAULT_ADMIN_PASSWORD 가 예시 값입니다 — 개발 환경에서만 허용됩니다")


settings = Settings()
check_jwt_secret(settings)
check_webhook_token(settings)
