#!/usr/bin/env python3
"""Entrypoint to start the Roteiro API REST server."""

from __future__ import annotations

import signal
import sys
import threading

from app.config import load_settings
from app.gemini_client import GeminiClient
from app.http_server import AppContext, create_server
from app.job_runner import JobRunner
from app.repository import Repository
from app.script_service import ScriptService
from app.security import SlidingWindowRateLimiter
from app.seed import seed_from_avatar_pipeline
from app.style_service import StyleService


def build_context() -> AppContext:
    settings = load_settings()
    repo = Repository(settings.db_path)
    seed_stats = seed_from_avatar_pipeline(repo, settings.avatar_pipeline_root)
    if any(seed_stats.values()):
        print(f"[seed] Importado do avatar-pipeline: {seed_stats}", flush=True)

    gemini = GeminiClient(
        api_key=settings.gemini_api_key,
        primary_model=settings.gemini_primary_model,
        fallback_model=settings.gemini_fallback_model,
        transcribe_model=settings.gemini_transcribe_model,
    )
    return AppContext(
        settings=settings,
        repo=repo,
        scripts=ScriptService(repo, gemini),
        styles=StyleService(repo, gemini, settings.downloads_dir),
        jobs=JobRunner(repo, max_workers=2),
        limiter=SlidingWindowRateLimiter(limit_per_min=settings.rate_limit_per_min),
    )


def main() -> int:
    ctx = build_context()
    server = create_server(ctx)

    def _shutdown(_signum, _frame) -> None:
        print("\nEncerrando Roteiro API...", flush=True)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    print(f"Interface Web Studio:  http://{ctx.settings.host}:{ctx.settings.port}/", flush=True)
    print(f"Documentação Swagger:  http://{ctx.settings.host}:{ctx.settings.port}/docs", flush=True)
    print(f"OpenAPI JSON:          http://{ctx.settings.host}:{ctx.settings.port}/openapi.json", flush=True)
    print(f"Autenticação X-API-Key: {'ATIVA' if ctx.settings.api_key else 'DESATIVADA'}", flush=True)

    try:
        server.serve_forever()
    finally:
        ctx.jobs.shutdown(wait=False)
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
