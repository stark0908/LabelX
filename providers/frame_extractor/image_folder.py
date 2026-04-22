"""
providers/frame_extractor/image_folder.py
Reads an image sequence from a folder (sorted by filename).
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from providers.base import BaseFrameExtractor, Frame

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".tif", ".webp"}


class ImageFolderExtractor(BaseFrameExtractor):
    """Treats a folder of images as a sequence. Each image = one frame."""

    def supports(self, source_path: str) -> bool:
        p = Path(source_path)
        return p.is_dir()

    def extract(self, source_path: str, interval_sec: float) -> list[Frame]:
        """
        interval_sec is ignored for image folders — every image is a frame.
        Files are sorted alphanumerically (e.g. 0001.jpg, 0002.jpg...).
        """
        folder = Path(source_path)
        if not folder.is_dir():
            raise NotADirectoryError(f"Not a directory: {source_path}")

        image_files = sorted(
            f for f in folder.iterdir()
            if f.suffix.lower() in IMAGE_EXTENSIONS
        )
        if not image_files:
            raise ValueError(f"No images found in: {source_path}")

        frames: list[Frame] = []
        for idx, img_path in enumerate(image_files):
            img = cv2.imread(str(img_path))
            if img is None:
                continue
            img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
            h, w = img_rgb.shape[:2]
            frames.append(Frame(
                frame_index=idx,
                file_path="",       # caller sets the final path
                image=img_rgb,
                timestamp_sec=None, # no timestamps for image sequences
                width=w,
                height=h,
            ))

        return frames
