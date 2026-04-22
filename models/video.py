"""
models/video.py — Pydantic request/response schemas for videos.
"""

from __future__ import annotations

from typing import Optional
from pydantic import BaseModel


class VideoUploadRequest(BaseModel):
    source_path: str                    # absolute path on server
    name: Optional[str] = None          # defaults to filename
    interval_sec: float = 5.0           # extract one frame every N seconds


class VideoResponse(BaseModel):
    id: str
    name: str
    source_path: str
    input_type: str
    status: str
    interval_sec: float
    frame_count: Optional[int] = None
    error_msg: Optional[str] = None
    yolo_model_path: Optional[str] = None


class JobEnqueuedResponse(BaseModel):
    job_id: str
    video_id: str
    message: str = "Processing started"


class JobStatusResponse(BaseModel):
    job_id: str
    status: str                         # queued / started / finished / failed
    result: Optional[dict] = None
    error: Optional[str] = None
