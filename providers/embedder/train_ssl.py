"""
providers/embedder/train_ssl.py
Fine-tune EfficientNet-B4 with SimCLR-style contrastive loss on your frames.

USAGE:
    python providers/embedder/train_ssl.py \
        --data_dir data/frames \
        --epochs 20 \
        --batch_size 32 \
        --output checkpoints/efficientnet_b4.pth

Run ONCE to generate the checkpoint. The embedder will load it automatically.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset
from torchvision import models, transforms
from PIL import Image


# ── SimCLR Augmentation ───────────────────────────────────────────────────────

class SimCLRTransform:
    """Returns two augmented views of the same image."""

    def __init__(self, size: int = 224):
        self.transform = transforms.Compose([
            transforms.RandomResizedCrop(size, scale=(0.2, 1.0)),
            transforms.RandomHorizontalFlip(),
            transforms.RandomApply([
                transforms.ColorJitter(0.4, 0.4, 0.4, 0.1)
            ], p=0.8),
            transforms.RandomGrayscale(p=0.2),
            transforms.ToTensor(),
            transforms.Normalize(
                mean=[0.485, 0.456, 0.406],
                std=[0.229, 0.224, 0.225],
            ),
        ])

    def __call__(self, img):
        return self.transform(img), self.transform(img)


# ── Dataset ───────────────────────────────────────────────────────────────────

class FrameDataset(Dataset):
    """Recursively finds all .jpg/.png frames in data_dir."""

    EXTS = {".jpg", ".jpeg", ".png"}

    def __init__(self, data_dir: str, transform=None):
        self.paths = [
            p for p in Path(data_dir).rglob("*")
            if p.suffix.lower() in self.EXTS
        ]
        self.transform = transform
        if not self.paths:
            raise ValueError(f"No images found in {data_dir}")
        print(f"[Dataset] Found {len(self.paths)} frames")

    def __len__(self):
        return len(self.paths)

    def __getitem__(self, idx):
        img = Image.open(self.paths[idx]).convert("RGB")
        if self.transform:
            return self.transform(img)
        return img


# ── NT-Xent (SimCLR) Loss ─────────────────────────────────────────────────────

class NTXentLoss(nn.Module):
    def __init__(self, temperature: float = 0.07):
        super().__init__()
        self.temperature = temperature

    def forward(self, z1: torch.Tensor, z2: torch.Tensor) -> torch.Tensor:
        N = z1.size(0)
        z = torch.cat([z1, z2], dim=0)                 # (2N, dim)
        z = F.normalize(z, dim=1)
        sim = torch.mm(z, z.T) / self.temperature       # (2N, 2N)

        # Positive pairs: (i, i+N) and (i+N, i)
        labels = torch.arange(N, device=z.device)
        labels = torch.cat([labels + N, labels])        # (2N,)

        # Mask self-similarities
        mask = torch.eye(2 * N, dtype=torch.bool, device=z.device)
        sim.masked_fill_(mask, float("-inf"))

        return F.cross_entropy(sim, labels)


# ── Projection Head ───────────────────────────────────────────────────────────

class ProjectionHead(nn.Module):
    def __init__(self, in_dim: int = 1792, hidden_dim: int = 512, out_dim: int = 128):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(in_dim, hidden_dim),
            nn.ReLU(inplace=True),
            nn.Linear(hidden_dim, out_dim),
        )

    def forward(self, x):
        return self.net(x)


# ── Training ──────────────────────────────────────────────────────────────────

def train(args):
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"[Train] Device: {device}")

    # Dataset
    dataset = FrameDataset(args.data_dir, transform=SimCLRTransform(size=224))
    loader = DataLoader(
        dataset, batch_size=args.batch_size,
        shuffle=True, num_workers=4, pin_memory=True, drop_last=True,
    )

    # Model
    backbone = models.efficientnet_b4(weights=models.EfficientNet_B4_Weights.IMAGENET1K_V1)
    backbone.classifier = nn.Identity()
    head = ProjectionHead(in_dim=1792)

    backbone = backbone.to(device)
    head = head.to(device)

    params = list(backbone.parameters()) + list(head.parameters())
    optimizer = torch.optim.AdamW(params, lr=args.lr, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs)
    criterion = NTXentLoss(temperature=0.07)

    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    best_loss = float("inf")

    for epoch in range(1, args.epochs + 1):
        backbone.train()
        head.train()
        epoch_loss = 0.0

        for (v1, v2) in loader:
            v1, v2 = v1.to(device), v2.to(device)

            f1 = backbone(v1)
            f2 = backbone(v2)
            z1 = head(f1)
            z2 = head(f2)

            loss = criterion(z1, z2)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            epoch_loss += loss.item()

        scheduler.step()
        avg_loss = epoch_loss / len(loader)
        print(f"Epoch [{epoch:03d}/{args.epochs}]  loss={avg_loss:.4f}  lr={scheduler.get_last_lr()[0]:.2e}")

        if avg_loss < best_loss:
            best_loss = avg_loss
            torch.save({
                "epoch": epoch,
                "model_state_dict": backbone.state_dict(),
                "loss": best_loss,
            }, args.output)
            print(f"  ✓ Saved best checkpoint → {args.output}")

    print(f"\n[Train] Done. Best loss: {best_loss:.4f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train EfficientNet-B4 with SimCLR")
    parser.add_argument("--data_dir",   default="data/frames",                     help="Directory containing extracted frames")
    parser.add_argument("--epochs",     type=int, default=20,                       help="Number of training epochs")
    parser.add_argument("--batch_size", type=int, default=32,                       help="Batch size")
    parser.add_argument("--lr",         type=float, default=1e-4,                   help="Learning rate")
    parser.add_argument("--output",     default="checkpoints/efficientnet_b4.pth", help="Output checkpoint path")
    args = parser.parse_args()
    train(args)
