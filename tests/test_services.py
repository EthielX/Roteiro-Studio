"""Unit tests for validation, QA checks, batch generation, regeneration, and Instagram ingestion."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.repository import Repository
from app.script_service import ScriptService, check_script_qa
from app.style_service import StyleService
from app.validation import ValidationError, validate_create_batch, validate_instagram_url


class FakeGeminiClient:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def generate_text(self, *, system_prompt: str, user_prompt: str, temperature: float = 0.4, model=None) -> str:
        self.calls.append(user_prompt[:40])
        if "Planeje exatamente" in user_prompt:
            return json.dumps([
                {"intencao": "tecnico", "titulo": "Guia Pratico", "gancho_ideia": "Olha só", "angulo": "Passo a passo", "duracao_seg": 45, "cta": "Chama no link"},
                {"intencao": "historia", "titulo": "Caso de Cliente", "gancho_ideia": "Olha só", "angulo": "Resultado real", "duracao_seg": 45, "cta": "Chama no link"},
            ])
        if "Classifique esta transcrição" in user_prompt:
            return '{"intencao": "tecnico", "titulo": "Explicacao Rapida"}'
        if "Manual de Tom de Voz em Markdown" in user_prompt:
            return "# Manual Reconstruído\nTom coloquial direto."
        return (
            "Olha só... vamos explicar certinho como funciona o processo passo a passo "
            "para evitar erros comuns... Marca Exemplo, chama no link da bio!"
        )

    def transcribe_audio_verbatim(self, audio_path: Path) -> str:
        return "Olha só... exemplo de transcrição verbatim de um vídeo curto, tá?"


class TestValidationAndServices(unittest.TestCase):
    def test_instagram_url_guard_blocks_ssrf_and_non_instagram(self) -> None:
        self.assertEqual(
            validate_instagram_url("https://www.instagram.com/reel/AbCdEfGhIjK/"),
            "https://www.instagram.com/reel/AbCdEfGhIjK/",
        )
        for bad in (
            "http://127.0.0.1:8080/admin",
            "file:///etc/passwd",
            "https://evil.com/instagram.com/reel/1",
            "https://www.instagram.com/reel/abc; rm -rf /",
        ):
            with self.assertRaises(ValidationError):
                validate_instagram_url(bad)

    def test_validate_create_batch_rejects_invalid_count(self) -> None:
        with self.assertRaises(ValidationError):
            validate_create_batch({"count": 11})
        with self.assertRaises(ValidationError):
            validate_create_batch({"count": 0})
        valid = validate_create_batch({"count": 10, "date": "2026-12-08", "campaign": "Residencial"})
        self.assertEqual(valid["count"], 10)
        self.assertEqual(valid["campaign"], "Residencial")

    def test_qa_detects_cliches_markdown_and_brackets(self) -> None:
        warnings = check_script_qa("**Gancho:** No cenário atual [sorri] é fundamental ressaltar.", 45)
        self.assertTrue(any("Clichê" in w for w in warnings))
        self.assertTrue(any("Markdown" in w for w in warnings))
        self.assertTrue(any("colchetes" in w for w in warnings))

    def test_generate_batch_edit_and_regenerate_script(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Repository(Path(tmp) / "svc.db")
            repo.update_style_profile({"manual_markdown": "# Manual Marca Exemplo"})
            repo.create_example(intent="tecnico", title="Ex 1", content="Olha só, exemplo real de fala.")
            service = ScriptService(repo, FakeGeminiClient())

            created = service.generate_batch(batch_date="2026-01-15", count=2, campaign="Campanha Exemplo")
            self.assertEqual(len(created), 2)
            self.assertEqual(created[0].sequence_num, 1)
            self.assertEqual(created[1].sequence_num, 2)

            edited = service.edit_script(created[0].id, {"content": "Texto editado manualmente com pausas... Marca Exemplo!"})
            assert edited is not None
            self.assertEqual(edited.revision_count, 2)

            regen = service.regenerate_script(created[0].id, instruction="Mais direto", target_seconds=35)
            assert regen is not None
            self.assertEqual(regen.revision_count, 3)
            self.assertEqual(regen.target_seconds, 35)
            self.assertEqual(regen.status, "draft")

    def test_style_service_instagram_ingestion_and_manual_rebuild(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = Repository(root / "style.db")
            svc = StyleService(repo, FakeGeminiClient(), root / "downloads")
            fake_mp3 = root / "dummy.mp3"
            fake_mp3.write_bytes(b"ID3test")

            with mock.patch.object(svc, "_download_instagram_url", return_value=fake_mp3):
                with mock.patch.object(svc, "_extract_light_mp3", return_value=fake_mp3):
                    result = svc.ingest_instagram_urls(
                        urls=["https://www.instagram.com/reel/AbCdEfGhIjK/"],
                        rebuild_manual=True,
                    )

            self.assertEqual(result["ingested_count"], 1)
            self.assertEqual(result["failed_count"], 0)
            self.assertTrue(result["manual_rebuilt"])
            self.assertIn("Manual Reconstruído", repo.get_style_profile().manual_markdown)


if __name__ == "__main__":
    unittest.main()
