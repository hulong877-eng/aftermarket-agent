"""全局配置：启动即校验，缺关键项直接退出。"""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

VALID_MODES = {"all", "gateway", "chat", "agent", "ticket", "order", "knowledge", "worker"}
WEAK_SECRETS = {"changeme", "secret", "dev", "test", "password"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    app_mode: str = Field(default="all")
    database_url: str
    database_rw_url: str = ""
    require_rw_url: int = 0
    redis_url: str = "redis://redis:6379/0"
    jwt_secret: str = Field(min_length=16)
    jwt_ttl_seconds: int = 900
    refresh_ttl_seconds: int = 604800
    log_level: str = "INFO"
    request_timeout_s: float = 30.0
    internal_token: str = Field(min_length=32)
    payment_mock_secret: str = Field(min_length=16)
    chat_async: int = 0
    order_url: str = "http://order:8000"
    ticket_url: str = "http://ticket:8000"
    chroma_url: str = "http://chroma:8000"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    hf_home: str = "/hf-cache"
    knowledge_grpc_port: int = 50051
    knowledge_warm: int = 1

    @field_validator("app_mode")
    @classmethod
    def _mode(cls, v: str) -> str:
        if v not in VALID_MODES:
            raise ValueError(f"app_mode 必须是 {sorted(VALID_MODES)} 之一")
        return v

    @field_validator("jwt_secret")
    @classmethod
    def _secret(cls, v: str) -> str:
        if v.upper().startswith("CHANGE_ME") or v.lower() in WEAK_SECRETS or len(set(v)) < 8:
            raise ValueError("jwt_secret 仍是占位符或太弱，请使用至少 32 字节的随机串")
        return v

    @field_validator("internal_token")
    @classmethod
    def _internal(cls, v: str) -> str:
        if v.upper().startswith("CHANGE_ME") or v.lower() in WEAK_SECRETS or len(set(v)) < 8:
            raise ValueError("internal_token 仍是占位符或太弱，请使用至少 32 字节的随机串")
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
