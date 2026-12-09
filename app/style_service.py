"""Instagram URL ingestion (yt-dlp -> Gemini STT -> intent classifier) and Manual builder."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Sequence

from app.gemini_client import GeminiClient
from app.models import StyleExample, StyleProfile, VALID_INTENTS
from app.repository import Repository


def _require_bin(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"Binário obrigatório '{name}' não encontrado no PATH.")
    return found


class StyleService:
    """Manages Instagram ingestion, example classification, and Tone-of-Voice manual rebuilds."""

    def __init__(self, repo: Repository, gemini: GeminiClient, downloads_dir: Path) -> None:
        self._repo = repo
        self._gemini = gemini
        self._downloads_dir = downloads_dir
        self._downloads_dir.mkdir(parents=True, exist_ok=True)

    def _download_instagram_url(self, url: str, target_dir: Path) -> Path:
        yt_dlp = _require_bin("yt-dlp")
        out_tmpl = str(target_dir / "%(id)s.%(ext)s")
        subprocess.run(
            [
                yt_dlp,
                "--no-playlist",
                "-f",
                "ba/b",
                "-o",
                out_tmpl,
                "--",
                url,
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=180,
        )
        candidates = sorted(p for p in target_dir.iterdir() if p.is_file())
        if not candidates:
            raise RuntimeError(f"yt-dlp não baixou nenhum arquivo para: {url}")
        return candidates[0]

    def _extract_light_mp3(self, media_path: Path, out_dir: Path) -> Path:
        ffmpeg = _require_bin("ffmpeg")
        out_mp3 = out_dir / f"{media_path.stem}.mp3"
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-vn",
                "-i",
                str(media_path),
                "-ac",
                "1",
                "-ar",
                "16000",
                "-b:a",
                "64k",
                str(out_mp3),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return out_mp3

    def _classify_transcript(self, text: str) -> tuple[str, str]:
        """Classify a transcript into (intent, short_title) using Gemini."""
        system = "Retorne APENAS um JSON válido com as chaves 'intencao' (tecnico|historia|cta) e 'titulo' (máx 60 chars)."
        user = f"Classifique esta transcrição real do cliente:\n\n{text[:2000]}"
        raw = self._gemini.generate_text(system_prompt=system, user_prompt=user, temperature=0.1)
        start, end = raw.find("{"), raw.rfind("}")
        parsed = json.loads(raw[start : end + 1]) if start != -1 and end > start else {}
        intent = str(parsed.get("intencao", "historia")).strip().lower()
        if intent not in VALID_INTENTS:
            intent = "historia"
        title = str(parsed.get("titulo") or "Transcrição Instagram").strip()[:120]
        return intent, title

    def rebuild_manual(self) -> StyleProfile:
        """Regenerate the Tone-of-Voice Manual in the cloud from all stored style examples."""
        examples = self._repo.list_all_examples()
        if not examples:
            raise ValueError("Nenhum exemplo de estilo cadastrado para gerar o Manual de Tom de Voz.")

        corpus = "\n\n".join(
            f"=== [{ex.intent.upper()}] {ex.title} ===\n{ex.content}"
            for ex in examples
        )
        system_prompt = (
            "Você é um linguista computacional e diretor de roteiro especializado em modelagem de "
            "idioleto para síntese de voz (TTS). NÃO corrija o português do cliente para norma culta; "
            "preserve rigorosamente gírias, conectivos, pausas e estrutura real."
        )
        user_prompt = (
            "Analise as transcrições literais abaixo e produza o Manual de Tom de Voz em Markdown contendo:\n"
            "1. Identidade e Energia Vocal\n"
            "2. Conectivos, Bordões e Vícios de Linguagem (com regra de moderação)\n"
            "3. Estrutura de Argumentação (Gancho, Explicação Técnica, Storytelling, CTA)\n"
            "4. Sintaxe, Ritmo e Pontuação Fonética para TTS (evitar CAIXA ALTA; números por extenso)\n"
            "5. Vocabulário de Domínio\n"
            "6. Lista Negativa (palavras e clichês de IA proibidos)\n"
            "7. 3 Exemplos Literais Comentados\n\n"
            f"TRANSCRIÇÕES:\n{corpus}"
        )
        manual_md = self._gemini.generate_text(system_prompt=system_prompt, user_prompt=user_prompt, temperature=0.3)
        return self._repo.update_style_profile({"manual_markdown": manual_md})

    def ingest_instagram_urls(
        self,
        *,
        urls: Sequence[str],
        rebuild_manual: bool = True,
    ) -> dict[str, Any]:
        """Download Instagram URLs, transcribe via Gemini, store as examples, optionally rebuild manual."""
        ingested: list[dict[str, Any]] = []
        failed: list[dict[str, str]] = []

        for url in urls:
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    tmp_dir = Path(tmp)
                    media = self._download_instagram_url(url, tmp_dir)
                    mp3 = self._extract_light_mp3(media, tmp_dir)
                    transcript = self._gemini.transcribe_audio_verbatim(mp3)
                    intent, title = self._classify_transcript(transcript)
                    ex: StyleExample = self._repo.create_example(
                        intent=intent,
                        title=title,
                        content=transcript,
                        source_url=url,
                    )
                    ingested.append(ex.to_dict())
            except Exception as exc:
                failed.append({"url": url, "error": str(exc)})

        manual_rebuilt = False
        if rebuild_manual and ingested:
            self.rebuild_manual()
            manual_rebuilt = True

        return {
            "ingested_count": len(ingested),
            "failed_count": len(failed),
            "manual_rebuilt": manual_rebuilt,
            "ingested": ingested,
            "failed": failed,
        }
