"""Cấu hình trung tâm cho hệ thống vận hành 100% Offline."""

from pathlib import Path
from urllib.parse import quote_plus

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    app_name: str = "Hệ thống Ứng dụng AI Phân tích Nhật ký và Hỗ trợ Xử lý Sự cố"
    app_env: str = "development"
    offline_mode: bool = True

    postgres_user: str = "ailog_admin"
    postgres_password: str = "ailog_local_dev_pwd"
    postgres_db: str = "ailog_incident_db"
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_window_ttl_seconds: int = 7200

    models_dir: Path = PROJECT_ROOT / "models"
    knowledge_base_dir: Path = PROJECT_ROOT / "knowledge_base"
    runbooks_dir: Path = PROJECT_ROOT / "knowledge_base" / "runbooks"
    frontend_dir: Path = PROJECT_ROOT / "frontend"
    service_topology_file: Path = PROJECT_ROOT / "config" / "service_topology.yaml"
    drain_state_file: Path = PROJECT_ROOT / "data" / "drain3_state.bin"
    anomaly_model_file: Path = PROJECT_ROOT / "models" / "anomaly_iforest.joblib"
    error_classifier_model_file: Path = (
        PROJECT_ROOT / "models" / "error_classifier_lgbm.joblib"
    )
    llm_enabled: bool = True
    llm_model_file: Path = PROJECT_ROOT / "models" / "qwen2.5-1.5b-instruct-q4_k_m.gguf"
    llm_n_ctx: int = 4096
    llm_n_threads: int = 4
    llm_max_tokens: int = 768
    llm_temperature: float = 0.2
    llm_timeout_seconds: float = 180.0
    llm_top_k_chunks: int = 4

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator(
        "models_dir",
        "knowledge_base_dir",
        "runbooks_dir",
        "frontend_dir",
        "service_topology_file",
        "drain_state_file",
        "anomaly_model_file",
        "error_classifier_model_file",
        "llm_model_file",
        mode="after",
    )
    @classmethod
    def _resolve_project_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            return (PROJECT_ROOT / value).resolve()
        return value.resolve()

    @property
    def database_url(self) -> str:
        encoded_user = quote_plus(self.postgres_user)
        encoded_pwd = quote_plus(self.postgres_password)
        return (
            f"postgresql+psycopg://{encoded_user}:{encoded_pwd}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def redis_url(self) -> str:
        return f"redis://{self.redis_host}:{self.redis_port}/0"


settings = Settings()
