"""Lightweight background job runner backed by SQLite job persistence."""

from __future__ import annotations

import concurrent.futures
from typing import Any, Callable

from app.models import JobRecord
from app.repository import Repository


class JobRunner:
    """Executes long-running cloud AI tasks asynchronously without blocking HTTP handlers."""

    def __init__(self, repo: Repository, max_workers: int = 2) -> None:
        self._repo = repo
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)

    def submit(
        self,
        *,
        job_type: str,
        payload: dict[str, Any],
        fn: Callable[[], dict[str, Any]],
    ) -> JobRecord:
        job = self._repo.create_job(job_type=job_type, payload=payload)

        def _execute() -> None:
            self._repo.update_job(job.id, status="running")
            try:
                result = fn()
                self._repo.update_job(job.id, status="completed", result=result)
            except Exception as exc:
                self._repo.update_job(job.id, status="failed", error_message=str(exc))

        self._pool.submit(_execute)
        return job

    def shutdown(self, wait: bool = False) -> None:
        self._pool.shutdown(wait=wait)
