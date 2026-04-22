"""
workers/worker.py — Start the RQ worker.

Usage:
    python workers/worker.py

Or with multiple queues:
    python workers/worker.py high default low
"""

from __future__ import annotations

import sys
import os
from pathlib import Path

# ── Ensure project root is on sys.path ────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from rq import Worker, Queue
from redis import Redis

from config import settings

if __name__ == "__main__":
    queue_names = sys.argv[1:] or ["default"]
    conn = Redis.from_url(settings.redis_url)
    queues = [Queue(name, connection=conn) for name in queue_names]

    print(f"[Worker] Starting RQ worker on queues: {queue_names}")
    w = Worker(queues, connection=conn)
    w.work()
