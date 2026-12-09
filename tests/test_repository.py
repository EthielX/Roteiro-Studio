"""Unit tests for SQLite repository and idempotent seeding."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app.repository import Repository
from app.seed import seed_from_avatar_pipeline


class TestRepositoryAndSeed(unittest.TestCase):
    def test_style_profile_and_examples_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Repository(Path(tmp) / "test.db")
            self.assertTrue(repo.ping())

            profile = repo.update_style_profile({"manual_markdown": "# Manual Teste", "client_name": "Marca Exemplo"})
            self.assertEqual(profile.manual_markdown, "# Manual Teste")
            self.assertEqual(profile.client_name, "Marca Exemplo")

            ex = repo.create_example(intent="tecnico", title="Guia Pratico", content="Olha só, passo a passo bem direto...")
            items, total = repo.list_examples(intent="tecnico")
            self.assertEqual(total, 1)
            self.assertEqual(items[0].id, ex.id)
            self.assertTrue(repo.delete_example(ex.id))
            self.assertFalse(repo.delete_example(ex.id))

    def test_scripts_filtering_pagination_and_batches_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Repository(Path(tmp) / "test.db")
            s1 = repo.create_script(
                batch_date="2026-01-15",
                sequence_num=1,
                intent="tecnico",
                title="Guia Pratico",
                hook_idea="Olha só...",
                angle="Passo a passo",
                cta="Chama no link da bio",
                campaign="Campanha Exemplo",
                content="Olha só, guia pratico passo a passo com pausas naturais.",
                target_seconds=45,
                word_count=9,
                est_seconds=4,
                qa_warnings=(),
            )
            repo.create_script(
                batch_date="2026-01-15",
                sequence_num=2,
                intent="cta",
                title="Parcelamento 21x",
                hook_idea="Segundou...",
                angle="Preço de fábrica",
                cta="Reserva agora",
                campaign="",
                content="Segundou com preço de fábrica em vinte e uma vezes.",
                target_seconds=40,
                word_count=10,
                est_seconds=4,
                qa_warnings=(),
                status="approved",
            )

            filtered, total = repo.list_scripts(batch_date="2026-01-15", q="pratico")
            self.assertEqual(total, 1)
            self.assertEqual(filtered[0].id, s1.id)

            batches, b_total = repo.list_batches_summary()
            self.assertEqual(b_total, 1)
            self.assertEqual(batches[0]["total"], 2)
            self.assertEqual(batches[0]["draft"], 1)
            self.assertEqual(batches[0]["approved"], 1)

            history = repo.get_recent_topic_history(limit=10)
            self.assertEqual(len(history), 2)

    def test_seed_from_avatar_pipeline_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pipe = root / "avatar-pipeline"
            (pipe / "artifacts").mkdir(parents=True)
            (pipe / "artifacts/manual_tom_de_voz.md").write_text("# Manual Seed", encoding="utf-8")
            (pipe / "data/trilha_b_estilo/03_exemplos_curados/tecnico").mkdir(parents=True)
            (pipe / "data/trilha_b_estilo/03_exemplos_curados/tecnico/ex1.txt").write_text(
                "Exemplo real longo o bastante para entrar no seed.", encoding="utf-8"
            )
            (pipe / "outputs/roteiros/2026-12-07").mkdir(parents=True)
            (pipe / "outputs/roteiros/2026-12-07/pacote_diario_2026-12-07.json").write_text(
                json.dumps([{"topic": {"numero": 1, "intencao": "tecnico", "titulo": "Seed 1", "duracao_seg": 45}, "text": "Texto do roteiro seed."}]),
                encoding="utf-8",
            )

            repo = Repository(root / "seed.db")
            first = seed_from_avatar_pipeline(repo, pipe)
            self.assertEqual(first, {"manual_imported": 1, "examples_imported": 1, "scripts_imported": 1})
            second = seed_from_avatar_pipeline(repo, pipe)
            self.assertEqual(second, {"manual_imported": 0, "examples_imported": 0, "scripts_imported": 0})


if __name__ == "__main__":
    unittest.main()
