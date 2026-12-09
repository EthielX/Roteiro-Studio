#!/usr/bin/env python3
"""Etapa 3 — Extração leve de áudio (somente demux/transcode de áudio) + isolamento vocal em nuvem (ElevenLabs)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (
    VIDEO_EXTENSIONS,
    encode_multipart_form,
    ensure_directories,
    find_media_files,
    http_post_bytes,
    require_binary,
    require_env_var,
    run_subprocess,
    safe_stem,
)

ELEVENLABS_ISOLATION_URL = "https://api.elevenlabs.io/v1/audio-isolation"


def extract_audio_file(
    video_path: Path,
    output_path: Path,
    *,
    ffmpeg_bin: str,
    fmt: str = "wav",
    sample_rate: int = 44100,
) -> Path:
    """Extract lightweight audio track without touching the video stream."""
    if fmt == "mp3":
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-vn",
            "-i",
            str(video_path),
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-b:a",
            "128k",
            str(output_path),
        ]
    else:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-vn",
            "-i",
            str(video_path),
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-sample_fmt",
            "s16",
            str(output_path),
        ]
    run_subprocess(cmd)
    return output_path


def isolate_vocals_elevenlabs_cloud(audio_path: Path, output_path: Path, *, api_key: str) -> Path:
    """Send audio to ElevenLabs Cloud Audio Isolation API (zero local AI / zero CPU)."""
    body, content_type = encode_multipart_form(
        fields=[],
        files=[("audio", audio_path)],
    )
    cleaned_bytes = http_post_bytes(
        ELEVENLABS_ISOLATION_URL,
        body=body,
        headers={
            "xi-api-key": api_key,
            "Content-Type": content_type,
        },
        timeout_sec=300,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(cleaned_bytes)
    return output_path


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extrai áudio leve para upload nas APIs na nuvem (e opcionalmente limpa via ElevenLabs Cloud)."
    )
    parser.add_argument("--input-dir", type=Path, required=True, help="Pasta com os vídeos selecionados")
    parser.add_argument("--output-dir", type=Path, required=True, help="Pasta de destino para os áudios")
    parser.add_argument(
        "--format",
        choices=("wav", "mp3"),
        default="mp3",
        help="mp3 (leve p/ upload em APIs de transcrição) ou wav (16-bit mono p/ clonagem de voz)",
    )
    parser.add_argument("--sample-rate", type=int, choices=(16000, 24000, 44100), default=44100)
    parser.add_argument(
        "--isolate-cloud",
        action="store_true",
        help="Envia o áudio para limpeza na nuvem via ElevenLabs Audio Isolation API (requer ELEVENLABS_API_KEY)",
    )
    parser.add_argument("--isolated-dir", type=Path, default=None, help="Pasta para salvar áudios limpos pela nuvem")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    ffmpeg_bin = require_binary("ffmpeg")
    api_key = require_env_var("ELEVENLABS_API_KEY") if args.isolate_cloud else ""

    videos = find_media_files(args.input_dir, VIDEO_EXTENSIONS)
    if not videos:
        print(f"Nenhum vídeo encontrado em: {args.input_dir}", file=sys.stderr)
        return 1

    ensure_directories([args.output_dir])
    isolated_dir = args.isolated_dir or (args.output_dir.parent / "03_isolados_nuvem")

    for video in videos:
        stem = safe_stem(video, args.input_dir)
        out_audio = args.output_dir / f"{stem}.{args.format}"
        extract_audio_file(
            video,
            out_audio,
            ffmpeg_bin=ffmpeg_bin,
            fmt=args.format,
            sample_rate=args.sample_rate,
        )
        print(f"[AUDIO] {video.name} -> {out_audio.name}")

        if args.isolate_cloud:
            isolated_path = isolated_dir / f"{stem}_clean.mp3"
            isolate_vocals_elevenlabs_cloud(out_audio, isolated_path, api_key=api_key)
            print(f"[CLOUD-ISOLATION] {out_audio.name} -> {isolated_path}")

    print(f"Concluído: {len(videos)} áudios preparados em {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
