"""
services/auto_annotate_service.py — Run trained YOLOv8 on all frames.

Saves results as source='auto' annotations with YOLOv8 confidence scores.
Only saves boxes above min_confidence (default 0.25).
The UI confidence slider filters further at display time.
"""

from __future__ import annotations

import time
from pathlib import Path

from tqdm import tqdm

from providers.base import BaseDBProvider, BBox


class AutoAnnotateService:
    """Runs a trained YOLOv8 model on every frame of a video."""

    def __init__(self, db: BaseDBProvider) -> None:
        self._db = db

    async def annotate(
        self,
        video_id: str,
        min_confidence: float = 0.25,
    ) -> dict:
        """
        Auto-annotate all frames for a video.

        Args:
            video_id       : target video UUID
            min_confidence : only save boxes above this threshold (0–1)

        Returns:
            Summary dict with frame_count, annotation_count, skipped_count.
        """
        t0 = time.time()
        print(f"\n[AutoAnnotate] ── Starting for video_id={video_id} ──")
        print(f"[AutoAnnotate]   min_confidence threshold = {min_confidence}")

        # ── Step 1: Load video + verify model ─────────────────────────────────
        video = await self._db.get_video(video_id)
        if not video:
            raise ValueError(f"Video not found: {video_id}")

        if not video.yolo_model_path or not Path(video.yolo_model_path).exists():
            raise ValueError(
                "No trained YOLO model found for this video. "
                "Run training first (Phase 4)."
            )

        print(f"[AutoAnnotate] Step 1/4 — Loading model: {video.yolo_model_path}")
        try:
            from ultralytics import YOLO
        except ImportError:
            raise RuntimeError("ultralytics not installed. Run: pip install ultralytics")

        model = YOLO(video.yolo_model_path)
        class_names = model.names   # {0: 'car', 1: 'person', ...}
        print(f"[AutoAnnotate]   → Model loaded | classes: {list(class_names.values())}")

        # ── Step 2: Clear old auto-annotations ────────────────────────────────
        print("[AutoAnnotate] Step 2/4 — Clearing previous auto-annotations...")
        deleted = await self._db.delete_auto_annotations(video_id)
        print(f"[AutoAnnotate]   → Removed {deleted} stale auto-annotations")

        # ── Step 3: Load all frames ────────────────────────────────────────────
        print("[AutoAnnotate] Step 3/4 — Loading frame list...")
        frames = await self._db.get_frames(video_id)
        print(f"[AutoAnnotate]   → {len(frames)} frames to process")

        # ── Step 4: Run inference on each frame ────────────────────────────────
        print("[AutoAnnotate] Step 4/4 — Running inference...")

        total_annotations = 0
        skipped_frames = 0

        bar = tqdm(
            frames,
            desc="[AutoAnnotate] Frames",
            unit="frame",
            colour="yellow",
        )

        for frame in bar:
            if not Path(frame.file_path).exists():
                skipped_frames += 1
                bar.set_postfix({"skipped": skipped_frames, "annots": total_annotations})
                continue

            # Run YOLO inference (no grad, single image)
            results = model.predict(
                frame.file_path,
                conf=min_confidence,   # filter at inference time too
                verbose=False,         # suppress per-frame ultralytics logs
            )

            bboxes = []
            for box in results[0].boxes:
                cls_id    = int(box.cls)
                label     = class_names.get(cls_id, str(cls_id))
                conf      = float(box.conf)
                x1, y1, x2, y2 = box.xyxyn[0].tolist()   # normalized coords

                # Convert from xyxy to xywh (top-left + width/height)
                x = x1
                y = y1
                w = x2 - x1
                h = y2 - y1

                bboxes.append(BBox(
                    label=label,
                    x=round(x, 6),
                    y=round(y, 6),
                    w=round(w, 6),
                    h=round(h, 6),
                    confidence=round(conf, 4),
                    source="auto",
                ))

            if bboxes:
                await self._db.save_annotations_bulk(frame.id, bboxes)
                total_annotations += len(bboxes)

            bar.set_postfix({
                "annots": total_annotations,
                "skip": skipped_frames,
            })

        elapsed = time.time() - t0
        print(f"\n[AutoAnnotate] ✓ Done in {elapsed:.1f}s")
        print(f"[AutoAnnotate]   → {len(frames)} frames processed")
        print(f"[AutoAnnotate]   → {total_annotations} auto-annotations created")
        print(f"[AutoAnnotate]   → {skipped_frames} frames skipped (file not found)")

        return {
            "frame_count":       len(frames),
            "annotation_count":  total_annotations,
            "skipped_count":     skipped_frames,
            "elapsed_sec":       round(elapsed, 1),
        }
