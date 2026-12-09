#!/usr/bin/env python3
"""Etapa 8 — Clonagem de voz (Voice Replication) e síntese TTS 100% na nuvem via Gemini 3.8 Flash TTS."""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import wave
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS_DIR.parent
sys.path.insert(0, str(SCRIPTS_DIR))

from common import http_post_json, require_env_var  # noqa: E402

GEMINI_VOICES_URL = "https://generativelanguage.googleapis.com/v1beta/voices"
GEMINI_TTS_URL_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
SAMPLE_RATE_RE = re.compile(r"rate=(\d+)")


def pcm_to_wav_bytes(pcm_bytes: bytes, *, sample_rate: int = 24000, channels: int = 1, sample_width: int = 2) -> bytes:
    """Wrap raw signed 16-bit PCM bytes into a valid RIFF/WAV container."""
    import io

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def decode_gemini_audio_response(resp: dict) -> tuple[bytes, str]:
    """Extract playable audio bytes and extension from a Gemini TTS generateContent response."""
    candidates = resp.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Resposta do Gemini TTS sem candidates: {json.dumps(resp)[:400]}")

    parts = candidates[0].get("content", {}).get("parts") or []
    for part in parts:
        inline = part.get("inlineData") or part.get("inline_data")
        if not inline or not inline.get("data"):
            continue
        mime = str(inline.get("mimeType") or inline.get("mime_type") or "audio/L16;rate=24000")
        raw = base64.b64decode(inline["data"])
        mime_lower = mime.lower()

        if "wav" in mime_lower or raw[:4] == b"RIFF":
            return raw, ".wav"
        if "mpeg" in mime_lower or "mp3" in mime_lower:
            return raw, ".mp3"
        if "ogg" in mime_lower:
            return raw, ".ogg"

        # Default Gemini TTS output: raw L16 PCM (24kHz mono 16-bit)
        sr_match = SAMPLE_RATE_RE.search(mime)
        sample_rate = int(sr_match.group(1)) if sr_match else 24000
        return pcm_to_wav_bytes(raw, sample_rate=sample_rate), ".wav"

    raise RuntimeError(f"Nenhum áudio retornado na resposta do Gemini TTS: {json.dumps(resp)[:400]}")


def create_replicated_voice(
    *,
    source_audio: Path,
    consent_audio: Path,
    display_name: str,
    model: str = "gemini-3.8-flash-tts",
    store: bool = True,
    api_key: str,
) -> dict:
    """Register a custom cloned voice on Gemini API using reference + spoken consent WAVs."""
    payload = {
        "store": store,
        "voice": {
            "model": model,
            "type": "replicated",
            "display_name": display_name,
            "replicated": {
                "source_audio": {
                    "mime_type": "audio/wav",
                    "data": base64.b64encode(source_audio.read_bytes()).decode("ascii"),
                },
                "consent_audio": {
                    "mime_type": "audio/wav",
                    "data": base64.b64encode(consent_audio.read_bytes()).decode("ascii"),
                },
            },
        },
    }
    return http_post_json(
        GEMINI_VOICES_URL,
        headers={"x-goog-api-key": api_key},
        payload=payload,
        timeout_sec=180,
    )


def synthesize_gemini_tts(
    *,
    text: str,
    api_key: str,
    model: str = "gemini-3.8-flash-tts",
    voice_id: str | None = None,
    prebuilt_voice: str = "Charon",
    style_direction: str = "",
) -> tuple[bytes, str]:
    """Generate speech audio via Gemini 3.8 Flash TTS using either a cloned voice_id or prebuilt voice."""
    if voice_id:
        voice_config: dict[str, object] = {"voice": voice_id}
    else:
        voice_config = {"prebuiltVoiceConfig": {"voiceName": prebuilt_voice}}

    prompt_text = f"{style_direction}\n\n{text}" if style_direction else text
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": voice_config,
            },
        },
    }
    url = GEMINI_TTS_URL_TEMPLATE.format(model=model)
    resp = http_post_json(
        url,
        headers={"x-goog-api-key": api_key},
        payload=payload,
        timeout_sec=180,
    )
    return decode_gemini_audio_response(resp)


def cmd_create_voice(args: argparse.Namespace) -> int:
    api_key = require_env_var("GEMINI_API_KEY")
    resp = create_replicated_voice(
        source_audio=args.source_audio,
        consent_audio=args.consent_audio,
        display_name=args.name,
        model=args.model,
        store=not args.stateless,
        api_key=api_key,
    )
    out_json = PROJECT_ROOT / "artifacts/gemini_voice_profile.json"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(resp, indent=2, ensure_ascii=False), encoding="utf-8")
    voice_id = resp.get("id") or resp.get("voice", {}).get("id") or "(ver JSON)"
    print(f"Voz clonada criada com sucesso! ID: {voice_id}")
    print(f"Detalhes salvos em: {out_json}")
    return 0


def cmd_synthesize(args: argparse.Namespace) -> int:
    api_key = require_env_var("GEMINI_API_KEY")
    text = args.script.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Arquivo de roteiro vazio: {args.script}")

    audio_bytes, ext = synthesize_gemini_tts(
        text=text,
        api_key=api_key,
        model=args.model,
        voice_id=args.voice_id,
        prebuilt_voice=args.prebuilt_voice,
        style_direction=args.style,
    )
    output_path = args.output
    if output_path.suffix.lower() != ext:
        output_path = output_path.with_suffix(ext)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(audio_bytes)
    print(f"Áudio gerado na nuvem ({args.model}): {output_path} ({len(audio_bytes) / 1024:.1f} KB)")
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Clonagem e síntese de voz via Gemini 3.8 Flash TTS na nuvem.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("criar-voz", help="Cria voz clonada no Gemini (requer referência + consentimento)")
    p_create.add_argument("--source-audio", type=Path, required=True, help="WAV 24kHz mono (10-30s) da voz natural")
    p_create.add_argument("--consent-audio", type=Path, required=True, help="WAV 24kHz mono com a frase de consentimento")
    p_create.add_argument("--name", default="Voz Principal")
    p_create.add_argument("--model", default="gemini-3.8-flash-tts")
    p_create.add_argument("--stateless", action="store_true", help="Não armazenar voz no servidor (expira em 7 dias)")

    p_synth = sub.add_parser("sintetizar", help="Gera áudio a partir de um roteiro .txt")
    p_synth.add_argument("--script", type=Path, required=True, help="Arquivo .txt com o roteiro fonético")
    p_synth.add_argument("--output", type=Path, required=True, help="Arquivo .wav de saída")
    p_synth.add_argument("--voice-id", default=None, help="Voice ID clonada (voice_...) do Gemini")
    p_synth.add_argument("--prebuilt-voice", default="Charon", help="Voz padrão p/ teste de ritmo (ex.: Charon, Orus, Fenrir)")
    p_synth.add_argument("--model", default="gemini-3.8-flash-tts")
    p_synth.add_argument(
        "--style",
        default=(
            "Fale em português do Brasil (sotaque natural do Centro-Oeste), voz masculina madura, "
            "tom de empresário técnico conversando direto com a câmera em uma obra, ritmo firme, "
            "espontâneo, respeitando as pausas nas reticências sem soar robótico:"
        ),
        help="Instrução de direção vocal para o Gemini TTS",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.command == "criar-voz":
        return cmd_create_voice(args)
    return cmd_synthesize(args)


if __name__ == "__main__":
    raise SystemExit(main())
