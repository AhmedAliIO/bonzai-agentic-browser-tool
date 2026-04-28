"""Wire schemas. The /run request shape is the contract with BrowserUse.js."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class RunRequest(BaseModel):
    """Inbound payload from the LibreChat side."""

    task: str = Field(..., min_length=5, max_length=4000)
    start_url: str | None = None
    allowed_domains: list[str] | None = None
    max_steps: int = Field(default=15, ge=1, le=200)
    sensitive_data: dict[str, str] | None = None
    use_vision: bool = True

    # LLM routing — the calling agent's model is reused (Path A decision).
    model: str = Field(..., min_length=1)
    litellm_base_url: str | None = None
    litellm_api_key: str | None = None

    # Attribution / cost tracking.
    run_id: str = Field(..., min_length=1, max_length=200)
    user_id: str | None = None
    conversation_id: str | None = None

    @field_validator("allowed_domains")
    @classmethod
    def _normalise_allowed_domains(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        return [d.strip().lower() for d in v if d and d.strip()]


# ---- SSE event payloads ----------------------------------------------------
# Each is serialized as a single `data: {json}\n\n` SSE frame.

class StepEvent(BaseModel):
    event: Literal["step"] = "step"
    step: int
    action: str
    reasoning: str | None = None
    url: str | None = None
    page_title: str | None = Field(default=None, alias="pageTitle")
    screenshot_url: str | None = Field(default=None, alias="screenshotUrl")

    model_config = {"populate_by_name": True}


class ResultEvent(BaseModel):
    """Per-page artifact for the existing search-result UI."""

    event: Literal["result"] = "result"
    url: str
    page_title: str | None = Field(default=None, alias="pageTitle")
    snippet: str | None = None
    content: str | None = None
    highlights: list[str] | None = None
    screenshot_url: str | None = Field(default=None, alias="screenshotUrl")

    model_config = {"populate_by_name": True}


class CompleteEvent(BaseModel):
    event: Literal["complete"] = "complete"
    output: str
    total_steps: int = Field(alias="totalSteps")
    duration_ms: int = Field(alias="durationMs")

    model_config = {"populate_by_name": True}


class ErrorEvent(BaseModel):
    event: Literal["error"] = "error"
    message: str
