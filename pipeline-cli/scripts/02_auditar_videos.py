#!/usr/bin/env python3
"""Etapa 2 — Auditoria técnica leve de vídeos (somente metadados ffprobe + áudio opcional; zero CPU pesada)."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (
    LoudnessStats,
    VIDEO_EXTENSIONS,
    VideoAuditRecord,
    ffprobe_json,
    find_media_files,
    format_mmss,
    parse_ebur128_summary,
    parse_fraction,
    parse_silence_duration,
    require_binary,
    run_subprocess,
)

TARGET_MIN_VOICE_MINUTES = 15.0
TARGET_IDEAL_VOICE_MINUTES = 30.0


def evaluate_flags(
    *,
    width: int | None,
    height: int | None,
    audio_sample_rate: int | None,
    loudness: LoudnessStats,
    silence_ratio: float | None,
) -> tuple[str, str, tuple[str, ...]]:
    """Classify technical suitability heuristics for Track A (audio) and Track C (visual)."""
    notes: list[str] = []

    audio_issues = 0
    if audio_sample_rate is None:
        audio_issues += 2
        notes.append("Sem faixa de áudio detectada")
    elif audio_sample_rate < 24000:
        audio_issues += 1
        notes.append(f"Taxa de amostragem baixa ({audio_sample_rate} Hz)")

    if loudness.true_peak_dbfs is not None and loudness.true_peak_dbfs >= -0.2:
        audio_issues += 1
        notes.append(f"Pico próximo de clipping ({loudness.true_peak_dbfs:.1f} dBFS)")

    if loudness.loudness_range_lu is not None and loudness.loudness_range_lu < 3.0:
        notes.append(f"Faixa dinâmica estreita ({loudness.loudness_range_lu:.1f} LU — possível compressão forte ou BGM)")

    if silence_ratio is not None and silence_ratio < 0.03:
        notes.append("Quase sem pausas silenciosas (checar presença de BGM/música contínua)")

    if audio_issues >= 2:
        audio_flag = "REJEITAR"
    elif audio_issues == 1 or (silence_ratio is not None and silence_ratio < 0.03):
        audio_flag = "REVISAR (ouvir)"
    else:
        audio_flag = "CANDIDATO (ouvir)"

    min_dim = min(width, height) if (width and height) else 0
    if min_dim >= 1080:
        visual_flag = "1080p+ (checar cortes)"
    elif min_dim >= 720:
        visual_flag = "720p (checar cortes)"
    else:
        visual_flag = "BAIXA RES"
        notes.append(f"Resolução abaixo de 720p ({width}x{height})")

    return audio_flag, visual_flag, tuple(notes)


def measure_audio_metrics(video_path: Path, ffmpeg_bin: str) -> tuple[LoudnessStats, float]:
    """Measure audio-only EBU R128 loudness and silence duration (never decodes video)."""
    ebur_proc = run_subprocess(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-vn",
            "-i",
            str(video_path),
            "-map",
            "0:a:0",
            "-af",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ],
        check=True,
    )
    loudness = parse_ebur128_summary(ebur_proc.stderr)

    silence_proc = run_subprocess(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-vn",
            "-i",
            str(video_path),
            "-map",
            "0:a:0",
            "-af",
            "silencedetect=noise=-35dB:d=0.6",
            "-f",
            "null",
            "-",
        ],
        check=True,
    )
    silence_sec = parse_silence_duration(silence_proc.stderr)
    return loudness, silence_sec


def audit_single_video(
    video_path: Path,
    root_dir: Path,
    *,
    include_audio_stats: bool,
    ffmpeg_bin: str | None,
) -> VideoAuditRecord:
    """Collect instant ffprobe metadata (and optional lightweight audio-only stats)."""
    probe = ffprobe_json(video_path)
    fmt = probe.get("format", {})
    streams = probe.get("streams", [])

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})

    duration_sec = round(float(fmt.get("duration") or v_stream.get("duration") or 0.0), 2)
    size_mb = round(video_path.stat().st_size / (1024 * 1024), 2)
    width = int(v_stream["width"]) if v_stream.get("width") else None
    height = int(v_stream["height"]) if v_stream.get("height") else None
    fps = parse_fraction(v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate"))
    audio_sr = int(a_stream["sample_rate"]) if a_stream.get("sample_rate") else None
    audio_ch = int(a_stream["channels"]) if a_stream.get("channels") else None
    audio_br = round(int(a_stream["bit_rate"]) / 1000.0, 1) if a_stream.get("bit_rate") else None

    if include_audio_stats and a_stream and ffmpeg_bin:
        loudness, silence_sec = measure_audio_metrics(video_path, ffmpeg_bin)
        active_audio_sec = round(max(0.0, duration_sec - silence_sec), 2)
        silence_ratio: float | None = (silence_sec / duration_sec) if duration_sec > 0 else 1.0
    else:
        loudness = LoudnessStats(None, None, None)
        silence_sec = None
        active_audio_sec = duration_sec if a_stream else 0.0
        silence_ratio = None

    audio_flag, visual_flag, notes = evaluate_flags(
        width=width,
        height=height,
        audio_sample_rate=audio_sr,
        loudness=loudness,
        silence_ratio=silence_ratio,
    )

    uploader = video_path.parent.name if video_path.parent != root_dir else "raiz"
    return VideoAuditRecord(
        path=str(video_path),
        uploader=uploader,
        filename=video_path.name,
        size_mb=size_mb,
        duration_sec=duration_sec,
        width=width,
        height=height,
        fps=fps,
        video_codec=v_stream.get("codec_name"),
        audio_codec=a_stream.get("codec_name"),
        audio_sample_rate=audio_sr,
        audio_channels=audio_ch,
        audio_bitrate_kbps=audio_br,
        loudness=loudness,
        silence_sec=silence_sec,
        active_audio_sec=active_audio_sec,
        audio_flag=audio_flag,
        visual_flag=visual_flag,
        notes=notes,
    )


def render_markdown_report(records: list[VideoAuditRecord], input_dir: Path) -> str:
    """Format audit results as an actionable Markdown report grouped by uploader."""
    total_sec = sum(r.duration_sec for r in records)
    total_active_sec = sum(r.active_audio_sec for r in records)
    total_min = total_sec / 60.0
    active_min = total_active_sec / 60.0
    gap_min = max(0.0, TARGET_MIN_VOICE_MINUTES - active_min)

    by_uploader: dict[str, list[VideoAuditRecord]] = {}
    for rec in records:
        by_uploader.setdefault(rec.uploader, []).append(rec)

    lines = [
        "# Relatório de Auditoria Técnica de Vídeos (Modo Leve)",
        "",
        f"- **Pasta analisada:** `{input_dir}`",
        f"- **Total de vídeos:** {len(records)}",
        f"- **Duração bruta total:** `{format_mmss(total_sec)}` ({total_min:.2f} min)",
        f"- **Duração de áudio estimado:** `{format_mmss(total_active_sec)}` ({active_min:.2f} min)",
        f"- **Meta Trilha A (clonagem de voz em nuvem):** {TARGET_MIN_VOICE_MINUTES:.0f}–{TARGET_IDEAL_VOICE_MINUTES:.0f} min líquidos "
        f"(faltam ~**{gap_min:.1f} min** para o mínimo recomendado)",
        "",
        "## Resumo por Perfil / Pasta",
        "",
        "| Perfil / Pasta | Vídeos | Duração Bruta | Tamanho Total |",
        "| :--- | :---: | :---: | :---: |",
    ]

    for uploader, group in sorted(by_uploader.items()):
        g_dur = sum(r.duration_sec for r in group)
        g_mb = sum(r.size_mb for r in group)
        lines.append(
            f"| **{uploader}** | {len(group)} | {format_mmss(g_dur)} ({g_dur/60:.2f} min) | {g_mb:.1f} MB |"
        )

    lines.extend([
        "",
        "## Detalhamento por Vídeo",
        "",
        "| Perfil | Arquivo | Duração | Vídeo (Res / FPS) | Áudio (Codec / Hz / kbps) | Loudness (I / LRA) | Trilha A (Voz) | Trilha C (Visual) |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
    ])

    for r in records:
        res_str = f"{r.width}x{r.height} @ {r.fps or '?'}fps" if r.width and r.height else "N/A"
        aud_str = (
            f"{r.audio_codec or '?'} / {r.audio_sample_rate or '?'}Hz / {r.audio_bitrate_kbps or '?'}k"
            if r.audio_codec
            else "Sem áudio"
        )
        if r.loudness.integrated_lufs is not None:
            lra = f"{r.loudness.loudness_range_lu:.1f} LU" if r.loudness.loudness_range_lu is not None else "N/A"
            loud_str = f"{r.loudness.integrated_lufs:.1f} LUFS / {lra}"
        else:
            loud_str = "—"
        lines.append(
            f"| {r.uploader} | `{r.filename}` | {format_mmss(r.duration_sec)} "
            f"| {res_str} | {aud_str} | {loud_str} | {r.audio_flag} | {r.visual_flag} |"
        )

    lines.extend(["", "## Observações Automáticas por Arquivo", ""])
    for r in records:
        note_text = "; ".join(r.notes) if r.notes else "Metadados OK (validar ouvido humano para BGM/eco)."
        lines.append(f"- **`{r.uploader}/{r.filename}`**: {note_text}")

    lines.extend([
        "",
        "## Checklist Manual Antes de Enviar para a Nuvem",
        "",
        "1. **Separar por locutor:** confirmar se todos os canais/perfis coletados têm o mesmo locutor ou pessoas diferentes.",
        "2. **Ouvir 10–15s de cada vídeo:** vídeos com música de fundo (BGM) alta devem ficar fora da Trilha A (ou testar apenas se for ruído leve via isolamento de voz na nuvem).",
        "3. **Expandir coleta para a meta:** adicione vídeos secos (lapela/sem música) para chegar a 15–30 min líquidos na Trilha A e Stories/lives/Q&A para a Trilha B.",
        "4. **Checar visualmente (Trilha C):** confirmar ausência de *jump cuts* rápidos e legendas sobre a boca/queixo.",
        "",
    ])
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Auditoria técnica leve de vídeos (zero decodificação de vídeo).")
    parser.add_argument("--input-dir", type=Path, required=True, help="Pasta contendo os vídeos (.mp4, etc.)")
    parser.add_argument("--output-md", type=Path, required=True, help="Caminho de saída do relatório Markdown")
    parser.add_argument("--output-json", type=Path, default=None, help="Caminho opcional de saída em JSON")
    parser.add_argument(
        "--audio-stats",
        action="store_true",
        help="Mede também Loudness (EBU R128) e silêncio somente na faixa de áudio (leve, não decodifica vídeo)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    require_binary("ffprobe")
    ffmpeg_bin = require_binary("ffmpeg") if args.audio_stats else None

    videos = find_media_files(args.input_dir, VIDEO_EXTENSIONS)
    if not videos:
        print(f"Nenhum vídeo encontrado em: {args.input_dir}", file=sys.stderr)
        return 1

    records = [
        audit_single_video(
            v,
            args.input_dir,
            include_audio_stats=args.audio_stats,
            ffmpeg_bin=ffmpeg_bin,
        )
        for v in videos
    ]
    report_md = render_markdown_report(records, args.input_dir)

    args.output_md.parent.mkdir(parents=True, exist_ok=True)
    args.output_md.write_text(report_md, encoding="utf-8")

    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(
            json.dumps([asdict(r) for r in records], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    print(f"Auditoria leve concluída: {len(records)} vídeos analisados.")
    print(f"Relatório Markdown: {args.output_md}")
    if args.output_json:
        print(f"Relatório JSON:     {args.output_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
