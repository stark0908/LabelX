"""
api/annotations.py — Frame image serving and bounding box annotation routes.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from dependencies import get_db
from models.annotation import BBoxRequest, AnnotationResponse, FrameResponse
from providers.base import BaseDBProvider, BBox

router = APIRouter(tags=["annotations"])


# ── Frame image serving ───────────────────────────────────────────────────────

@router.get("/api/frames/{frame_id}/image")
async def get_frame_image(frame_id: str, db: BaseDBProvider = Depends(get_db)):
    """Stream the raw JPEG for a frame."""
    frame = await db.get_frame(frame_id)
    if not frame:
        raise HTTPException(status_code=404, detail="Frame not found")

    path = Path(frame.file_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Frame image file missing on disk")

    return FileResponse(str(path), media_type="image/jpeg")


@router.get("/api/frames/{frame_id}", response_model=FrameResponse)
async def get_frame(frame_id: str, db: BaseDBProvider = Depends(get_db)):
    frame = await db.get_frame(frame_id)
    if not frame:
        raise HTTPException(status_code=404, detail="Frame not found")
    return FrameResponse(**frame.__dict__)


# ── Annotations ───────────────────────────────────────────────────────────────

@router.get("/api/frames/{frame_id}/annotations", response_model=list[AnnotationResponse])
async def get_annotations(frame_id: str, db: BaseDBProvider = Depends(get_db)):
    """Get all bounding box annotations for a frame."""
    annots = await db.get_annotations(frame_id)
    return [AnnotationResponse(**a.__dict__) for a in annots]


@router.post("/api/frames/{frame_id}/annotations", response_model=AnnotationResponse)
async def create_annotation(
    frame_id: str,
    body: BBoxRequest,
    db: BaseDBProvider = Depends(get_db),
):
    """Save a new bounding box annotation for a frame."""
    # Verify frame exists
    frame = await db.get_frame(frame_id)
    if not frame:
        raise HTTPException(status_code=404, detail="Frame not found")

    bbox = BBox(
        label=body.label,
        x=body.x, y=body.y, w=body.w, h=body.h,
        confidence=body.confidence,
        source=body.source,
    )
    annot = await db.save_annotation(frame_id, bbox)
    return AnnotationResponse(**annot.__dict__)


@router.put("/api/annotations/{annotation_id}", response_model=AnnotationResponse)
async def update_annotation(
    annotation_id: str,
    body: BBoxRequest,
    db: BaseDBProvider = Depends(get_db),
):
    """Update an existing annotation (e.g., after user drags/resizes a box)."""
    bbox = BBox(
        label=body.label,
        x=body.x, y=body.y, w=body.w, h=body.h,
        confidence=body.confidence,
        source=body.source,
    )
    annot = await db.update_annotation(annotation_id, bbox)
    if not annot:
        raise HTTPException(status_code=404, detail="Annotation not found")
    return AnnotationResponse(**annot.__dict__)


@router.delete("/api/annotations/{annotation_id}")
async def delete_annotation(
    annotation_id: str,
    db: BaseDBProvider = Depends(get_db),
):
    """Delete a bounding box annotation."""
    deleted = await db.delete_annotation(annotation_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Annotation not found")
    return {"deleted": True, "id": annotation_id}
