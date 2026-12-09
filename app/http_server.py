"""HTTP REST server, routing, response envelopes, auth, rate limiting, and error handling."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from app.config import PROJECT_ROOT, Settings
from app.gemini_client import GeminiApiError
from app.job_runner import JobRunner
from app.models import VALID_INTENTS, VALID_STATUSES
from app.openapi import SWAGGER_UI_HTML, build_openapi_spec
from app.repository import Repository
from app.script_service import ScriptService
from app.security import RateLimitResult, SlidingWindowRateLimiter, verify_api_key
from app.style_service import StyleService
from app.validation import (
    ValidationError,
    validate_create_batch,
    validate_create_example,
    validate_date_str,
    validate_ingest_instagram,
    validate_patch_script,
    validate_regenerate_script,
    validate_status_transition,
    validate_style_profile_update,
)

ID_RE = re.compile(r"^[a-z]+_[a-f0-9]{12}$")

STATIC_ROUTES: dict[str, tuple[Path, str]] = {
    "/": (PROJECT_ROOT / "web/index.html", "text/html; charset=utf-8"),
    "/assets/styles.css": (PROJECT_ROOT / "web/styles.css", "text/css; charset=utf-8"),
    "/assets/app.js": (PROJECT_ROOT / "web/app.js", "application/javascript; charset=utf-8"),
}


@dataclass
class AppContext:
    settings: Settings
    repo: Repository
    scripts: ScriptService
    styles: StyleService
    jobs: JobRunner
    limiter: SlidingWindowRateLimiter


def _parse_pagination(query: dict[str, list[str]]) -> tuple[int, int]:
    try:
        page = max(1, int(query.get("page", ["1"])[0]))
        per_page = max(1, min(100, int(query.get("per_page", ["20"])[0])))
    except ValueError as exc:
        raise ValidationError([], "Parâmetros page/per_page devem ser inteiros") from exc
    return page, per_page


def _pagination_meta(total: int, page: int, per_page: int) -> dict[str, int]:
    return {
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": max(1, math.ceil(total / per_page)) if total else 0,
    }


def make_handler(ctx: AppContext) -> type[BaseHTTPRequestHandler]:
    """Create a request handler class bound to an AppContext."""

    class RoteiroRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _common_headers(self, rl: RateLimitResult | None = None) -> dict[str, str]:
            hdrs = {
                "Access-Control-Allow-Origin": ctx.settings.cors_origin,
                "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, X-API-Key, Authorization",
            }
            if rl is not None:
                hdrs["X-RateLimit-Limit"] = str(rl.limit)
                hdrs["X-RateLimit-Remaining"] = str(rl.remaining)
                hdrs["X-RateLimit-Reset"] = str(rl.reset_epoch)
                if not rl.allowed:
                    hdrs["Retry-After"] = str(rl.retry_after_sec)
            return hdrs

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
            rl: RateLimitResult | None = None,
        ) -> None:
            self.send_response(status)
            headers = self._common_headers(rl)
            if extra_headers:
                headers.update(extra_headers)
            headers["Content-Type"] = content_type
            headers["Content-Length"] = str(len(body))
            for key, val in headers.items():
                self.send_header(key, val)
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _send_json(
            self,
            status: int,
            payload: dict[str, Any],
            extra_headers: dict[str, str] | None = None,
            rl: RateLimitResult | None = None,
        ) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8", extra_headers, rl)

        def _send_error(
            self,
            status: int,
            code: str,
            message: str,
            details: list[dict[str, str]] | None = None,
            rl: RateLimitResult | None = None,
        ) -> None:
            err: dict[str, Any] = {"code": code, "message": message}
            if details:
                err["details"] = details
            self._send_json(status, {"error": err}, rl=rl)

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length")
            if not raw_len:
                return {}
            try:
                length = int(raw_len)
            except ValueError:
                raise ValidationError([], "Header Content-Length inválido")
            if length > ctx.settings.max_body_bytes:
                raise OverflowError("Corpo da requisição excede o limite permitido")
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("JSON malformado no corpo da requisição") from exc
            if not isinstance(parsed, dict):
                raise ValueError("Corpo JSON deve ser um objeto")
            return parsed

        def do_OPTIONS(self) -> None:
            self._send_bytes(204, b"", "text/plain; charset=utf-8")

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PUT(self) -> None:
            self._dispatch("PUT")

        def do_PATCH(self) -> None:
            self._dispatch("PATCH")

        def do_DELETE(self) -> None:
            self._dispatch("DELETE")

        def _dispatch(self, method: str) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = parse_qs(parsed.query)

            # Public static UI & docs endpoints
            if method == "GET" and path in STATIC_ROUTES:
                file_path, ctype = STATIC_ROUTES[path]
                if file_path.exists():
                    self._send_bytes(200, file_path.read_bytes(), ctype)
                    return
                self._send_error(404, "not_found", "Interface web não encontrada.")
                return
            if method == "GET" and path == "/health":
                self._send_json(200, {"data": {"status": "ok", "db": "ok" if ctx.repo.ping() else "error", "provider": "gemini"}})
                return
            if method == "GET" and path == "/openapi.json":
                host_hdr = self.headers.get("Host") or f"{ctx.settings.host}:{ctx.settings.port}"
                self._send_json(200, build_openapi_spec(f"http://{host_hdr}"))
                return
            if method == "GET" and path == "/docs":
                self._send_bytes(200, SWAGGER_UI_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return

            # Rate limiting
            client_id = self.headers.get("X-API-Key") or (self.client_address[0] if self.client_address else "unknown")
            rl = ctx.limiter.check(client_id)
            if not rl.allowed:
                self._send_error(429, "rate_limit_exceeded", f"Limite excedido. Tente novamente em {rl.retry_after_sec}s.", rl=rl)
                return

            # Authentication
            if not verify_api_key(ctx.settings.api_key, self.headers):
                self._send_error(401, "unauthorized", "Credencial ausente ou inválida (use X-API-Key ou Authorization: Bearer).", rl=rl)
                return

            try:
                self._route_v1(method, path, query, rl)
            except OverflowError as exc:
                self._send_error(413, "payload_too_large", str(exc), rl=rl)
            except ValueError as exc:
                self._send_error(400, "bad_request", str(exc), rl=rl)
            except ValidationError as exc:
                self._send_error(422, "validation_error", exc.message, [d.to_dict() for d in exc.details], rl=rl)
            except GeminiApiError as exc:
                self._send_error(exc.status_code, "upstream_ai_error", str(exc), rl=rl)
            except Exception:
                self._send_error(500, "internal_error", "Erro interno inesperado ao processar a requisição.", rl=rl)

        def _route_v1(self, method: str, path: str, query: dict[str, list[str]], rl: RateLimitResult) -> None:
            # --- Style Profile ---
            if path == "/api/v1/style-profile":
                if method == "GET":
                    profile = ctx.repo.get_style_profile()
                    _, total_ex = ctx.repo.list_examples(page=1, per_page=1)
                    data = profile.to_dict()
                    data["examples_count"] = total_ex
                    self._send_json(200, {"data": data}, rl=rl)
                    return
                if method == "PUT":
                    updates = validate_style_profile_update(self._read_json_body())
                    updated = ctx.repo.update_style_profile(updates)
                    self._send_json(200, {"data": updated.to_dict()}, rl=rl)
                    return

            if path == "/api/v1/style-profile/ingest-instagram" and method == "POST":
                req = validate_ingest_instagram(self._read_json_body())
                if req["sync"]:
                    result = ctx.styles.ingest_instagram_urls(urls=req["urls"], rebuild_manual=req["rebuild_manual"])
                    self._send_json(200, {"data": result}, rl=rl)
                    return
                job = ctx.jobs.submit(
                    job_type="ingest_instagram",
                    payload={"urls": req["urls"], "rebuild_manual": req["rebuild_manual"]},
                    fn=lambda: ctx.styles.ingest_instagram_urls(urls=req["urls"], rebuild_manual=req["rebuild_manual"]),
                )
                self._send_json(202, {"data": job.to_dict()}, extra_headers={"Location": f"/api/v1/jobs/{job.id}"}, rl=rl)
                return

            if path == "/api/v1/style-profile/rebuild-manual" and method == "POST":
                body = self._read_json_body()
                if bool(body.get("sync", False)):
                    updated = ctx.styles.rebuild_manual()
                    self._send_json(200, {"data": updated.to_dict()}, rl=rl)
                    return
                job = ctx.jobs.submit(
                    job_type="rebuild_manual",
                    payload={},
                    fn=lambda: ctx.styles.rebuild_manual().to_dict(),
                )
                self._send_json(202, {"data": job.to_dict()}, extra_headers={"Location": f"/api/v1/jobs/{job.id}"}, rl=rl)
                return

            # --- Style Examples ---
            if path == "/api/v1/style-examples":
                if method == "GET":
                    page, per_page = _parse_pagination(query)
                    intent = query.get("intent", [None])[0]
                    if intent and intent not in VALID_INTENTS:
                        raise ValidationError([], f"intent deve ser um de: {', '.join(VALID_INTENTS)}")
                    items, total = ctx.repo.list_examples(intent=intent, page=page, per_page=per_page)
                    self._send_json(200, {"data": [i.to_dict() for i in items], "meta": _pagination_meta(total, page, per_page)}, rl=rl)
                    return
                if method == "POST":
                    data = validate_create_example(self._read_json_body())
                    created = ctx.repo.create_example(**data)
                    self._send_json(201, {"data": created.to_dict()}, extra_headers={"Location": f"/api/v1/style-examples/{created.id}"}, rl=rl)
                    return

            if path.startswith("/api/v1/style-examples/") and method == "DELETE":
                ex_id = path.split("/")[-1]
                if not ID_RE.match(ex_id) or not ctx.repo.delete_example(ex_id):
                    self._send_error(404, "not_found", "Exemplo de estilo não encontrado.", rl=rl)
                    return
                self._send_bytes(204, b"", "text/plain; charset=utf-8", rl=rl)
                return

            # --- Batches (10 scripts/day) ---
            if path == "/api/v1/batches":
                if method == "GET":
                    page, per_page = _parse_pagination(query)
                    items, total = ctx.repo.list_batches_summary(page=page, per_page=per_page)
                    self._send_json(200, {"data": items, "meta": _pagination_meta(total, page, per_page)}, rl=rl)
                    return
                if method == "POST":
                    req = validate_create_batch(self._read_json_body())
                    if req["sync"]:
                        created = ctx.scripts.generate_batch(
                            batch_date=req["date"],
                            count=req["count"],
                            campaign=req["campaign"],
                            intents=req["intents"],
                        )
                        self._send_json(
                            201,
                            {"data": [s.to_dict() for s in created], "meta": {"date": req["date"], "count": len(created)}},
                            extra_headers={"Location": f"/api/v1/scripts?date={req['date']}"},
                            rl=rl,
                        )
                        return
                    job = ctx.jobs.submit(
                        job_type="generate_batch",
                        payload={"date": req["date"], "count": req["count"], "campaign": req["campaign"]},
                        fn=lambda: {
                            "date": req["date"],
                            "scripts": [
                                s.to_dict()
                                for s in ctx.scripts.generate_batch(
                                    batch_date=req["date"],
                                    count=req["count"],
                                    campaign=req["campaign"],
                                    intents=req["intents"],
                                )
                            ],
                        },
                    )
                    self._send_json(202, {"data": job.to_dict()}, extra_headers={"Location": f"/api/v1/jobs/{job.id}"}, rl=rl)
                    return

            if path.startswith("/api/v1/batches/") and path.endswith("/export") and method == "GET":
                parts = path.split("/")
                if len(parts) == 6:
                    date_str = validate_date_str(parts[4], field="date")
                    status_filter = query.get("status", [None])[0]
                    if status_filter and status_filter not in VALID_STATUSES:
                        raise ValidationError([], f"status deve ser um de: {', '.join(VALID_STATUSES)}")
                    fmt = (query.get("format", ["md"])[0]).lower()
                    items, _ = ctx.repo.list_scripts(batch_date=date_str, status=status_filter, page=1, per_page=100)
                    if fmt == "json":
                        self._send_json(200, {"data": [s.to_dict() for s in items], "meta": {"date": date_str, "count": len(items)}}, rl=rl)
                        return
                    if fmt == "txt":
                        txt = ctx.scripts.export_batch_txt(items)
                        self._send_bytes(200, txt.encode("utf-8"), "text/plain; charset=utf-8", rl=rl)
                        return
                    if fmt == "md":
                        md = ctx.scripts.export_batch_markdown(date_str, items)
                        self._send_bytes(200, md.encode("utf-8"), "text/markdown; charset=utf-8", rl=rl)
                        return
                    raise ValidationError([], "format deve ser md, txt ou json")

            # --- Scripts CRUD, Approval, Regeneration & Export ---
            if path == "/api/v1/scripts" and method == "GET":
                page, per_page = _parse_pagination(query)
                date_str = query.get("date", [None])[0]
                if date_str:
                    date_str = validate_date_str(date_str, field="date")
                status_filter = query.get("status", [None])[0]
                if status_filter and status_filter not in VALID_STATUSES:
                    raise ValidationError([], f"status inválido: {status_filter}")
                intent_filter = query.get("intent", [None])[0]
                if intent_filter and intent_filter not in VALID_INTENTS:
                    raise ValidationError([], f"intent inválido: {intent_filter}")
                q = query.get("q", [None])[0]
                items, total = ctx.repo.list_scripts(
                    batch_date=date_str,
                    status=status_filter,
                    intent=intent_filter,
                    q=q,
                    page=page,
                    per_page=per_page,
                )
                self._send_json(200, {"data": [i.to_dict() for i in items], "meta": _pagination_meta(total, page, per_page)}, rl=rl)
                return

            if path.startswith("/api/v1/scripts/"):
                parts = path.split("/")
                script_id = parts[4] if len(parts) >= 5 else ""
                if not ID_RE.match(script_id):
                    self._send_error(404, "not_found", "Roteiro não encontrado.", rl=rl)
                    return

                if len(parts) == 5:
                    if method == "GET":
                        rec = ctx.repo.get_script(script_id)
                        if not rec:
                            self._send_error(404, "not_found", "Roteiro não encontrado.", rl=rl)
                            return
                        self._send_json(200, {"data": rec.to_dict()}, rl=rl)
                        return
                    if method == "PATCH":
                        updates = validate_patch_script(self._read_json_body())
                        updated = ctx.scripts.edit_script(script_id, updates)
                        if not updated:
                            self._send_error(404, "not_found", "Roteiro não encontrado.", rl=rl)
                            return
                        self._send_json(200, {"data": updated.to_dict()}, rl=rl)
                        return
                    if method == "DELETE":
                        if not ctx.repo.delete_script(script_id):
                            self._send_error(404, "not_found", "Roteiro não encontrado.", rl=rl)
                            return
                        self._send_bytes(204, b"", "text/plain; charset=utf-8", rl=rl)
                        return

                if len(parts) == 6 and parts[5] == "status" and method == "POST":
                    req = validate_status_transition(self._read_json_body())
                    updated = ctx.repo.update_script(script_id, status=req["status"], notes=req["notes"] or None)
                    if not updated:
                        self._send_error(404, "not_found", "Roteiro não encontrado.", rl=rl)
                        return
                    self._send_json(200, {"data": updated.to_dict()}, rl=rl)
                    return

                if len(parts) == 6 and parts[5] == "regenerate" and method == "POST":
                    req = validate_regenerate_script(self._read_json_body())
                    updated = ctx.scripts.regenerate_script(
                        script_id,
                        instruction=req["instruction"],
                        target_seconds=req["target_seconds"],
                    )
                    if not updated:
                        self._send_error(404, "not_found", "Roteiro não encontrado.", rl=rl)
                        return
                    self._send_json(200, {"data": updated.to_dict()}, rl=rl)
                    return

                if len(parts) == 6 and parts[5] == "export" and method == "GET":
                    rec = ctx.repo.get_script(script_id)
                    if not rec:
                        self._send_error(404, "not_found", "Roteiro não encontrado.", rl=rl)
                        return
                    fmt = (query.get("format", ["txt"])[0]).lower()
                    if fmt == "txt":
                        self._send_bytes(200, (rec.content + "\n").encode("utf-8"), "text/plain; charset=utf-8", rl=rl)
                        return
                    if fmt == "md":
                        md = ctx.scripts.export_script_markdown(rec)
                        self._send_bytes(200, md.encode("utf-8"), "text/markdown; charset=utf-8", rl=rl)
                        return
                    if fmt == "json":
                        self._send_json(200, {"data": rec.to_dict()}, rl=rl)
                        return
                    raise ValidationError([], "format deve ser txt, md ou json")

            # --- Jobs ---
            if path == "/api/v1/jobs" and method == "GET":
                page, per_page = _parse_pagination(query)
                items, total = ctx.repo.list_jobs(page=page, per_page=per_page)
                self._send_json(200, {"data": [i.to_dict() for i in items], "meta": _pagination_meta(total, page, per_page)}, rl=rl)
                return

            if path.startswith("/api/v1/jobs/") and method == "GET":
                job_id = path.split("/")[-1]
                job = ctx.repo.get_job(job_id) if ID_RE.match(job_id) else None
                if not job:
                    self._send_error(404, "not_found", "Job não encontrado.", rl=rl)
                    return
                self._send_json(200, {"data": job.to_dict()}, rl=rl)
                return

            self._send_error(404, "route_not_found", f"Rota não encontrada: {method} {path}", rl=rl)

    return RoteiroRequestHandler


def create_server(ctx: AppContext, *, host: str | None = None, port: int | None = None) -> ThreadingHTTPServer:
    """Instantiate a multithreaded HTTP server bound to host:port."""
    bind_host = host if host is not None else ctx.settings.host
    bind_port = port if port is not None else ctx.settings.port
    return ThreadingHTTPServer((bind_host, bind_port), make_handler(ctx))
