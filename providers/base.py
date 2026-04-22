"""
providers/base.py — Abstract provider interfaces.

MODULAR CONTRACT: Every other module imports ONLY from this file.
To swap an implementation, change dependencies.py only.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional
import numpy as np


# ── Data-transfer objects (shared across providers) ───────────────────────────

@dataclass
class Frame:
    frame_index: int
    file_path: str
    image: Optional[np.ndarray] = field(default=None, repr=False)  # HxWxC uint8
    timestamp_sec: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None


@dataclass
class BBox:
    label: str
    x: float        # normalized [0, 1]
    y: float
    w: float
    h: float
    confidence: float = 1.0
    source: str = "manual"


@dataclass
class VideoRecord:
    id: str
    name: str
    source_path: str
    input_type: str         # 'video' | 'image_sequence'
    status: str
    interval_sec: float
    frame_count: Optional[int] = None
    error_msg: Optional[str] = None
    yolo_model_path: Optional[str] = None


@dataclass
class FrameRecord:
    id: str
    video_id: str
    frame_index: int
    file_path: str
    timestamp_sec: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    is_sampled: bool = False


@dataclass
class AnnotationRecord:
    id: str
    frame_id: str
    label: str
    x: float
    y: float
    w: float
    h: float
    confidence: float
    source: str


# ── Provider interfaces ────────────────────────────────────────────────────────

class BaseFrameExtractor(ABC):
    """Extracts frames from a video file or image folder at a fixed interval."""

    @abstractmethod
    def extract(self, source_path: str, interval_sec: float) -> list[Frame]:
        """
        Returns a list of Frame objects (with .image populated as np.ndarray).
        source_path: path to video file OR image folder.
        interval_sec: extract one frame every N seconds (ignored for image folders).
        """
        ...

    @abstractmethod
    def supports(self, source_path: str) -> bool:
        """Return True if this extractor can handle the given source."""
        ...


class BaseEmbedder(ABC):
    """Generates embeddings from frame images using the SSL model."""

    @abstractmethod
    def embed(self, images: list[np.ndarray]) -> np.ndarray:
        """
        images: list of HxWxC uint8 numpy arrays
        returns: (N, embedding_dim) float32 numpy array, L2-normalized
        """
        ...

    @property
    @abstractmethod
    def model_version(self) -> str:
        """Unique string identifier for this model (e.g. 'efficientnet_b4_v1')."""
        ...

    @property
    @abstractmethod
    def embedding_dim(self) -> int:
        """Dimension of the output embedding."""
        ...


class BaseDBProvider(ABC):
    """Async PostgreSQL data access layer."""

    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def disconnect(self) -> None: ...

    # Videos
    @abstractmethod
    async def create_video(
        self,
        name: str,
        source_path: str,
        input_type: str,
        interval_sec: float,
    ) -> VideoRecord: ...

    @abstractmethod
    async def get_video(self, video_id: str) -> Optional[VideoRecord]: ...

    @abstractmethod
    async def list_videos(self) -> list[VideoRecord]: ...

    @abstractmethod
    async def update_video_status(
        self,
        video_id: str,
        status: str,
        frame_count: Optional[int] = None,
        error_msg: Optional[str] = None,
    ) -> None: ...

    # Frames
    @abstractmethod
    async def save_frames(
        self, video_id: str, frames: list[Frame]
    ) -> list[str]: ...   # returns list of frame UUIDs

    @abstractmethod
    async def get_frames(self, video_id: str) -> list[FrameRecord]: ...

    @abstractmethod
    async def get_frame(self, frame_id: str) -> Optional[FrameRecord]: ...

    # Embeddings
    @abstractmethod
    async def save_embeddings(
        self,
        frame_ids: list[str],
        embeddings: np.ndarray,
        model_version: str,
    ) -> None: ...

    # Annotations
    @abstractmethod
    async def save_annotation(
        self, frame_id: str, bbox: BBox
    ) -> AnnotationRecord: ...

    @abstractmethod
    async def get_annotations(self, frame_id: str) -> list[AnnotationRecord]: ...

    @abstractmethod
    async def delete_annotation(self, annotation_id: str) -> bool: ...

    @abstractmethod
    async def update_annotation(
        self, annotation_id: str, bbox: BBox
    ) -> Optional[AnnotationRecord]: ...

    # ── Sampling (Phase 2) ─────────────────────────────────────────────────────

    @abstractmethod
    async def get_embeddings_for_video(
        self, video_id: str
    ) -> tuple[list[str], np.ndarray]:
        """Returns (frame_ids, embeddings array (N, dim)) for FPS sampling."""
        ...

    @abstractmethod
    async def mark_sampled(self, frame_ids: list[str]) -> None:
        """Mark frames as selected by FPS (is_sampled=TRUE)."""
        ...

    @abstractmethod
    async def get_sampled_frames(self, video_id: str) -> list[FrameRecord]:
        """Return only frames where is_sampled=TRUE."""
        ...

    # ── Training / Auto-annotation (Phases 4–5) ────────────────────────────────

    @abstractmethod
    async def get_unique_labels(self, video_id: str) -> list[str]:
        """Distinct annotation labels for a video (used for YOLO class map)."""
        ...

    @abstractmethod
    async def get_annotated_frames(
        self, video_id: str
    ) -> list[tuple[FrameRecord, list[AnnotationRecord]]]:
        """Frames that have at least one manual annotation, with their annotations."""
        ...

    @abstractmethod
    async def update_video_yolo_path(self, video_id: str, path: str) -> None:
        """Store the path to the trained YOLOv8 best.pt checkpoint."""
        ...

    @abstractmethod
    async def delete_auto_annotations(self, video_id: str) -> int:
        """Delete all source='auto' annotations for a video. Returns count deleted."""
        ...

    @abstractmethod
    async def get_frames_below_confidence(
        self, video_id: str, threshold: float
    ) -> list[FrameRecord]:
        """Frames that have ≥1 auto-annotation with confidence < threshold."""
        ...

    @abstractmethod
    async def save_annotations_bulk(
        self, frame_id: str, bboxes: list[BBox]
    ) -> list[AnnotationRecord]:
        """Bulk insert multiple annotations for one frame (auto-annotation)."""
        ...


class BaseVectorStore(ABC):
    """Embedding index for similarity search."""

    @abstractmethod
    def add(self, ids: list[str], embeddings: np.ndarray) -> None:
        """Add embeddings to the index. ids are UUID strings of frame records."""
        ...

    @abstractmethod
    def search(self, query: np.ndarray, top_k: int = 5) -> list[tuple[str, float]]:
        """
        Returns list of (frame_id, distance) tuples, sorted by distance ascending.
        """
        ...

    @abstractmethod
    def save(self) -> None:
        """Persist index to disk."""
        ...

    @abstractmethod
    def load(self) -> None:
        """Load index from disk."""
        ...

    @property
    @abstractmethod
    def size(self) -> int:
        """Number of vectors currently indexed."""
        ...
