"""Application settings loaded from environment / .env file."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Recall AI ──────────────────────────────────────────────
    recall_api_key: str = ""
    recall_region: str = "ap-northeast-1"  # Tokyo

    # ── Google Gemini ─────────────────────────────────────────
    google_api_key: str = ""

    # ── OpenAI ──────────────────────────────────────────────
    openai_api_key: str = ""

    # ── Webhook server ─────────────────────────────────────────
    webhook_base_url: str = "https://localhost"
    webhook_port: int = 8080

    # ── Bot ────────────────────────────────────────────────────
    bot_name: str = "Alex"
    recordings_dir: Path = Path("./recordings")

    @property
    def recall_base_url(self) -> str:
        """Recall API base URL derived from the selected region."""
        return f"https://{self.recall_region}.recall.ai"

    @property
    def webhook_transcription_url(self) -> str:
        return f"{self.webhook_base_url}/webhook/transcription"

    @property
    def webhook_bot_status_url(self) -> str:
        return f"{self.webhook_base_url}/webhook/bot-status"


settings = Settings()
