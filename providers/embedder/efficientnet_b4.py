"""
providers/embedder/efficientnet_b4.py
EfficientNet-B4 based embedder.

USAGE:
  1. Train: python providers/embedder/train_ssl.py
  2. Inference: Embedder is loaded automatically at worker startup
               from settings.ssl_checkpoint.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np
import torch
import torch.nn as nn
from torchvision import models, transforms
from PIL import Image

from providers.base import BaseEmbedder


class EfficientNetB4Embedder(BaseEmbedder):
    """
    EfficientNet-B4 feature extractor.
    Removes the classification head and returns the penultimate layer (dim=1792).
    Loads weights from checkpoint if available, else uses ImageNet pretrained.
    """

    MODEL_VERSION = "efficientnet_b4_v1"
    EMBEDDING_DIM = 1792

    def __init__(self, checkpoint_path: Optional[str] = None, device: str = "auto") -> None:
        if device == "auto":
            self._device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        else:
            self._device = torch.device(device)

        self._model = self._build_model(checkpoint_path)
        self._transform = self._build_transform()

    def _build_model(self, checkpoint_path: Optional[str]) -> nn.Module:
        # Load base architecture
        model = models.efficientnet_b4(weights=models.EfficientNet_B4_Weights.IMAGENET1K_V1)

        # Remove classifier head — keep only feature extraction
        # EfficientNet-B4 penultimate output: 1792-dim after adaptive_avg_pool
        model.classifier = nn.Identity()

        if checkpoint_path and Path(checkpoint_path).exists():
            ckpt = torch.load(checkpoint_path, map_location=self._device)
            state_dict = ckpt.get("model_state_dict", ckpt)
            model.load_state_dict(state_dict, strict=False)
            print(f"[Embedder] Loaded checkpoint: {checkpoint_path}")
        else:
            print("[Embedder] No checkpoint found — using ImageNet pretrained weights.")

        model = model.to(self._device)
        model.eval()
        return model

    @staticmethod
    def _build_transform():
        return transforms.Compose([
            transforms.Resize((380, 380)),          # EfficientNet-B4 optimal input
            transforms.ToTensor(),
            transforms.Normalize(
                mean=[0.485, 0.456, 0.406],
                std=[0.229, 0.224, 0.225],
            ),
        ])

    def embed(self, images: list[np.ndarray], batch_size: int = 16) -> np.ndarray:
        """
        images: list of HxWxC uint8 RGB numpy arrays
        returns: (N, 1792) float32 array, L2-normalized
        Processes in batches to avoid OOM on large videos.
        """
        if not images:
            return np.empty((0, self.EMBEDDING_DIM), dtype=np.float32)

        all_feats = []
        for i in range(0, len(images), batch_size):
            batch_imgs = images[i : i + batch_size]
            tensors = [
                self._transform(Image.fromarray(img.astype(np.uint8)))
                for img in batch_imgs
            ]
            batch = torch.stack(tensors).to(self._device)
            with torch.no_grad():
                feats = self._model(batch)          # (B, 1792)
            all_feats.append(feats.cpu().numpy().astype(np.float32))
            print(f"[Embedder] Embedded {min(i + batch_size, len(images))}/{len(images)} frames")

        feats_np = np.concatenate(all_feats, axis=0)

        # L2-normalize
        norms = np.linalg.norm(feats_np, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1.0, norms)
        return feats_np / norms

    @property
    def model_version(self) -> str:
        return self.MODEL_VERSION

    @property
    def embedding_dim(self) -> int:
        return self.EMBEDDING_DIM
