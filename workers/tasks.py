"""
workers/tasks.py — RQ task functions.

These are plain Python functions (no FastAPI deps).
They are called by the RQ worker process.
Each task gets its own DB connection.
"""

from __future__ import annotations

import sys
from pathlib import Path

# ── Ensure project root is on sys.path ────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import asyncio
import traceback
import time

from config import settings
from dependencies import get_embedder, get_vector_store, get_frame_extractor
from providers.db.postgres import PostgresProvider
from services.annotation_service import AnnotationService
from services.sampling_service import SamplingService
from services.training_service import TrainingService
from services.auto_annotate_service import AutoAnnotateService


def process_video_task(video_id: str) -> dict:
    """
    RQ task: full pipeline for one video/image-sequence.
    Called by the worker after a video is uploaded.
    Uses asyncio.run() — safe for Python 3.10+ in a fresh worker process.
    """

    async def _pipeline():
        t0 = time.time()
        db = PostgresProvider(settings.database_url)
        embedder = get_embedder()
        vector_store = get_vector_store()
        service = AnnotationService(db, embedder, vector_store)

        await db.connect()
        try:
            print(f"[Task] Starting pipeline for video_id={video_id}")
            await db.update_video_status(video_id, "processing")

            # Load video record
            video = await db.get_video(video_id)
            if not video:
                raise ValueError(f"Video not found in DB: {video_id}")
            print(f"[Task] Source: {video.source_path} | interval={video.interval_sec}s")

            # ── Step 1: Extract frames ─────────────────────────────────────────
            t1 = time.time()
            print(f"[Task] Step 1/4 — Extracting frames...")
            extractor = get_frame_extractor(video.source_path)
            frames = extractor.extract(video.source_path, video.interval_sec)

            if not frames:
                raise ValueError("No frames could be extracted from source")

            print(f"[Task] Extracted {len(frames)} frames in {time.time()-t1:.1f}s")

            # ── Step 2–4: Save → Embed → Index ────────────────────────────────
            await service.process_video(video_id, frames)

            elapsed = time.time() - t0
            print(f"[Task] ✓ Done! {len(frames)} frames in {elapsed:.1f}s total")
            return {"status": "done", "frame_count": len(frames), "elapsed_sec": round(elapsed, 1)}

        except Exception as exc:
            print(f"[Task] ✗ FAILED: {exc}")
            traceback.print_exc()
            await db.update_video_status(video_id, "failed", error_msg=str(exc))
            raise
        finally:
            await db.disconnect()

    return asyncio.run(_pipeline())


# ── Phase 2: Farthest Point Sampling ──────────────────────────────────────────

def run_sampling_task(video_id: str) -> dict:
    """
    RQ task: Select diverse frames via Farthest Point Sampling.
    Marks selected frames as is_sampled=TRUE in DB.
    """

    async def _sampling():
        db = PostgresProvider(settings.database_url)
        service = SamplingService(db)
        await db.connect()
        try:
            selected_ids = await service.sample_video(video_id)
            return {"status": "done", "sampled_count": len(selected_ids)}
        except Exception as exc:
            print(f"[SamplingTask] ✗ FAILED: {exc}")
            traceback.print_exc()
            raise
        finally:
            await db.disconnect()

    return asyncio.run(_sampling())


# ── Phase 4: YOLOv8 Training ───────────────────────────────────────────────────

def train_yolo_task(
    video_id: str,
    epochs: int = 50,
    batch: int = 8,
) -> dict:
    """
    RQ task: Export annotations to YOLO format and fine-tune YOLOv8-nano.
    Saves best.pt to checkpoints/yolo_<video_id>/best.pt.
    """

    async def _training():
        db = PostgresProvider(settings.database_url)
        service = TrainingService(db)
        await db.connect()
        try:
            model_path = await service.train(
                video_id, epochs=epochs, batch=batch
            )
            return {"status": "done", "model_path": model_path}
        except Exception as exc:
            print(f"[TrainTask] ✗ FAILED: {exc}")
            traceback.print_exc()
            raise
        finally:
            await db.disconnect()

    return asyncio.run(_training())


# ── Phase 5: Auto-Annotation ──────────────────────────────────────────────────

def auto_annotate_task(
    video_id: str,
    min_confidence: float = 0.25,
) -> dict:
    """
    RQ task: Run trained YOLO on all frames, save results as source='auto'.
    Only saves boxes above min_confidence threshold.
    """

    async def _auto():
        db = PostgresProvider(settings.database_url)
        service = AutoAnnotateService(db)
        await db.connect()
        try:
            result = await service.annotate(video_id, min_confidence=min_confidence)
            return result
        except Exception as exc:
            print(f"[AutoAnnotateTask] ✗ FAILED: {exc}")
            traceback.print_exc()
            raise
        finally:
            await db.disconnect()

    return asyncio.run(_auto())
