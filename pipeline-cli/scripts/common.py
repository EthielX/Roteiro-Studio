"""Shared utilities, data models, media helpers, and stdlib Cloud HTTP helpers."""

from __future__ import annotations

import json
import mimetypes
import os
import random
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mov", ".mkv", ".webm", ".m4v"})
AUDIO_EXTENSIONS: frozenset[str] = frozenset({".wav", ".mp3", ".m4a", ".flac", ".ogg"})

SILENCE_DURATION_RE = re.compile(r"silence_duration:\s*([0-9]+(?:\.[0-9]+)?)")
LOUDNESS_I_RE = re.compile(r"^\s*I:\s*(-?[0-9]+(?:\.[0-9]+)?)\s+LUFS", re.MULTILINE)
LOUDNESS_LRA_RE = re.compile(r"^\s*LRA:\s*([0-9]+(?:\.[0-9]+)?)\s+LU", re.MULTILINE)
LOUDNESS_PEAK_RE = re.compile(r"^\s*Peak:\s*(-?[0-9]+(?:\.[0-9]+)?)\s+dBFS", re.MULTILINE)


@dataclass(frozen=True)
class LoudnessStats:
    integrated_lufs: float | None
    loudness_range_lu: float | None
    true_peak_dbfs: float | None


@dataclass(frozen=True)
class VideoAuditRecord:
    path: str
    uploader: str
    filename: str
    size_mb: float
    duration_sec: float
    width: int | None
    height: int | None
    fps: float | None
    video_codec: str | None
    audio_codec: str | None
    audio_sample_rate: int | None
    audio_channels: int | None
    audio_bitrate_kbps: float | None
    loudness: LoudnessStats
    silence_sec: float | None
    active_audio_sec: float
    audio_flag: str
    visual_flag: str
    notes: tuple[str, ...]


def load_env_file(env_path: Path | None = None) -> dict[str, str]:
    """Read key=value pairs from a local .env file without mutating os.environ."""
    path = env_path or (Path(__file__).resolve().parent.parent / ".env")
    values: dict[str, str] = {}
    if not path.exists():
        return values

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def require_env_var(name: str, env_path: Path | None = None) -> str:
    """Resolve a required API key from environment or .env file."""
    value = os.environ.get(name) or load_env_file(env_path).get(name)
    if not value:
        raise RuntimeError(
            f"Variável de ambiente '{name}' não configurada. "
            f"Defina no shell (export {name}=...) ou no arquivo .env do projeto."
        )
    return value


def require_binary(name: str) -> str:
    """Resolve an executable on PATH or raise a clear RuntimeError."""
    resolved = shutil.which(name)
    if not resolved:
        raise RuntimeError(
            f"Binário obrigatório '{name}' não encontrado no PATH. "
            f"Instale-o antes de executar esta etapa."
        )
    return resolved


def run_subprocess(cmd: Sequence[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run a command without shell interpolation and capture UTF-8 output."""
    return subprocess.run(
        list(cmd),
        check=check,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def find_media_files(root: Path, extensions: frozenset[str]) -> list[Path]:
    """Recursively collect media files matching extensions in deterministic order."""
    if not root.exists():
        raise FileNotFoundError(f"Diretório não encontrado: {root}")
    if root.is_file():
        return [root] if root.suffix.lower() in extensions else []
    files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in extensions]
    return sorted(files)


def parse_fraction(value: str | None) -> float | None:
    """Parse an ffprobe rational string like '30000/1001' into a float."""
    if not value or value in {"0/0", "N/A"}:
        return None
    if "/" in value:
        num_str, den_str = value.split("/", 1)
        try:
            den = float(den_str)
            return round(float(num_str) / den, 2) if den != 0 else None
        except ValueError:
            return None
    try:
        return round(float(value), 2)
    except ValueError:
        return None


def parse_ebur128_summary(stderr_text: str) -> LoudnessStats:
    """Extract integrated loudness, LRA, and peak from ffmpeg ebur128 output."""
    summary_idx = stderr_text.rfind("Summary:")
    tail = stderr_text[summary_idx:] if summary_idx != -1 else stderr_text

    def _extract(pattern: re.Pattern[str]) -> float | None:
        match = pattern.search(tail)
        return float(match.group(1)) if match else None

    return LoudnessStats(
        integrated_lufs=_extract(LOUDNESS_I_RE),
        loudness_range_lu=_extract(LOUDNESS_LRA_RE),
        true_peak_dbfs=_extract(LOUDNESS_PEAK_RE),
    )


def parse_silence_duration(stderr_text: str) -> float:
    """Sum detected silence intervals from ffmpeg silencedetect stderr."""
    return round(sum(float(m) for m in SILENCE_DURATION_RE.findall(stderr_text)), 2)


def format_mmss(seconds: float) -> str:
    """Format seconds as MM:SS."""
    total = max(0, int(round(seconds)))
    minutes, secs = divmod(total, 60)
    return f"{minutes:02d}:{secs:02d}"


def ffprobe_json(video_path: Path) -> dict:
    """Return parsed ffprobe JSON metadata for a media file."""
    ffprobe_bin = require_binary("ffprobe")
    proc = run_subprocess(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(video_path),
        ]
    )
    return json.loads(proc.stdout)


def safe_stem(path: Path, base_dir: Path | None = None) -> str:
    """Create a collision-resistant flat filename stem preserving uploader context."""
    if base_dir is not None:
        try:
            rel = path.relative_to(base_dir)
            parts = list(rel.parts[:-1]) + [path.stem]
            raw = "__".join(parts)
        except ValueError:
            raw = path.stem
    else:
        raw = path.stem
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("_")
    return cleaned or "media"


def ensure_directories(paths: Iterable[Path]) -> None:
    """Create directories if they do not exist."""
    for path in paths:
        path.mkdir(parents=True, exist_ok=True)


def encode_multipart_form(
    fields: Sequence[tuple[str, str]],
    files: Sequence[tuple[str, Path]],
) -> tuple[bytes, str]:
    """Encode multipart/form-data payload using only Python standard library."""
    boundary = f"----AvatarPipeline{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    for name, value in fields:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")

    for field_name, file_path in files:
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{file_path.name}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
        )
        chunks.append(file_path.read_bytes())
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


RETRYABLE_HTTP_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})


def http_post_bytes(
    url: str,
    *,
    body: bytes,
    headers: Mapping[str, str],
    timeout_sec: int = 180,
    max_retries: int = 4,
    base_delay_sec: float = 3.0,
) -> bytes:
    """Execute an HTTP POST request with exponential backoff on transient 429/5xx errors."""
    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        req = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            last_error = RuntimeError(f"Erro HTTP {exc.code} ao chamar {url}: {detail}")
            if exc.code in RETRYABLE_HTTP_CODES and attempt < max_retries:
                delay = base_delay_sec * (2 ** attempt) + random.uniform(0.2, 1.0)
                time.sleep(delay)
                continue
            raise last_error from exc
        except urllib.error.URLError as exc:
            last_error = RuntimeError(f"Falha de rede ao chamar {url}: {exc.reason}")
            if attempt < max_retries and "Temporary failure in name resolution" not in str(exc.reason):
                delay = base_delay_sec * (2 ** attempt) + random.uniform(0.2, 1.0)
                time.sleep(delay)
                continue
            raise last_error from exc
    assert last_error is not None
    raise last_error


def http_post_json(
    url: str,
    *,
    payload: Mapping[str, object],
    headers: Mapping[str, str],
    timeout_sec: int = 180,
) -> dict:
    """Send a JSON POST request and decode the JSON response."""
    merged_headers = {"Content-Type": "application/json", **headers}
    raw = http_post_bytes(
        url,
        body=json.dumps(payload).encode("utf-8"),
        headers=merged_headers,
        timeout_sec=timeout_sec,
    )
    return json.loads(raw.decode("utf-8"))
