"""
providers/frame_extractor/ffmpeg_video.py
Extracts frames from a video file at a fixed time interval using FFmpeg.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np
from tqdm import tqdm

from providers.base import BaseFrameExtractor, Frame

# Video file extensions this extractor supports
VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv", ".webm", ".flv", ".wmv"}


class FFmpegVideoExtractor(BaseFrameExtractor):
    """
    Uses FFmpeg subprocess to extract frames at a fixed interval.
    Falls back to OpenCV if FFmpeg is not available.
    """

    def supports(self, source_path: str) -> bool:
        return Path(source_path).suffix.lower() in VIDEO_EXTENSIONS

    def extract(self, source_path: str, interval_sec: float) -> list[Frame]:
        """Extract one frame every `interval_sec` seconds from the video."""
        source = Path(source_path)
        if not source.exists():
            raise FileNotFoundError(f"Video not found: {source_path}")

        # Try FFmpeg first, fall back to OpenCV
        try:
            return self._extract_ffmpeg(source_path, interval_sec)
        except (FileNotFoundError, subprocess.SubprocessError):
            return self._extract_opencv(source_path, interval_sec)

    # ── FFmpeg implementation ──────────────────────────────────────────────────

    def _extract_ffmpeg(self, source_path: str, interval_sec: float) -> list[Frame]:
        """Use ffmpeg -vf fps= to extract frames; stream real-time progress via -progress pipe."""
        fps = 1.0 / interval_sec
        frames: list[Frame] = []

        # ── Get video duration so we know expected frame count ─────────────────
        duration_sec = self._probe_duration(source_path)
        expected = int(duration_sec / interval_sec) + 1 if duration_sec else None

        with tempfile.TemporaryDirectory() as tmpdir:
            out_pattern = os.path.join(tmpdir, "frame_%06d.jpg")

            # -progress pipe:1  → FFmpeg writes key=value stats to stdout every ~0.5s
            # -nostats           → suppress the default stderr progress line
            # -loglevel error    → keep stderr clean (only real errors)
            cmd = [
                "ffmpeg",
                "-i", source_path,
                "-vf", f"fps={fps}",
                "-q:v", "2",
                "-y",
                "-progress", "pipe:1",
                "-nostats",
                "-loglevel", "error",
                out_pattern,
            ]

            bar = tqdm(
                total=expected,
                desc="[Extract] FFmpeg frames",
                unit="frame",
                colour="green",
                dynamic_ncols=True,
            )

            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            last_frame = 0
            for line in proc.stdout:           # one key=value per line
                line = line.strip()
                if line.startswith("frame="):
                    try:
                        current = int(line.split("=")[1])
                        bar.update(current - last_frame)
                        last_frame = current
                    except ValueError:
                        pass

            proc.wait()
            bar.close()

            if proc.returncode != 0:
                err = proc.stderr.read() if proc.stderr else ""
                raise subprocess.SubprocessError(
                    f"FFmpeg failed (code {proc.returncode}): {err[:200]}"
                )

            # ── Read extracted frames in order ─────────────────────────────────
            frame_files = sorted(Path(tmpdir).glob("frame_*.jpg"))
            print(f"[Extract] Reading {len(frame_files)} JPEG frames from disk...")
            for idx, frame_file in tqdm(
                enumerate(frame_files),
                total=len(frame_files),
                desc="[Extract] Loading frames",
                unit="frame",
                colour="green",
                leave=False,
            ):
                img = cv2.imread(str(frame_file))
                if img is None:
                    continue
                img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                h, w = img_rgb.shape[:2]
                frames.append(Frame(
                    frame_index=idx,
                    file_path="",
                    image=img_rgb,
                    timestamp_sec=round(idx * interval_sec, 3),
                    width=w,
                    height=h,
                ))

        print(f"[Extract] ✓ {len(frames)} frames extracted")
        return frames

    def _probe_duration(self, source_path: str) -> float | None:
        """Use ffprobe to get video duration in seconds."""
        try:
            result = subprocess.run(
                [
                    "ffprobe", "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    source_path,
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            return float(result.stdout.strip())
        except Exception:
            return None

    # ── OpenCV fallback ────────────────────────────────────────────────────────

    def _extract_opencv(self, source_path: str, interval_sec: float) -> list[Frame]:
        """Read frames at fixed intervals using OpenCV VideoCapture (FFmpeg fallback)."""
        cap = cv2.VideoCapture(source_path)
        if not cap.isOpened():
            raise RuntimeError(f"Cannot open video: {source_path}")

        fps_video   = cap.get(cv2.CAP_PROP_FPS) or 25.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        frame_step  = max(1, int(fps_video * interval_sec))
        expected    = (total_frames // frame_step) + 1 if total_frames else None

        frames: list[Frame] = []
        frame_number     = 0
        extracted_index  = 0

        bar = tqdm(
            total=expected,
            desc="[Extract] OpenCV frames",
            unit="frame",
            colour="green",
        )

        while True:
            ret, img = cap.read()
            if not ret:
                break
            if frame_number % frame_step == 0:
                img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                h, w = img_rgb.shape[:2]
                frames.append(Frame(
                    frame_index=extracted_index,
                    file_path="",
                    image=img_rgb,
                    timestamp_sec=round(frame_number / fps_video, 3),
                    width=w,
                    height=h,
                ))
                extracted_index += 1
                bar.update(1)
            frame_number += 1

        bar.close()
        cap.release()
        print(f"[Extract] ✓ {len(frames)} frames extracted (OpenCV fallback)")
        return frames
