"""
providers/vector_store/faiss_flat.py
FAISS FlatL2 index — exact nearest-neighbour search.

Upgrade path: replace FlatL2 with IndexIVFFlat or IndexHNSWFlat
by changing only this file. The interface stays the same.
"""

from __future__ import annotations

import os
import struct
from pathlib import Path
from typing import Optional

import numpy as np

try:
    import faiss
    FAISS_AVAILABLE = True
except ImportError:
    FAISS_AVAILABLE = False
    print("[VectorStore] WARNING: faiss not installed. `pip install faiss-cpu`")

from providers.base import BaseVectorStore


class FAISSFlatStore(BaseVectorStore):
    """
    In-memory FAISS Flat L2 index with persistence to disk.
    Thread-safe for reads; use a lock for concurrent writes if needed.

    id_map: maps integer FAISS indices → frame UUID strings
    """

    def __init__(self, index_path: str, dim: int = 1792) -> None:
        self._path = Path(index_path)
        self._dim = dim
        self._id_map: list[str] = []        # position i → frame_id string

        if FAISS_AVAILABLE:
            if self._path.exists():
                self.load()
                print(f"[VectorStore] Loaded index ({self.size} vectors) from {self._path}")
            else:
                self._index = faiss.IndexFlatL2(dim)
                print(f"[VectorStore] Created new FlatL2 index (dim={dim})")
        else:
            self._index = None

    def add(self, ids: list[str], embeddings: np.ndarray) -> None:
        if not FAISS_AVAILABLE or self._index is None:
            return
        assert embeddings.shape[0] == len(ids), "ids and embeddings must have same length"
        vecs = embeddings.astype(np.float32)
        self._index.add(vecs)
        self._id_map.extend(ids)

    def search(self, query: np.ndarray, top_k: int = 5) -> list[tuple[str, float]]:
        if not FAISS_AVAILABLE or self._index is None or self._index.ntotal == 0:
            return []
        q = query.astype(np.float32).reshape(1, -1)
        k = min(top_k, self._index.ntotal)
        distances, indices = self._index.search(q, k)
        results = []
        for dist, idx in zip(distances[0], indices[0]):
            if idx < 0 or idx >= len(self._id_map):
                continue
            results.append((self._id_map[idx], float(dist)))
        return results

    def save(self) -> None:
        if not FAISS_AVAILABLE or self._index is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        faiss.write_index(self._index, str(self._path))
        # Save id_map sidecar file
        sidecar = self._path.with_suffix(".ids")
        sidecar.write_text("\n".join(self._id_map))

    def load(self) -> None:
        if not FAISS_AVAILABLE:
            return
        self._index = faiss.read_index(str(self._path))
        sidecar = self._path.with_suffix(".ids")
        if sidecar.exists():
            content = sidecar.read_text().strip()
            self._id_map = content.split("\n") if content else []

    @property
    def size(self) -> int:
        if not FAISS_AVAILABLE or self._index is None:
            return 0
        return self._index.ntotal
