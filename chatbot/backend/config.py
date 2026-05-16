from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


CHATBOT_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=CHATBOT_DIR / ".env", extra="ignore")

    anthropic_api_key: str
    parent_approval_code: str
    github_token: str = ""

    session_budget_usd: float = 5.00
    total_budget_usd: float = 100.00

    model_id: str = "claude-opus-4-7"
    max_tokens: int = 1024

    host: str = "127.0.0.1"
    port: int = 8000
    access_token: str = ""

    @property
    def workspace_dir(self) -> Path:
        return CHATBOT_DIR / "workspace"

    @property
    def audit_dir(self) -> Path:
        return CHATBOT_DIR / "audit"

    @property
    def frontend_dir(self) -> Path:
        return CHATBOT_DIR / "frontend"


settings = Settings()
