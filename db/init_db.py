"""
db/init_db.py — Run once to create all tables in PostgreSQL.

Usage:
    python db/init_db.py

Reads DATABASE_URL from .env file.
"""

import asyncio
import asyncpg
from pathlib import Path
from dotenv import load_dotenv
import os

load_dotenv()

SCHEMA = (Path(__file__).parent / "schema.sql").read_text()
DSN = os.getenv("DATABASE_URL", "postgresql://autoanno:autoanno@localhost:5432/autoanno")


async def main():
    conn = await asyncpg.connect(DSN)
    try:
        await conn.execute(SCHEMA)
        print("✓ Database schema created successfully")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
