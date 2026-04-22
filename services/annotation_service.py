"""
services/annotation_service.py
Orchestrates the full annotation pipeline:
  extract frames → save to disk → embed → index in FAISS → save to DB
"""

from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np
from tqdm import tqdm

from config import settings
from providers.base import BaseDBProvider, BaseEmbedder, BaseVectorStore, Frame, BBox


class AnnotationService:
    def __init__(
        self,
        db: BaseDBProvider,
        embedder: BaseEmbedder,
        vector_store: BaseVectorStore,
    ) -> None:
        self._db = db
        self._embedder = embedder
        self._vs = vector_store

    async def process_video(self, video_id: str, frames: list[Frame]) -> None:
        import time

        # ── Step 2: Save images to disk ───────────────────────────────────────
        t = time.time()
        print(f"[Service] Step 2/4 — Saving {len(frames)} frames to disk...")
        out_dir = settings.frame_output_dir / video_id
        out_dir.mkdir(parents=True, exist_ok=True)

        for frame in tqdm(
            frames,
            desc="[Service] Saving frames",
            unit="frame",
            colour="blue",
        ):
            path = out_dir / f"{frame.frame_index:06d}.jpg"
            if frame.image is not None:
                cv2.imwrite(str(path), cv2.cvtColor(frame.image, cv2.COLOR_RGB2BGR))
            frame.file_path = str(path)
        print(f"[Service]   → Saved in {time.time()-t:.1f}s")

        # ── Step 3: Insert frame records into DB ──────────────────────────────
        t = time.time()
        print(f"[Service] Step 2b/4 — Inserting frame records into DB...")
        frame_ids = await self._db.save_frames(video_id, frames)
        print(f"[Service]   → {len(frame_ids)} records saved in {time.time()-t:.1f}s")

        # ── Step 3: Generate embeddings ───────────────────────────────────────
        images = [f.image for f in frames if f.image is not None]
        if images:
            t = time.time()
            print(f"[Service] Step 3/4 — Embedding {len(images)} frames (batched)...")
            embeddings = self._embedder.embed(images)
            print(f"[Service]   → Embeddings shape={embeddings.shape} in {time.time()-t:.1f}s")

            # ── Step 4: Save embeddings to DB + FAISS ─────────────────────────
            t = time.time()
            print(f"[Service] Step 4/4 — Saving embeddings + indexing in FAISS...")
            await self._db.save_embeddings(
                frame_ids, embeddings, self._embedder.model_version
            )
            self._vs.add(frame_ids, embeddings)
            self._vs.save()
            print(f"[Service]   → Done in {time.time()-t:.1f}s | FAISS size={self._vs.size}")

        # Mark done
        await self._db.update_video_status(
            video_id, "done", frame_count=len(frames)
        )

    async def find_similar_frames(
        self,
        frame_id: str,
        top_k: int = 5,
    ) -> list[tuple[str, float]]:
        """Return top-k most similar frame IDs using FAISS search."""
        # This requires the embedding for frame_id to be in FAISS
        # For now returns empty — implement retrieval path later
        return []
