"""Idempotent seed loader importing existing manual, examples, and scripts."""

from __future__ import annotations

import json
from pathlib import Path

from app.repository import Repository
from app.script_service import check_script_qa, compute_speech_metrics


def seed_from_avatar_pipeline(repo: Repository, pipeline_root: Path) -> dict[str, int]:
    """Import existing manual, curated examples, and 2026-12-07 scripts if DB is empty."""
    counts = {"manual_imported": 0, "examples_imported": 0, "scripts_imported": 0}
    if not pipeline_root.exists():
        return counts

    profile = repo.get_style_profile()
    manual_file = pipeline_root / "artifacts/manual_tom_de_voz.md"
    if not profile.manual_markdown.strip() and manual_file.exists():
        repo.update_style_profile({"manual_markdown": manual_file.read_text(encoding="utf-8").strip()})
        counts["manual_imported"] = 1

    _, existing_ex = repo.list_examples(page=1, per_page=1)
    if existing_ex == 0:
        curated_root = pipeline_root / "data/trilha_b_estilo/03_exemplos_curados"
        for intent in ("tecnico", "historia", "cta"):
            folder = curated_root / intent
            if not folder.exists():
                continue
            for txt_file in sorted(folder.glob("*.txt")):
                content = txt_file.read_text(encoding="utf-8").strip()
                if content:
                    repo.create_example(intent=intent, title=txt_file.stem, content=content)
                    counts["examples_imported"] += 1

    _, existing_scripts = repo.list_scripts(page=1, per_page=1)
    if existing_scripts == 0:
        roteiros_root = pipeline_root / "outputs/roteiros"
        if roteiros_root.exists():
            for date_dir in sorted(p for p in roteiros_root.iterdir() if p.is_dir()):
                bundle_json = date_dir / f"pacote_diario_{date_dir.name}.json"
                if not bundle_json.exists():
                    continue
                items = json.loads(bundle_json.read_text(encoding="utf-8"))
                for item in items:
                    topic = item.get("topic", {})
                    content = str(item.get("text", "")).strip()
                    if not content:
                        continue
                    target_sec = int(topic.get("duracao_seg", 45))
                    words, est_sec = compute_speech_metrics(content)
                    warnings = check_script_qa(content, target_sec)
                    repo.create_script(
                        batch_date=date_dir.name,
                        sequence_num=int(topic.get("numero", 1)),
                        intent=str(topic.get("intencao", "tecnico")),
                        title=str(topic.get("titulo", "Roteiro")),
                        hook_idea=str(topic.get("gancho_ideia", "")),
                        angle=str(topic.get("angulo", "")),
                        cta=str(topic.get("cta", "")),
                        campaign="",
                        content=content,
                        target_seconds=target_sec,
                        word_count=words,
                        est_seconds=est_sec,
                        qa_warnings=warnings,
                    )
                    counts["scripts_imported"] += 1

    return counts
