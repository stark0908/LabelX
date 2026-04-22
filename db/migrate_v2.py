"""
db/migrate_v2.py — Apply migrate_v2.sql to an existing database.

Usage:
    python db/migrate_v2.py
"""

import asyncio
import asyncpg
from pathlib import Path
from dotenv import load_dotenv
import os

load_dotenv()

SQL = (Path(__file__).parent / "migrate_v2.sql").read_text()
DSN = os.getenv("DATABASE_URL", "postgresql://autoanno:autoanno@localhost:5432/autoanno")


async def main():
    conn = await asyncpg.connect(DSN)
    try:
        await conn.execute(SQL)
        print("✓ Migration v2 applied successfully")
        print("  + frames.is_sampled  (BOOLEAN DEFAULT FALSE)")
        print("  + videos.yolo_model_path  (TEXT)")
        print("  + index idx_frames_sampled")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
