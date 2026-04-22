"""
services/training_service.py — Export annotations to YOLO format and train YOLOv8-nano.

Flow:
  1. Load manually annotated frames + bboxes from DB
  2. Export to YOLO dataset structure (images/ + labels/ + data.yaml)
  3. Fine-tune YOLOv8-nano on exported dataset
  4. Copy best.pt to checkpoints/yolo_<video_id>/best.pt
  5. Save model path to DB
"""

from __future__ import annotations

import shutil
import time
import yaml
from pathlib import Path

from providers.base import BaseDBProvider
from config import settings


class TrainingService:
    """Exports annotations and trains YOLOv8-nano on manually labeled frames."""

    def __init__(self, db: BaseDBProvider) -> None:
        self._db = db

    async def train(
        self,
        video_id: str,
        epochs: int = 50,
        imgsz: int = 640,
        patience: int = 10,
        batch: int = 8,
    ) -> str:
        """
        Full training pipeline.

        Returns:
            Path to the best.pt checkpoint.
        """
        t0 = time.time()
        print(f"\n[Training] ── Starting YOLOv8 training for video_id={video_id} ──")
        print(f"[Training]   epochs={epochs}  imgsz={imgsz}  patience={patience}  batch={batch}")

        # ── Step 1: Load annotated frames ─────────────────────────────────────
        print("[Training] Step 1/4 — Loading annotated frames from DB...")
        annotated = await self._db.get_annotated_frames(video_id)

        if not annotated:
            raise ValueError(
                "No manually annotated frames found. "
                "Annotate at least a few sampled frames first."
            )

        labels = await self._db.get_unique_labels(video_id)
        class_map = {label: idx for idx, label in enumerate(sorted(labels))}
        print(f"[Training]   → {len(annotated)} annotated frames | "
              f"{len(class_map)} classes: {list(class_map.keys())}")

        # ── Step 2: Export to YOLO dataset format ─────────────────────────────
        print("[Training] Step 2/4 — Exporting to YOLO dataset format...")
        dataset_dir = Path("data") / "yolo_datasets" / video_id
        self._export_yolo_dataset(dataset_dir, annotated, class_map, labels)
        data_yaml = dataset_dir / "data.yaml"
        print(f"[Training]   → Dataset written to {dataset_dir}")
        print(f"[Training]   → data.yaml: {data_yaml}")

        # ── Step 3: Train YOLOv8 ──────────────────────────────────────────────
        print("[Training] Step 3/4 — Fine-tuning YOLOv8-nano (this takes a while)...")
        print("[Training]   → Progress is shown below by Ultralytics:\n")

        try:
            from ultralytics import YOLO
        except ImportError:
            raise RuntimeError(
                "ultralytics not installed. Run: pip install ultralytics"
            )

        model = YOLO("yolov8n.pt")   # pretrained COCO nano as starting point
        results = model.train(
            data=str(data_yaml),
            epochs=epochs,
            imgsz=imgsz,
            patience=patience,
            batch=batch,
            project="runs/detect",
            name=f"yolo_{video_id[:8]}",
            exist_ok=True,
            verbose=True,
        )

        # ── Step 4: Copy checkpoint to stable location ────────────────────────
        print("\n[Training] Step 4/4 — Saving best checkpoint...")
        best_src = Path(results.save_dir) / "weights" / "best.pt"
        dest_dir = Path("checkpoints") / f"yolo_{video_id}"
        dest_dir.mkdir(parents=True, exist_ok=True)
        best_dst = dest_dir / "best.pt"
        shutil.copy2(best_src, best_dst)

        await self._db.update_video_yolo_path(video_id, str(best_dst))

        elapsed = time.time() - t0
        print(f"[Training] ✓ Done in {elapsed/60:.1f} min | checkpoint: {best_dst}")
        return str(best_dst)

    # ── Export helpers ────────────────────────────────────────────────────────

    def _export_yolo_dataset(
        self,
        dataset_dir: Path,
        annotated: list,
        class_map: dict[str, int],
        labels: list[str],
    ) -> None:
        """Write images + labels + data.yaml in YOLOv8 format."""
        img_dir = dataset_dir / "images" / "train"
        lbl_dir = dataset_dir / "labels" / "train"
        img_dir.mkdir(parents=True, exist_ok=True)
        lbl_dir.mkdir(parents=True, exist_ok=True)

        for frame, bboxes in annotated:
            # Copy image
            src = Path(frame.file_path)
            dst_img = img_dir / src.name
            shutil.copy2(src, dst_img)

            # Write label file
            dst_lbl = lbl_dir / (src.stem + ".txt")
            lines = []
            for ann in bboxes:
                cls_id = class_map.get(ann.label, 0)
                # Convert top-left (x,y,w,h) → center (cx,cy,w,h)
                cx = ann.x + ann.w / 2
                cy = ann.y + ann.h / 2
                lines.append(f"{cls_id} {cx:.6f} {cy:.6f} {ann.w:.6f} {ann.h:.6f}")
            dst_lbl.write_text("\n".join(lines))

        # Write data.yaml
        sorted_labels = [k for k, _ in sorted(class_map.items(), key=lambda x: x[1])]
        data_yaml = {
            "path": str(dataset_dir.resolve()),
            "train": "images/train",
            "val": "images/train",    # small dataset — use train as val too
            "nc": len(class_map),
            "names": sorted_labels,
        }
        (dataset_dir / "data.yaml").write_text(yaml.dump(data_yaml))
