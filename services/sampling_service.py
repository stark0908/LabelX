"""
services/sampling_service.py — Farthest Point Sampling on frame embeddings.

Selects the N most visually diverse frames from a video so users annotate
a small representative set rather than all frames.
"""

from __future__ import annotations

import time
import numpy as np
from tqdm import tqdm

from providers.base import BaseDBProvider


def farthest_point_sampling(
    embeddings: np.ndarray,
    n_samples: int,
    verbose: bool = True,
) -> list[int]:
    """
    Greedy Farthest Point Sampling on L2-normalized embeddings.

    Args:
        embeddings : (N, D) float32 array, should be L2-normalized.
        n_samples  : how many points to select.
        verbose    : show tqdm progress bar.

    Returns:
        List of integer indices into `embeddings`.
    """
    N = len(embeddings)
    n_samples = min(n_samples, N)

    # Start from index 0 (deterministic; shuffle externally for randomness)
    selected = [0]

    # distances[i] = distance from embeddings[i] to its nearest selected point
    # Initialize to infinity so the first update always writes
    distances = np.full(N, np.inf, dtype=np.float32)

    bar = tqdm(
        range(n_samples - 1),
        desc="[FPS] Selecting diverse frames",
        unit="frame",
        disable=not verbose,
        colour="cyan",
    )

    for _ in bar:
        last = embeddings[selected[-1]]               # (D,)
        # Squared L2 distances from last selected to all points
        d = np.sum((embeddings - last) ** 2, axis=1)  # (N,)
        distances = np.minimum(distances, d)           # keep nearest
        next_idx = int(np.argmax(distances))           # farthest from all selected
        selected.append(next_idx)
        bar.set_postfix({"farthest_dist": f"{distances[next_idx]:.4f}"})

    return selected


class SamplingService:
    """Selects representative frames using FPS and marks them in the DB."""

    def __init__(self, db: BaseDBProvider) -> None:
        self._db = db

    async def sample_video(self, video_id: str) -> list[str]:
        """
        Run FPS on all embeddings for video_id.
        Marks selected frames as is_sampled=TRUE in DB.

        Returns list of selected frame UUIDs.
        """
        t0 = time.time()
        print(f"\n[Sampling] ── Starting for video_id={video_id} ──")

        # Step 1: Load embeddings from DB
        print("[Sampling] Step 1/3 — Loading embeddings from DB...")
        frame_ids, embeddings = await self._db.get_embeddings_for_video(video_id)

        if len(frame_ids) == 0:
            raise ValueError(
                "No embeddings found. Run the processing task first "
                "(video status must be 'done')."
            )

        n_total = len(frame_ids)
        n_samples = max(int(0.1 * n_total), 50)
        n_samples = min(n_samples, n_total)          # can't select more than we have

        print(f"[Sampling]   → {n_total} frames loaded | will select {n_samples} "
              f"({n_samples/n_total*100:.1f}%)")

        # Step 2: Run FPS
        print("[Sampling] Step 2/3 — Running Farthest Point Sampling...")
        t1 = time.time()
        selected_indices = farthest_point_sampling(embeddings, n_samples, verbose=True)
        selected_ids = [frame_ids[i] for i in selected_indices]
        print(f"[Sampling]   → FPS done in {time.time()-t1:.2f}s | "
              f"{len(selected_ids)} frames selected")

        # Step 3: Mark in DB
        print("[Sampling] Step 3/3 — Marking frames as sampled in DB...")
        await self._db.mark_sampled(selected_ids)

        elapsed = time.time() - t0
        print(f"[Sampling] ✓ Complete in {elapsed:.2f}s — "
              f"{len(selected_ids)} frames ready for annotation")

        return selected_ids
