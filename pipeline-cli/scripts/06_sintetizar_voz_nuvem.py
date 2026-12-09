#!/usr/bin/env python3
"""Etapa 6 (Integração) — Síntese de voz clonada 100% na nuvem via ElevenLabs TTS API."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import http_post_bytes, require_env_var

ELEVENLABS_TTS_TEMPLATE = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"


def synthesize_elevenlabs(
    text: str,
    *,
    voice_id: str,
    api_key: str,
    model_id: str = "eleven_multilingual_v2",
    stability: float = 0.45,
    similarity_boost: float = 0.80,
    style: float = 0.25,
) -> bytes:
    """Call ElevenLabs Text-to-Speech Cloud API and return MP3 audio bytes."""
    import json

    url = ELEVENLABS_TTS_TEMPLATE.format(voice_id=voice_id)
    payload = {
        "text": text,
        "model_id": model_id,
        "voice_settings": {
            "stability": stability,
            "similarity_boost": similarity_boost,
            "style": style,
            "use_speaker_boost": True,
        },
    }
    return http_post_bytes(
        url,
        body=json.dumps(payload).encode("utf-8"),
        headers={
            "xi-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
        timeout_sec=180,
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Sintetiza um roteiro usando voz clonada na nuvem (ElevenLabs).")
    parser.add_argument("--script", type=Path, required=True, help="Arquivo .txt com o roteiro fonético")
    parser.add_argument("--output", type=Path, required=True, help="Arquivo .mp3 de saída")
    parser.add_argument("--voice-id", default=None, help="Voice ID do ElevenLabs (ou env ELEVENLABS_VOICE_ID)")
    parser.add_argument("--model-id", default="eleven_multilingual_v2")
    parser.add_argument("--stability", type=float, default=0.45)
    parser.add_argument("--similarity", type=float, default=0.80)
    parser.add_argument("--style", type=float, default=0.25)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    api_key = require_env_var("ELEVENLABS_API_KEY")
    voice_id = args.voice_id or require_env_var("ELEVENLABS_VOICE_ID")

    text = args.script.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Arquivo de roteiro está vazio: {args.script}")

    audio_bytes = synthesize_elevenlabs(
        text,
        voice_id=voice_id,
        api_key=api_key,
        model_id=args.model_id,
        stability=args.stability,
        similarity_boost=args.similarity,
        style=args.style,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(audio_bytes)
    print(f"Áudio sintetizado na nuvem salvo em: {args.output} ({len(audio_bytes) / 1024:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
