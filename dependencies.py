"""
dependencies.py — FastAPI dependency injection wiring.

╔══════════════════════════════════════════════════════╗
║  TO SWAP A PROVIDER: edit ONLY this file.            ║
║  No other file needs to change.                      ║
╚══════════════════════════════════════════════════════╝
"""

from __future__ import annotations

from functools import lru_cache

from config import settings
from providers.base import BaseDBProvider, BaseEmbedder, BaseFrameExtractor, BaseVectorStore
from providers.db.postgres import PostgresProvider
from providers.embedder.efficientnet_b4 import EfficientNetB4Embedder
from providers.frame_extractor.ffmpeg_video import FFmpegVideoExtractor
from providers.frame_extractor.image_folder import ImageFolderExtractor
from providers.vector_store.faiss_flat import FAISSFlatStore


# ── Singletons (loaded once at startup) ──────────────────────────────────────

@lru_cache(maxsize=1)
def get_embedder() -> BaseEmbedder:
    """EfficientNet-B4 embedder. Loads checkpoint once."""
    return EfficientNetB4Embedder(
        checkpoint_path=str(settings.ssl_checkpoint),
    )


@lru_cache(maxsize=1)
def get_vector_store() -> BaseVectorStore:
    """FAISS FlatL2 index. Loads from disk if exists."""
    return FAISSFlatStore(
        index_path=str(settings.faiss_index_path),
        dim=settings.ssl_embedding_dim,
    )


# ── Per-request providers ─────────────────────────────────────────────────────

def get_db() -> BaseDBProvider:
    """Returns the shared DB pool (connected at app startup)."""
    from main import db_provider      # avoid circular import
    return db_provider


def get_frame_extractor(source_path: str) -> BaseFrameExtractor:
    """
    Auto-selects the right extractor based on the source path.
    Video file → FFmpegVideoExtractor
    Directory  → ImageFolderExtractor
    """
    video_ext = FFmpegVideoExtractor()
    folder_ext = ImageFolderExtractor()

    if folder_ext.supports(source_path):
        return folder_ext
    if video_ext.supports(source_path):
        return video_ext
    raise ValueError(f"No extractor found for: {source_path}")
