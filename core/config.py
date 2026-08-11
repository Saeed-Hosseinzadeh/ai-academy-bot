from typing import List, Union, Any
from pydantic import computed_field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    BOT_TOKEN: str
    ADMIN_IDS: Union[str, List[int]]
    REQUIRED_CHANNEL_ID: str | int

    DB_HOST: str
    DB_PORT: int = 5432
    DB_NAME: str
    DB_USER: str
    DB_PASS: str

    REDIS_URL: str = "redis://localhost:6379/0"

    ZIBAL_MERCHANT: str
    ZIBAL_CALLBACK_URL: str
    TRON_WALLET_ADDRESS: str
    TRONGRID_API_KEY: str | None = None

    @field_validator("ADMIN_IDS", mode="before")
    @classmethod
    def parse_admin_ids(cls, v: Any) -> List[int]:
        if isinstance(v, str):
            v_clean = v.strip().strip("[]'\"")
            if not v_clean:
                return [143601116]

            parsed = []
            for x in v_clean.split(","):
                item = x.strip().strip("'\"")
                if item:
                    try:
                        parsed.append(int(item))
                    except ValueError:
                        pass
            return parsed or [143601116]

        if isinstance(v, (list, tuple, set)):
            return [int(x) for x in v] if v else [143601116]

        return [143601116]

    @computed_field
    @property
    def DATABASE_URL(self) -> str:
        return f"postgresql+asyncpg://example:example@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


config = Settings()