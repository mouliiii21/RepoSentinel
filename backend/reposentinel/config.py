"""Runtime configuration. Every tunable value comes from the environment or `.env`."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Application settings.

    The `.env` path is absolute so that the CLI, the API server and the tests all read the
    same file no matter which directory they are started from.
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    groq_api_key: SecretStr | None = None
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "openai/gpt-oss-120b"
    llm_fallback_model: str = "qwen/qwen3.8-27b,openai/gpt-oss-20b"
    llm_reasoning_effort: str | None = "low"
    llm_timeout_s: float = Field(default=45, gt=0)

    github_token: SecretStr | None = None

    max_repo_size_mb: int = Field(default=50, gt=0)
    max_file_kb: int = Field(default=100, gt=0)
    max_packages: int = Field(default=60, gt=0)
    pypi_concurrency: int = Field(default=8, gt=0)

    http_timeout_s: float = Field(default=15, gt=0)
    clone_timeout_s: float = Field(default=60, gt=0)
    analyzer_timeout_s: float = Field(default=90, gt=0)

    budget_plan_steps: int = Field(default=10, gt=0)
    budget_tool_calls: int = Field(default=25, gt=0)
    budget_llm_calls: int = Field(default=40, gt=0)
    budget_retries_per_step: int = Field(default=2, ge=0)
    budget_replans: int = Field(default=2, ge=0)
    budget_wall_s: float = Field(default=300, gt=0)

    runs_dir: Path = PROJECT_ROOT / "runs"
    max_concurrent_runs: int = Field(default=2, gt=0)
    log_level: str = "INFO"

    @property
    def llm_models(self) -> list[str]:
        """The main model followed by the fallbacks, in the order they are tried."""
        fallbacks = [name.strip() for name in self.llm_fallback_model.split(",")]
        return list(dict.fromkeys([self.llm_model, *filter(None, fallbacks)]))

    @field_validator("groq_api_key", "github_token", "llm_reasoning_effort", mode="before")
    @classmethod
    def _blank_means_unset(cls, value: object) -> object:
        """Treat `GITHUB_TOKEN=` as absent. An empty bearer token makes GitHub return 401."""
        if isinstance(value, str) and not value.strip():
            return None
        return value


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, read once."""
    return Settings()
