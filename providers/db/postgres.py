"""
providers/db/postgres.py — PostgreSQL implementation of BaseDBProvider.
Uses asyncpg for async, high-performance database access.
"""

from __future__ import annotations

import struct
from typing import Optional

import asyncpg
import numpy as np

from providers.base import (
    BaseDBProvider,
    VideoRecord,
    FrameRecord,
    AnnotationRecord,
    Frame,
    BBox,
)


def _pack_embedding(arr: np.ndarray) -> bytes:
    """Convert float32 numpy array to raw bytes."""
    return arr.astype(np.float32).tobytes()


def _unpack_embedding(data: bytes, dim: int) -> np.ndarray:
    """Convert raw bytes back to float32 numpy array."""
    return np.frombuffer(data, dtype=np.float32)


class PostgresProvider(BaseDBProvider):
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._pool: Optional[asyncpg.Pool] = None

    async def connect(self) -> None:
        self._pool = await asyncpg.create_pool(self._dsn, min_size=2, max_size=10)

    async def disconnect(self) -> None:
        if self._pool:
            await self._pool.close()

    def _pool_or_raise(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("DB not connected. Call connect() first.")
        return self._pool

    # ── Videos ────────────────────────────────────────────────────────────────

    async def create_video(
        self,
        name: str,
        source_path: str,
        input_type: str,
        interval_sec: float,
    ) -> VideoRecord:
        row = await self._pool_or_raise().fetchrow(
            """
            INSERT INTO videos (name, source_path, input_type, interval_sec)
            VALUES ($1, $2, $3, $4)
            RETURNING id, name, source_path, input_type, status, interval_sec,
                      frame_count, error_msg, yolo_model_path
            """,
            name, source_path, input_type, interval_sec,
        )
        return self._row_to_video(row)

    async def get_video(self, video_id: str) -> Optional[VideoRecord]:
        row = await self._pool_or_raise().fetchrow(
            """
            SELECT id, name, source_path, input_type, status, interval_sec,
                   frame_count, error_msg, yolo_model_path
            FROM videos WHERE id = $1
            """,
            video_id,
        )
        return self._row_to_video(row) if row else None

    async def list_videos(self) -> list[VideoRecord]:
        rows = await self._pool_or_raise().fetch(
            """
            SELECT id, name, source_path, input_type, status, interval_sec,
                   frame_count, error_msg, yolo_model_path
            FROM videos ORDER BY created_at DESC
            """
        )
        return [self._row_to_video(r) for r in rows]

    async def update_video_status(
        self,
        video_id: str,
        status: str,
        frame_count: Optional[int] = None,
        error_msg: Optional[str] = None,
    ) -> None:
        await self._pool_or_raise().execute(
            """
            UPDATE videos
            SET status = $1, frame_count = COALESCE($2, frame_count),
                error_msg = $3, updated_at = NOW()
            WHERE id = $4
            """,
            status, frame_count, error_msg, video_id,
        )

    # ── Frames ────────────────────────────────────────────────────────────────

    async def save_frames(self, video_id: str, frames: list[Frame]) -> list[str]:
        """Bulk insert frames, return list of UUIDs."""
        pool = self._pool_or_raise()
        rows = await pool.fetch(
            """
            INSERT INTO frames (video_id, frame_index, timestamp_sec, file_path, width, height)
            SELECT $1, d.frame_index, d.timestamp_sec, d.file_path, d.width, d.height
            FROM unnest($2::int[], $3::float8[], $4::text[], $5::int[], $6::int[])
                 AS d(frame_index, timestamp_sec, file_path, width, height)
            RETURNING id
            """,
            video_id,
            [f.frame_index for f in frames],
            [f.timestamp_sec for f in frames],
            [f.file_path for f in frames],
            [f.width for f in frames],
            [f.height for f in frames],
        )
        return [str(r["id"]) for r in rows]

    async def get_frames(self, video_id: str) -> list[FrameRecord]:
        rows = await self._pool_or_raise().fetch(
            """
            SELECT id, video_id, frame_index, timestamp_sec, file_path, width, height, is_sampled
            FROM frames
            WHERE video_id = $1
            ORDER BY frame_index ASC
            """,
            video_id,
        )
        return [self._row_to_frame(r) for r in rows]

    async def get_frame(self, frame_id: str) -> Optional[FrameRecord]:
        row = await self._pool_or_raise().fetchrow(
            """
            SELECT id, video_id, frame_index, timestamp_sec, file_path, width, height, is_sampled
            FROM frames WHERE id = $1
            """,
            frame_id,
        )
        return self._row_to_frame(row) if row else None

    # ── Embeddings ────────────────────────────────────────────────────────────

    async def save_embeddings(
        self,
        frame_ids: list[str],
        embeddings: np.ndarray,
        model_version: str,
    ) -> None:
        dim = embeddings.shape[1]
        pool = self._pool_or_raise()
        await pool.execute(
            """
            INSERT INTO embeddings (frame_id, model_version, dim, vector)
            SELECT d.frame_id::uuid, $1, $2, d.vector
            FROM unnest($3::text[], $4::bytea[])
                 AS d(frame_id, vector)
            ON CONFLICT (frame_id, model_version) DO UPDATE
                SET vector = EXCLUDED.vector
            """,
            model_version,
            dim,
            frame_ids,
            [_pack_embedding(embeddings[i]) for i in range(len(frame_ids))],
        )

    # ── Annotations ───────────────────────────────────────────────────────────

    async def save_annotation(self, frame_id: str, bbox: BBox) -> AnnotationRecord:
        row = await self._pool_or_raise().fetchrow(
            """
            INSERT INTO annotations (frame_id, label, x, y, w, h, confidence, source)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            RETURNING id, frame_id, label, x, y, w, h, confidence, source
            """,
            frame_id, bbox.label, bbox.x, bbox.y, bbox.w, bbox.h,
            bbox.confidence, bbox.source,
        )
        return self._row_to_annotation(row)

    async def get_annotations(self, frame_id: str) -> list[AnnotationRecord]:
        rows = await self._pool_or_raise().fetch(
            """
            SELECT id, frame_id, label, x, y, w, h, confidence, source
            FROM annotations
            WHERE frame_id = $1
            ORDER BY created_at ASC
            """,
            frame_id,
        )
        return [self._row_to_annotation(r) for r in rows]

    async def delete_annotation(self, annotation_id: str) -> bool:
        result = await self._pool_or_raise().execute(
            "DELETE FROM annotations WHERE id = $1", annotation_id
        )
        return result == "DELETE 1"

    async def update_annotation(
        self, annotation_id: str, bbox: BBox
    ) -> Optional[AnnotationRecord]:
        row = await self._pool_or_raise().fetchrow(
            """
            UPDATE annotations
            SET label = $1, x = $2, y = $3, w = $4, h = $5,
                confidence = $6, source = $7
            WHERE id = $8
            RETURNING id, frame_id, label, x, y, w, h, confidence, source
            """,
            bbox.label, bbox.x, bbox.y, bbox.w, bbox.h,
            bbox.confidence, bbox.source, annotation_id,
        )
        return self._row_to_annotation(row) if row else None

    # ── Sampling (Phase 2) ─────────────────────────────────────────────────────

    async def get_embeddings_for_video(
        self, video_id: str
    ) -> tuple[list[str], np.ndarray]:
        """Load all embeddings for a video. Returns (frame_ids, (N, dim) array)."""
        rows = await self._pool_or_raise().fetch(
            """
            SELECT f.id AS frame_id, e.vector, e.dim
            FROM frames f
            JOIN embeddings e ON e.frame_id = f.id
            WHERE f.video_id = $1
            ORDER BY f.frame_index ASC
            """,
            video_id,
        )
        if not rows:
            return [], np.empty((0, 1792), dtype=np.float32)

        frame_ids = [str(r["frame_id"]) for r in rows]
        dim = rows[0]["dim"]
        vectors = np.stack(
            [np.frombuffer(r["vector"], dtype=np.float32) for r in rows]
        )  # (N, dim)
        return frame_ids, vectors

    async def mark_sampled(self, frame_ids: list[str]) -> None:
        """Set is_sampled=TRUE on the given frame IDs."""
        await self._pool_or_raise().execute(
            "UPDATE frames SET is_sampled = TRUE WHERE id = ANY($1::uuid[])",
            frame_ids,
        )

    async def get_sampled_frames(self, video_id: str) -> list[FrameRecord]:
        rows = await self._pool_or_raise().fetch(
            """
            SELECT id, video_id, frame_index, timestamp_sec, file_path, width, height, is_sampled
            FROM frames
            WHERE video_id = $1 AND is_sampled = TRUE
            ORDER BY frame_index ASC
            """,
            video_id,
        )
        return [self._row_to_frame(r) for r in rows]

    # ── Training / Auto-annotation (Phases 4–5) ────────────────────────────────

    async def get_unique_labels(self, video_id: str) -> list[str]:
        rows = await self._pool_or_raise().fetch(
            """
            SELECT DISTINCT a.label
            FROM annotations a
            JOIN frames f ON f.id = a.frame_id
            WHERE f.video_id = $1 AND a.source = 'manual'
            ORDER BY a.label
            """,
            video_id,
        )
        return [r["label"] for r in rows]

    async def get_annotated_frames(
        self, video_id: str
    ) -> list[tuple[FrameRecord, list[AnnotationRecord]]]:
        """Frames with at least one manual annotation, grouped."""
        frame_rows = await self._pool_or_raise().fetch(
            """
            SELECT DISTINCT f.id, f.video_id, f.frame_index, f.timestamp_sec,
                            f.file_path, f.width, f.height, f.is_sampled
            FROM frames f
            JOIN annotations a ON a.frame_id = f.id
            WHERE f.video_id = $1 AND a.source = 'manual'
            ORDER BY f.frame_index ASC
            """,
            video_id,
        )
        result = []
        for fr in frame_rows:
            frame = self._row_to_frame(fr)
            ann_rows = await self._pool_or_raise().fetch(
                """
                SELECT id, frame_id, label, x, y, w, h, confidence, source
                FROM annotations
                WHERE frame_id = $1 AND source = 'manual'
                """,
                fr["id"],
            )
            anns = [self._row_to_annotation(a) for a in ann_rows]
            result.append((frame, anns))
        return result

    async def update_video_yolo_path(self, video_id: str, path: str) -> None:
        await self._pool_or_raise().execute(
            "UPDATE videos SET yolo_model_path = $1 WHERE id = $2",
            path, video_id,
        )

    async def delete_auto_annotations(self, video_id: str) -> int:
        result = await self._pool_or_raise().execute(
            """
            DELETE FROM annotations
            WHERE frame_id IN (
                SELECT id FROM frames WHERE video_id = $1
            ) AND source = 'auto'
            """,
            video_id,
        )
        # result is like "DELETE 142"
        return int(result.split()[1]) if result else 0

    async def get_frames_below_confidence(
        self, video_id: str, threshold: float
    ) -> list[FrameRecord]:
        rows = await self._pool_or_raise().fetch(
            """
            SELECT DISTINCT f.id, f.video_id, f.frame_index, f.timestamp_sec,
                            f.file_path, f.width, f.height, f.is_sampled
            FROM frames f
            JOIN annotations a ON a.frame_id = f.id
            WHERE f.video_id = $1
              AND a.source = 'auto'
              AND a.confidence < $2
            ORDER BY f.frame_index ASC
            """,
            video_id, threshold,
        )
        return [self._row_to_frame(r) for r in rows]

    async def save_annotations_bulk(
        self, frame_id: str, bboxes: list[BBox]
    ) -> list[AnnotationRecord]:
        """Bulk insert annotations for one frame (used by auto-annotator)."""
        if not bboxes:
            return []
        pool = self._pool_or_raise()
        rows = await pool.fetch(
            """
            INSERT INTO annotations (frame_id, label, x, y, w, h, confidence, source)
            SELECT $1, d.label, d.x, d.y, d.w, d.h, d.confidence, d.source
            FROM unnest($2::text[], $3::float8[], $4::float8[], $5::float8[],
                        $6::float8[], $7::float8[], $8::text[])
                 AS d(label, x, y, w, h, confidence, source)
            RETURNING id, frame_id, label, x, y, w, h, confidence, source
            """,
            frame_id,
            [b.label      for b in bboxes],
            [b.x          for b in bboxes],
            [b.y          for b in bboxes],
            [b.w          for b in bboxes],
            [b.h          for b in bboxes],
            [b.confidence for b in bboxes],
            [b.source     for b in bboxes],
        )
        return [self._row_to_annotation(r) for r in rows]

    # ── Helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _row_to_video(row) -> VideoRecord:
        return VideoRecord(
            id=str(row["id"]),
            name=row["name"],
            source_path=row["source_path"],
            input_type=row["input_type"],
            status=row["status"],
            interval_sec=row["interval_sec"],
            frame_count=row["frame_count"],
            error_msg=row["error_msg"],
            yolo_model_path=row.get("yolo_model_path"),
        )

    @staticmethod
    def _row_to_frame(row) -> FrameRecord:
        return FrameRecord(
            id=str(row["id"]),
            video_id=str(row["video_id"]),
            frame_index=row["frame_index"],
            file_path=row["file_path"],
            timestamp_sec=row["timestamp_sec"],
            width=row["width"],
            height=row["height"],
            is_sampled=row.get("is_sampled", False) or False,
        )

    @staticmethod
    def _row_to_annotation(row) -> AnnotationRecord:
        return AnnotationRecord(
            id=str(row["id"]),
            frame_id=str(row["frame_id"]),
            label=row["label"],
            x=row["x"],
            y=row["y"],
            w=row["w"],
            h=row["h"],
            confidence=row["confidence"],
            source=row["source"],
        )
