"""Service configuration loaded from env vars (see .env.example)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---- Server ----
    port: int = 8088
    log_level: Literal["debug", "info", "warning", "error"] = "info"
    allowed_origins: str = "*"

    # ---- Auth (Node ↔ this service) ----
    iobonzai_browser_service_key: str = Field(..., min_length=8)

    # ---- Azure Playwright ----
    playwright_service_url: str = Field(...)
    playwright_service_access_token: str = Field(..., min_length=10)
    playwright_service_os: Literal["linux", "windows"] = "linux"

    # ---- LiteLLM defaults (per-request values override) ----
    litellm_base_url: str | None = None
    litellm_api_key: str | None = None

    # ---- Safety / limits ----
    browser_run_timeout_s: int = 600
    browser_max_steps_hard_cap: int = 40
    browser_default_allowed_domains: str = ""
    browser_blocked_hosts: str = (
        "localhost,127.0.0.1,169.254.169.254,metadata.google.internal"
    )
    browser_screenshot_max_dim: int = 1280
    browser_screenshot_quality: int = 70

    # ---- Convenience accessors ----
    @property
    def allowed_origins_list(self) -> list[str]:
        raw = (self.allowed_origins or "").strip()
        if not raw or raw == "*":
            return ["*"]
        return [s.strip() for s in raw.split(",") if s.strip()]

    @property
    def default_allowed_domains_list(self) -> list[str]:
        raw = (self.browser_default_allowed_domains or "").strip()
        if not raw:
            return []
        return [s.strip().lower() for s in raw.split(",") if s.strip()]

    @property
    def blocked_hosts_list(self) -> list[str]:
        raw = (self.browser_blocked_hosts or "").strip()
        if not raw:
            return []
        return [s.strip().lower() for s in raw.split(",") if s.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
