"""
api/jobs.py — RQ job status polling.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from redis import Redis
from rq.job import Job, NoSuchJobError

from config import settings
from models.video import JobStatusResponse

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def _get_conn() -> Redis:
    return Redis.from_url(settings.redis_url)


@router.get("/{job_id}", response_model=JobStatusResponse)
async def get_job_status(job_id: str):
    """Poll the status of an RQ job."""
    conn = _get_conn()
    try:
        job = Job.fetch(job_id, connection=conn)
    except NoSuchJobError:
        raise HTTPException(status_code=404, detail="Job not found")

    status = job.get_status()
    result = None
    error = None

    if status == "finished":
        result = job.result
    elif status == "failed":
        error = str(job.exc_info) if job.exc_info else "Unknown error"

    return JobStatusResponse(
        job_id=job_id,
        status=str(status),
        result=result,
        error=error,
    )
