"""
config.py — Single source of truth for all application settings.
All values come from environment variables (or .env file).
"""

from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # ── Database ──────────────────────────────────────────────────────────────
    database_url: str = "postgresql://autoanno:autoanno@localhost:5432/autoanno"

    # ── Redis / RQ ────────────────────────────────────────────────────────────
    redis_url: str = "redis://localhost:6379/0"

    # ── Frame extraction ──────────────────────────────────────────────────────
    frame_output_dir: Path = Path("data/frames")
    frame_interval_sec: float = 5.0

    # ── Embedder ──────────────────────────────────────────────────────────────
    ssl_checkpoint: Path = Path("checkpoints/efficientnet_b4.pth")
    ssl_embedding_dim: int = 1792

    # ── FAISS ─────────────────────────────────────────────────────────────────
    faiss_index_path: Path = Path("checkpoints/faiss.index")

    def ensure_dirs(self) -> None:
        """Create required directories if they don't exist."""
        self.frame_output_dir.mkdir(parents=True, exist_ok=True)
        self.faiss_index_path.parent.mkdir(parents=True, exist_ok=True)


# Singleton — import this everywhere
settings = Settings()
settings.ensure_dirs()
