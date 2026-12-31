from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_reasoning_effort: str = "low"

    fallback_llm_base_url: str = ""
    fallback_llm_api_key: str = ""
    fallback_llm_model: str = ""
    fallback_llm_reasoning_effort: str = "low"

    database_url: str = "postgresql+asyncpg://atoms:atoms@127.0.0.1:5433/atoms"
    cookie_secure: bool = False
    ip_salt: str = "change-me"
    trusted_proxy: str = ""  # CIDR of the reverse proxy whose X-Forwarded-For is believed

    runs_per_session: int = 10
    runs_per_ip: int = 30
    auto_repairs_per_session: int = 20
    auto_repairs_per_ip: int = 40
    copies_per_ip: int = 30
    restores_per_project: int = 20
    max_active_runs: int = 20
    site_cost_cny: Decimal = Decimal(50)
    keep_model_calls_days: int = 14

    # CNY per million tokens: (input, output). Cached input is charged at the full input price,
    # so the estimate errs on the high side.
    prices: dict[str, tuple[Decimal, Decimal]] = {
        "kimi-k3.1-pro": (Decimal(13), Decimal(68)),
        "kimi-k3.2-flash": (Decimal(2), Decimal(8)),
        "deepseek-flash": (Decimal(2), Decimal(8)),
    }
    default_price: tuple[Decimal, Decimal] = (Decimal(4), Decimal(16))


@lru_cache
def get_settings() -> Settings:
    return Settings()
