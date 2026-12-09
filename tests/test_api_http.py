"""Live HTTP integration tests for Roteiro API endpoints, auth, rate limits, and async jobs."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from app.config import Settings
from app.http_server import AppContext, create_server
from app.job_runner import JobRunner
from app.repository import Repository
from app.script_service import ScriptService
from app.security import SlidingWindowRateLimiter
from app.style_service import StyleService
from tests.test_services import FakeGeminiClient


class TestApiHttpIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        settings = Settings(
            host="127.0.0.1",
            port=0,
            db_path=root / "api.db",
            downloads_dir=root / "downloads",
            api_key="secret-test-key",
            gemini_api_key="fake-gemini",
            gemini_primary_model="gemini-3.5-flash",
            gemini_fallback_model="gemini-3.5-flash-lite",
            gemini_transcribe_model="gemini-3.5-flash-lite",
            rate_limit_per_min=50,
            max_body_bytes=1024 * 1024,
            cors_origin="*",
            avatar_pipeline_root=root / "missing",
        )
        repo = Repository(settings.db_path)
        repo.update_style_profile({"manual_markdown": "# Manual Marca Exemplo\nDireto e popular."})
        gemini = FakeGeminiClient()
        self.ctx = AppContext(
            settings=settings,
            repo=repo,
            scripts=ScriptService(repo, gemini),
            styles=StyleService(repo, gemini, settings.downloads_dir),
            jobs=JobRunner(repo, max_workers=2),
            limiter=SlidingWindowRateLimiter(limit_per_min=50),
        )
        self.server = create_server(self.ctx, host="127.0.0.1", port=0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.ctx.jobs.shutdown(wait=False)
        self._tmp.cleanup()

    def _req(
        self,
        method: str,
        path: str,
        *,
        body: dict | None = None,
        api_key: str | None = "secret-test-key",
    ) -> tuple[int, dict[str, str], bytes]:
        url = f"http://127.0.0.1:{self.port}{path}"
        headers: dict[str, str] = {}
        if api_key is not None:
            headers["X-API-Key"] = api_key
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def test_health_openapi_docs_and_auth_enforcement(self) -> None:
        status, _, raw = self._req("GET", "/", api_key=None)
        self.assertEqual(status, 200)
        self.assertIn(b"Roteiro Studio", raw)

        status, _, raw = self._req("GET", "/assets/styles.css", api_key=None)
        self.assertEqual(status, 200)
        self.assertIn(b"--accent-solar", raw)

        status, _, raw = self._req("GET", "/assets/app.js", api_key=None)
        self.assertEqual(status, 200)
        self.assertIn(b"/api/v1/batches", raw)

        # Path traversal attempt must fail closed
        status, _, _ = self._req("GET", "/assets/../.env", api_key=None)
        self.assertIn(status, (401, 404))

        status, _, raw = self._req("GET", "/health", api_key=None)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["data"]["status"], "ok")

        status, _, raw = self._req("GET", "/openapi.json", api_key=None)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["openapi"], "3.1.0")

        status, _, raw = self._req("GET", "/docs", api_key=None)
        self.assertEqual(status, 200)
        self.assertIn(b"SwaggerUIBundle", raw)

        # Missing/wrong key must return 401
        status, _, _ = self._req("GET", "/api/v1/style-profile", api_key=None)
        self.assertEqual(status, 401)
        status, _, _ = self._req("GET", "/api/v1/style-profile", api_key="wrong-key")
        self.assertEqual(status, 401)

    def test_full_script_lifecycle_batch_edit_approve_regen_export_delete(self) -> None:
        # Add style example
        st, _, raw = self._req(
            "POST",
            "/api/v1/style-examples",
            body={"intent": "tecnico", "title": "Exemplo 1", "content": "Tá aqui, ó... exemplo de fala real do cliente."},
        )
        self.assertEqual(st, 201)
        ex_id = json.loads(raw)["data"]["id"]

        # Async batch generation -> 202 + poll job until completed
        st, hdrs, raw = self._req(
            "POST",
            "/api/v1/batches",
            body={"count": 2, "date": "2026-01-15", "campaign": "Campanha Exemplo", "sync": False},
        )
        self.assertEqual(st, 202)
        self.assertIn("/api/v1/jobs/", hdrs.get("Location", ""))
        job_id = json.loads(raw)["data"]["id"]

        job_status = "queued"
        for _ in range(30):
            _, _, jraw = self._req("GET", f"/api/v1/jobs/{job_id}")
            job_status = json.loads(jraw)["data"]["status"]
            if job_status in {"completed", "failed"}:
                break
            time.sleep(0.05)
        self.assertEqual(job_status, "completed")

        # List scripts
        st, _, raw = self._req("GET", "/api/v1/scripts?date=2026-01-15")
        self.assertEqual(st, 200)
        scripts = json.loads(raw)["data"]
        self.assertEqual(len(scripts), 2)
        script_id = scripts[0]["id"]

        # Edit phonetic text
        st, _, raw = self._req("PATCH", f"/api/v1/scripts/{script_id}", body={"content": "Tá aqui, ó... texto editado certinho!"})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["data"]["revision_count"], 2)

        # Regenerate single script
        st, _, raw = self._req("POST", f"/api/v1/scripts/{script_id}/regenerate", body={"instruction": "Mais curto"})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["data"]["revision_count"], 3)

        # Approve script
        st, _, raw = self._req("POST", f"/api/v1/scripts/{script_id}/status", body={"status": "approved", "notes": "OK!"})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["data"]["status"], "approved")

        # Export single TXT + batch MD filtered by approved
        st, _, raw = self._req("GET", f"/api/v1/scripts/{script_id}/export?format=txt")
        self.assertEqual(st, 200)
        self.assertIn(b"Marca Exemplo", raw)

        st, _, raw = self._req("GET", "/api/v1/batches/2026-01-15/export?format=md&status=approved")
        self.assertEqual(st, 200)
        self.assertIn(b"Total:** 1 roteiros", raw)

        # Delete script & style example
        st, _, _ = self._req("DELETE", f"/api/v1/scripts/{script_id}")
        self.assertEqual(st, 204)
        st, _, _ = self._req("DELETE", f"/api/v1/style-examples/{ex_id}")
        self.assertEqual(st, 204)

    def test_validation_error_returns_422_with_details(self) -> None:
        st, _, raw = self._req(
            "POST",
            "/api/v1/style-profile/ingest-instagram",
            body={"urls": ["http://127.0.0.1/ssrf"]},
        )
        self.assertEqual(st, 422)
        err = json.loads(raw)["error"]
        self.assertEqual(err["code"], "validation_error")
        self.assertTrue(len(err["details"]) >= 1)

        # Count above 10 must return 422
        st, _, raw = self._req("POST", "/api/v1/batches", body={"count": 11, "date": "2026-12-09"})
        self.assertEqual(st, 422)

    def test_per_request_limit_of_10_allows_multiple_batches_same_day(self) -> None:
        # Requesting >10 in a single request must fail with 422
        st, _, _ = self._req("POST", "/api/v1/batches", body={"count": 11, "date": "2026-12-10", "sync": False})
        self.assertEqual(st, 422)

        # Multiple valid requests (<=10 each) on the same date are allowed
        st1, _, _ = self._req("POST", "/api/v1/batches", body={"count": 2, "date": "2026-12-10", "sync": True})
        st2, _, _ = self._req("POST", "/api/v1/batches", body={"count": 2, "date": "2026-12-10", "sync": True})
        self.assertEqual(st1, 201)
        self.assertEqual(st2, 201)


if __name__ == "__main__":
    unittest.main()
