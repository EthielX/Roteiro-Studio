#!/usr/bin/env python3
"""Auditoria acústica inteligente via Gemini na nuvem: detecta BGM, eco, ruído e melhores janelas limpas."""

from __future__ import annotations

import argparse
import base64
import json
import sys
import tempfile
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

from common import (  # noqa: E402
    VIDEO_EXTENSIONS,
    find_media_files,
    http_post_json,
    require_binary,
    require_env_var,
    run_subprocess,
)


def extract_mp3(video_path: Path, tmp_dir: Path, ffmpeg_bin: str) -> Path:
    out = tmp_dir / f"{video_path.stem}.mp3"
    run_subprocess([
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
        "24000",
        "-b:a",
        "96k",
        str(out),
    ])
    return out


def analyze_audio_quality_gemini(audio_path: Path, *, api_key: str, model: str = "gemini-3.5-flash-lite") -> dict:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    audio_b64 = base64.b64encode(audio_path.read_bytes()).decode("ascii")
    prompt = (
        "Você é um engenheiro de áudio avaliando se este áudio serve para clonagem de voz.\n"
        "Ouça atentamente e retorne EXCLUSIVAMENTE um JSON válido com estas chaves:\n"
        '{"tem_musica_bgm": true/false, "intensidade_musica": "nenhuma|baixa|media|alta", '
        '"ruido_ambiente": "silencioso|leve|moderado|alto", "eco_sala": "nenhum|leve|alto", '
        '"voz_solo": true/false, "nota_clonagem_0_a_10": 0, '
        '"melhor_trecho_limpo": "ex.: 00:05-00:20 ou nenhum", '
        '"resumo_tecnico": "1 frase objetiva em português"}'
    )
    resp = http_post_json(
        url,
        headers={"x-goog-api-key": api_key},
        payload={
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": "audio/mpeg", "data": audio_b64}},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.1},
        },
        timeout_sec=90,
    )
    text = resp["candidates"][0]["content"]["parts"][0]["text"].strip()
    start = text.find("{")
    end = text.rfind("}")
    return json.loads(text[start : end + 1])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output-json", type=Path, required=True)
    args = parser.parse_args()

    api_key = require_env_var("GEMINI_API_KEY")
    ffmpeg_bin = require_binary("ffmpeg")
    videos = find_media_files(args.input_dir, VIDEO_EXTENSIONS)
    results = []

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for v in videos:
            mp3 = extract_mp3(v, tmp_dir, ffmpeg_bin)
            info = analyze_audio_quality_gemini(mp3, api_key=api_key)
            entry = {"uploader": v.parent.name, "arquivo": v.name, **info}
            results.append(entry)
            print(
                f"[{entry['nota_clonagem_0_a_10']}/10] {v.parent.name}/{v.name} | "
                f"BGM={entry['intensidade_musica']} | Ruído={entry['ruido_ambiente']} | "
                f"Trecho={entry['melhor_trecho_limpo']} | {entry['resumo_tecnico']}",
                flush=True,
            )

    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
