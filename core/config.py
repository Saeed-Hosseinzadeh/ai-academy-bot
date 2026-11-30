"""
core/config.py

Application settings loaded from environment variables / .env file.
"""
from __future__ import annotations

import os
from dotenv import load_dotenv

load_dotenv()

from functools import lru_cache
from typing import List, Optional

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_prefix="",
    )

    # -----------------------------------------------------------------------
    # Telegram
    # -----------------------------------------------------------------------
    BOT_TOKEN: str
    CHANNEL_INVITE_URL: str = ""
    REQUIRED_CHANNEL: str = ""

    # -----------------------------------------------------------------------
    # Proxy Settings
    # -----------------------------------------------------------------------
    TELEGRAM_PROXY: Optional[str] = None
    ZIBAL_PROXY: Optional[str] = None

    # -----------------------------------------------------------------------
    # Database
    # -----------------------------------------------------------------------
    DATABASE_URL: str

    # -----------------------------------------------------------------------
    # Redis
    # -----------------------------------------------------------------------
    REDIS_URL: str = "redis://localhost:6379/0"

    # -----------------------------------------------------------------------
    # Admins
    # -----------------------------------------------------------------------
    ADMIN_IDS: List[int] = []

    @field_validator("ADMIN_IDS", mode="before")
    @classmethod
    def parse_admin_ids(cls, value: object) -> List[int]:
        if isinstance(value, list):
            return [int(v) for v in value]
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return []
            if value.startswith("["):
                import json
                parsed = json.loads(value)
                return [int(v) for v in parsed]
            return [int(v.strip()) for v in value.split(",") if v.strip()]
        raise ValueError(f"ADMIN_IDS must be a list or string, got {type(value)}")

    # -----------------------------------------------------------------------
    # Webhook & Domain Settings
    # -----------------------------------------------------------------------
    BASE_URL: str = ""  # e.g. https://yourdomain.com
    WEBHOOK_URL: str = ""
    WEBHOOK_PATH: str = "/webhook"

    @field_validator("BASE_URL", "WEBHOOK_URL", "ZIBAL_CALLBACK_URL", mode="before")
    @classmethod
    def strip_trailing_slash(cls, value: object) -> object:
        """جلوگیری از دوبل شدن اسلش در آدرس‌ها"""
        if isinstance(value, str):
            return value.rstrip("/")
        return value

    # -----------------------------------------------------------------------
    # Security & Misc
    # -----------------------------------------------------------------------
    SECRET_KEY: str = ""
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"

    # -----------------------------------------------------------------------
    # Payment Gateways
    # -----------------------------------------------------------------------
    TRON_WALLET_ADDRESS: str = os.getenv("TRON_WALLET_ADDRESS", "")
    WEBHOOK_PORT: int = 8080
    TRON_API_KEY: Optional[str] = None
    USDT_CONTRACT_ADDRESS: str = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
    ZIBAL_MERCHANT: str = ""
    ZIBAL_CALLBACK_URL: str = ""

    # -----------------------------------------------------------------------
    # Validation
    # -----------------------------------------------------------------------
    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if not value:
            raise ValueError("DATABASE_URL must not be empty.")
        if not (
            value.startswith("postgresql+asyncpg")
            or value.startswith("sqlite+aiosqlite")
        ):
            raise ValueError(
                "DATABASE_URL must use an async driver "
                "(e.g. 'postgresql+asyncpg://...' or 'sqlite+aiosqlite://...')."
            )
        return value

    @model_validator(mode="after")
    def validate_webhook_config(self) -> "Settings":
        if self.is_webhook_mode:
            if not self.WEBHOOK_PATH.startswith("/"):
                raise ValueError("WEBHOOK_PATH must start with '/'.")
            if not self.SECRET_KEY:
                raise ValueError(
                    "SECRET_KEY must be set when running in webhook mode."
                )
        return self

    @property
    def is_webhook_mode(self) -> bool:
        return bool(self.WEBHOOK_URL and self.WEBHOOK_URL.startswith("https://"))


settings = Settings()