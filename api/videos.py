"""
api/videos.py — Video upload and management routes.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from redis import Redis
from rq import Queue

from config import settings
from dependencies import get_db
from models.video import VideoResponse, JobEnqueuedResponse, JobStatusResponse
from providers.base import BaseDBProvider

router = APIRouter(prefix="/api/videos", tags=["videos"])


def _get_redis() -> Redis:
    return Redis.from_url(settings.redis_url)


@router.post("/upload-file", response_model=JobEnqueuedResponse)
async def upload_video_file(
    file: UploadFile = File(...),
    interval_sec: float = Form(5.0),
    db: BaseDBProvider = Depends(get_db),
):
    """Upload a video file from the browser. Saves to disk, enqueues processing."""
    # Save uploaded file
    upload_dir = Path("data/uploads")
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest = upload_dir / file.filename

    content = await file.read()
    dest.write_bytes(content)

    return await _enqueue(
        db,
        source_path=str(dest),
        name=file.filename,
        interval_sec=interval_sec,
    )


@router.post("/upload-path", response_model=JobEnqueuedResponse)
async def upload_by_path(
    source_path: str = Form(...),
    name: str = Form(None),
    interval_sec: float = Form(5.0),
    db: BaseDBProvider = Depends(get_db),
):
    """Register a video or image folder by path (already on server disk)."""
    p = Path(source_path)
    if not p.exists():
        raise HTTPException(status_code=404, detail=f"Path not found: {source_path}")

    return await _enqueue(
        db,
        source_path=source_path,
        name=name or p.name,
        interval_sec=interval_sec,
    )


async def _enqueue(
    db: BaseDBProvider,
    source_path: str,
    name: str,
    interval_sec: float,
) -> JobEnqueuedResponse:
    p = Path(source_path)
    input_type = "image_sequence" if p.is_dir() else "video"

    video = await db.create_video(
        name=name,
        source_path=source_path,
        input_type=input_type,
        interval_sec=interval_sec,
    )

    q = Queue(connection=_get_redis())
    from workers.tasks import process_video_task
    job = q.enqueue(process_video_task, video.id, job_timeout=3600)

    return JobEnqueuedResponse(job_id=job.id, video_id=video.id)


@router.get("/", response_model=list[VideoResponse])
async def list_videos(db: BaseDBProvider = Depends(get_db)):
    """List all videos ordered by creation date (newest first)."""
    videos = await db.list_videos()
    return [VideoResponse(**v.__dict__) for v in videos]


@router.get("/{video_id}", response_model=VideoResponse)
async def get_video(video_id: str, db: BaseDBProvider = Depends(get_db)):
    video = await db.get_video(video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    return VideoResponse(**video.__dict__)


@router.get("/{video_id}/frames")
async def get_frames(
    video_id: str,
    sampled_only: bool = False,
    max_confidence: float | None = None,
    db: BaseDBProvider = Depends(get_db),
):
    """
    Return frame metadata for a video.

    Query params:
      sampled_only=true       → only FPS-selected frames (Phase 2 onward)
      max_confidence=0.5      → frames with auto-annotation below threshold (review mode)
    """
    if max_confidence is not None:
        frames = await db.get_frames_below_confidence(video_id, max_confidence)
    elif sampled_only:
        frames = await db.get_sampled_frames(video_id)
    else:
        frames = await db.get_frames(video_id)
    return [f.__dict__ for f in frames]


# ── Phase 2: Sample diverse frames ────────────────────────────────────────────

@router.post("/{video_id}/sample")
async def sample_frames(video_id: str, db: BaseDBProvider = Depends(get_db)):
    """
    Trigger Farthest Point Sampling to select diverse frames for annotation.
    Returns job_id to poll for completion.
    """
    video = await db.get_video(video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    if video.status != "done":
        raise HTTPException(
            status_code=400,
            detail=f"Video must be fully processed first. Current status: {video.status}",
        )

    from workers.tasks import run_sampling_task
    q = Queue(connection=_get_redis())
    job = q.enqueue(run_sampling_task, video_id, job_timeout=300)

    return {"job_id": job.id, "video_id": video_id, "message": "Sampling queued"}


# ── Phase 4: Train YOLOv8 ─────────────────────────────────────────────────────

@router.post("/{video_id}/train")
async def train_model(
    video_id: str,
    epochs: int = 50,
    batch: int = 8,
    db: BaseDBProvider = Depends(get_db),
):
    """
    Trigger YOLOv8-nano training on the manually annotated frames.
    Returns job_id to poll for completion.
    """
    video = await db.get_video(video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")

    # Verify there are annotated frames
    annotated = await db.get_annotated_frames(video_id)
    if not annotated:
        raise HTTPException(
            status_code=400,
            detail="No manually annotated frames found. Annotate sampled frames first.",
        )

    labels = await db.get_unique_labels(video_id)
    if len(labels) < 1:
        raise HTTPException(
            status_code=400,
            detail="No labels found. Add at least one label to your annotations.",
        )

    from workers.tasks import train_yolo_task
    q = Queue(connection=_get_redis())
    job = q.enqueue(train_yolo_task, video_id, epochs, batch, job_timeout=14400)

    return {
        "job_id":          job.id,
        "video_id":        video_id,
        "annotated_frames": len(annotated),
        "classes":         labels,
        "message":         f"Training queued ({epochs} epochs)",
    }


# ── Phase 5: Auto-Annotate ────────────────────────────────────────────────────

@router.post("/{video_id}/auto-annotate")
async def auto_annotate(
    video_id: str,
    min_confidence: float = 0.25,
    db: BaseDBProvider = Depends(get_db),
):
    """
    Run the trained YOLO model on all frames to generate auto-annotations.
    Only saves boxes above min_confidence threshold.
    """
    video = await db.get_video(video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    if not video.yolo_model_path:
        raise HTTPException(
            status_code=400,
            detail="No trained model found. Run training first.",
        )

    from workers.tasks import auto_annotate_task
    q = Queue(connection=_get_redis())
    job = q.enqueue(
        auto_annotate_task, video_id, min_confidence, job_timeout=7200
    )

    return {
        "job_id":         job.id,
        "video_id":       video_id,
        "min_confidence": min_confidence,
        "message":        "Auto-annotation queued",
    }
