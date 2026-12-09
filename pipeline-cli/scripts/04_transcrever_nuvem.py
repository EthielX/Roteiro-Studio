#!/usr/bin/env python3
"""Etapa 4 (Trilha B) — Transcrição verbatim em PT-BR 100% na nuvem (Groq Whisper, OpenAI ou ElevenLabs Scribe)."""

from __future__ import annotations

import argparse
import base64
import json
import sys
import tempfile
from pathlib import Path
from typing import Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (
    AUDIO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    encode_multipart_form,
    ensure_directories,
    find_media_files,
    http_post_bytes,
    http_post_json,
    require_binary,
    require_env_var,
    run_subprocess,
    safe_stem,
)

MEDIA_EXTENSIONS: frozenset[str] = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS

PROVIDER_CONFIG: dict[str, dict[str, str]] = {
    "gemini": {
        "url": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        "env": "GEMINI_API_KEY",
        "default_model": "gemini-3.5-flash-lite",
    },
    "groq": {
        "url": "https://api.groq.com/openai/v1/audio/transcriptions",
        "env": "GROQ_API_KEY",
        "default_model": "whisper-large-v3",
    },
    "openai": {
        "url": "https://api.openai.com/v1/audio/transcriptions",
        "env": "OPENAI_API_KEY",
        "default_model": "whisper-1",
    },
    "elevenlabs": {
        "url": "https://api.elevenlabs.io/v1/speech-to-text",
        "env": "ELEVENLABS_API_KEY",
        "default_model": "scribe_v1",
    },
}

DEFAULT_VERBATIM_PROMPT = (
    "Transcrição fiel e literal da fala espontânea em português brasileiro. "
    "Manter gírias, contrações faladas como tá, né, pra, cê, conectivos como "
    "cara, olha só, na prática, e usar reticências (...) e vírgulas onde houver pausas."
)


def format_phonetic_transcript(
    segments: Sequence[dict],
    *,
    pause_ellipsis_sec: float = 0.85,
) -> str:
    """Assemble verbatim text inserting phonetic pause markers on long pauses."""
    parts: list[str] = []
    prev_end: float | None = None

    for seg in segments:
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        start = float(seg.get("start", 0.0))
        end = float(seg.get("end", start))

        if prev_end is not None and (start - prev_end) >= pause_ellipsis_sec:
            if parts and not parts[-1].endswith(("...", "?", "!")):
                parts[-1] = f"{parts[-1].rstrip(',.')}..."
        parts.append(text)
        prev_end = end

    return " ".join(parts).strip()


def format_srt_timestamp(seconds: float) -> str:
    """Format seconds as SRT timestamp HH:MM:SS,mmm."""
    ms_total = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def build_srt(segments: Sequence[dict]) -> str:
    """Render segments into standard SRT subtitle format."""
    blocks: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        start_ts = format_srt_timestamp(float(seg["start"]))
        end_ts = format_srt_timestamp(float(seg["end"]))
        text = str(seg["text"]).strip()
        blocks.append(f"{idx}\n{start_ts} --> {end_ts}\n{text}\n")
    return "\n".join(blocks)


def normalize_provider_response(provider: str, payload: dict) -> tuple[str, list[dict]]:
    """Normalize Gemini/Groq/OpenAI/ElevenLabs JSON outputs into (text, segments)."""
    if provider == "gemini":
        candidates = payload.get("candidates") or []
        parts = candidates[0]["content"]["parts"] if candidates else []
        text = "\n".join(str(p.get("text", "")).strip() for p in parts).strip()
        return text, []

    if provider in {"groq", "openai"}:
        raw_segments = payload.get("segments") or []
        segments = [
            {
                "start": round(float(s.get("start", 0.0)), 3),
                "end": round(float(s.get("end", 0.0)), 3),
                "text": str(s.get("text", "")).strip(),
            }
            for s in raw_segments
            if str(s.get("text", "")).strip()
        ]
        if segments:
            return format_phonetic_transcript(segments), segments
        return str(payload.get("text", "")).strip(), []

    # ElevenLabs Scribe returns words[] + text
    words = [w for w in (payload.get("words") or []) if w.get("type", "word") == "word"]
    if not words:
        return str(payload.get("text", "")).strip(), []

    segments: list[dict] = []
    bucket: list[dict] = []
    for w in words:
        if bucket and (float(w.get("start", 0.0)) - float(bucket[-1].get("end", 0.0))) >= 0.85:
            segments.append({
                "start": round(float(bucket[0].get("start", 0.0)), 3),
                "end": round(float(bucket[-1].get("end", 0.0)), 3),
                "text": " ".join(str(x.get("text", "")).strip() for x in bucket).strip(),
            })
            bucket = []
        bucket.append(w)
    if bucket:
        segments.append({
            "start": round(float(bucket[0].get("start", 0.0)), 3),
            "end": round(float(bucket[-1].get("end", 0.0)), 3),
            "text": " ".join(str(x.get("text", "")).strip() for x in bucket).strip(),
        })
    return format_phonetic_transcript(segments), segments


def ensure_light_audio_for_upload(media_path: Path, tmp_dir: Path) -> Path:
    """If input is a video, quickly extract mono 64k MP3 so uploads stay small and fast."""
    if media_path.suffix.lower() in AUDIO_EXTENSIONS:
        return media_path
    ffmpeg_bin = require_binary("ffmpeg")
    out_mp3 = tmp_dir / f"{media_path.stem}.mp3"
    run_subprocess([
        ffmpeg_bin,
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
    ])
    return out_mp3


def transcribe_cloud(audio_path: Path, *, provider: str, model: str, api_key: str) -> dict:
    """Send audio file to Cloud STT/Audio API and return raw JSON payload."""
    cfg = PROVIDER_CONFIG[provider]
    if provider == "gemini":
        audio_b64 = base64.b64encode(audio_path.read_bytes()).decode("ascii")
        mime_type = "audio/wav" if audio_path.suffix.lower() == ".wav" else "audio/mpeg"
        url = cfg["url"].format(model=model)
        return http_post_json(
            url,
            headers={"x-goog-api-key": api_key},
            payload={
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {
                                "text": (
                                    f"{DEFAULT_VERBATIM_PROMPT} "
                                    "Retorne APENAS a transcrição literal falada do locutor principal, "
                                    "sem títulos, sem comentários e sem markdown."
                                )
                            },
                            {"inline_data": {"mime_type": mime_type, "data": audio_b64}},
                        ],
                    }
                ],
                "generationConfig": {"temperature": 0.1},
            },
            timeout_sec=90,
        )

    if provider in {"groq", "openai"}:
        body, content_type = encode_multipart_form(
            fields=[
                ("model", model),
                ("language", "pt"),
                ("response_format", "verbose_json"),
                ("prompt", DEFAULT_VERBATIM_PROMPT),
            ],
            files=[("file", audio_path)],
        )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": content_type,
        }
    else:
        body, content_type = encode_multipart_form(
            fields=[
                ("model_id", model),
                ("language_code", "por"),
                ("timestamps_granularity", "word"),
            ],
            files=[("file", audio_path)],
        )
        headers = {
            "xi-api-key": api_key,
            "Content-Type": content_type,
        }

    raw = http_post_bytes(cfg["url"], body=body, headers=headers, timeout_sec=300)
    return json.loads(raw.decode("utf-8"))


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Transcreve vídeos/áudios em PT-BR 100% na nuvem (zero IA local)."
    )
    parser.add_argument("--input-dir", type=Path, required=True, help="Pasta com vídeos ou áudios")
    parser.add_argument("--output-dir", type=Path, required=True, help="Pasta para salvar transcrições")
    parser.add_argument(
        "--provider",
        choices=("gemini", "groq", "openai", "elevenlabs"),
        default="gemini",
        help="Provedor de transcrição em nuvem (padrão: gemini)",
    )
    parser.add_argument("--model", default=None, help="Sobrescreve o modelo padrão do provedor")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    cfg = PROVIDER_CONFIG[args.provider]
    api_key = require_env_var(cfg["env"])
    model = args.model or cfg["default_model"]

    files = find_media_files(args.input_dir, MEDIA_EXTENSIONS)
    if not files:
        print(f"Nenhum arquivo de mídia encontrado em: {args.input_dir}", file=sys.stderr)
        return 1

    ensure_directories([args.output_dir])
    corpus_blocks: list[str] = []

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for media_path in files:
            stem = safe_stem(media_path, args.input_dir)
            upload_file = ensure_light_audio_for_upload(media_path, tmp_dir)
            payload = transcribe_cloud(upload_file, provider=args.provider, model=model, api_key=api_key)
            phonetic_text, segments = normalize_provider_response(args.provider, payload)

            (args.output_dir / f"{stem}.txt").write_text(phonetic_text + "\n", encoding="utf-8")
            if segments:
                (args.output_dir / f"{stem}.srt").write_text(build_srt(segments), encoding="utf-8")
            (args.output_dir / f"{stem}.json").write_text(
                json.dumps(payload, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

            corpus_blocks.append(f"=== ARQUIVO: {media_path.name} ===\n{phonetic_text}\n")
            print(f"[CLOUD-STT:{args.provider}] {media_path.name} -> {len(phonetic_text.split())} palavras", flush=True)

    corpus_path = args.output_dir / "corpus_completo.txt"
    corpus_path.write_text("\n".join(corpus_blocks), encoding="utf-8")
    print(f"Corpus consolidado salvo em: {corpus_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
