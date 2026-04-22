"""
models/annotation.py — Pydantic schemas for frames and annotations.
"""

from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, Field


class FrameResponse(BaseModel):
    id: str
    video_id: str
    frame_index: int
    timestamp_sec: Optional[float] = None
    file_path: str
    width: Optional[int] = None
    height: Optional[int] = None


class BBoxRequest(BaseModel):
    label: str = "object"
    x: float = Field(..., ge=0.0, le=1.0, description="Normalized x [0,1]")
    y: float = Field(..., ge=0.0, le=1.0, description="Normalized y [0,1]")
    w: float = Field(..., ge=0.0, le=1.0, description="Normalized width [0,1]")
    h: float = Field(..., ge=0.0, le=1.0, description="Normalized height [0,1]")
    confidence: float = Field(1.0, ge=0.0, le=1.0)
    source: str = "manual"


class AnnotationResponse(BaseModel):
    id: str
    frame_id: str
    label: str
    x: float
    y: float
    w: float
    h: float
    confidence: float
    source: str
