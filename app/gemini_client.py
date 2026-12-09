"""100% Cloud Gemini API client with exponential backoff and automatic fallback."""

from __future__ import annotations

import base64
import json
import random
import time
import urllib.error
import urllib.request
from pathlib import Path

RETRYABLE_HTTP_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
GEMINI_URL_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class GeminiApiError(RuntimeError):
    """Raised when the upstream Gemini API fails after retries."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class GeminiClient:
    """Stateless HTTP client for Gemini text generation and audio transcription."""

    def __init__(
        self,
        *,
        api_key: str,
        primary_model: str = "gemini-3.5-flash",
        fallback_model: str = "gemini-3.5-flash-lite",
        transcribe_model: str = "gemini-3.5-flash-lite",
        max_retries: int = 4,
        base_delay_sec: float = 2.5,
    ) -> None:
        self._api_key = api_key
        self._primary_model = primary_model
        self._fallback_model = fallback_model
        self._transcribe_model = transcribe_model
        self._max_retries = max_retries
        self._base_delay_sec = base_delay_sec

    def _require_key(self) -> str:
        if not self._api_key:
            raise GeminiApiError("GEMINI_API_KEY não configurada no servidor.", status_code=503)
        return self._api_key

    def _post_json(self, model: str, payload: dict, timeout_sec: int = 120) -> dict:
        key = self._require_key()
        url = GEMINI_URL_TEMPLATE.format(model=model)
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "x-goog-api-key": key}

        last_err: GeminiApiError | None = None
        for attempt in range(self._max_retries + 1):
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:400]
                last_err = GeminiApiError(
                    f"Gemini HTTP {exc.code} ({model}): {detail}",
                    status_code=503 if exc.code in {429, 503} else 502,
                )
                if exc.code in RETRYABLE_HTTP_CODES and attempt < self._max_retries:
                    time.sleep(self._base_delay_sec * (2 ** attempt) + random.uniform(0.2, 0.8))
                    continue
                raise last_err from exc
            except urllib.error.URLError as exc:
                last_err = GeminiApiError(f"Falha de rede ao chamar Gemini ({model}): {exc.reason}", status_code=502)
                if attempt < self._max_retries and "Temporary failure in name resolution" not in str(exc.reason):
                    time.sleep(self._base_delay_sec * (2 ** attempt) + random.uniform(0.2, 0.8))
                    continue
                raise last_err from exc
        assert last_err is not None
        raise last_err

    @staticmethod
    def _extract_text(resp: dict) -> str:
        candidates = resp.get("candidates") or []
        if not candidates:
            raise GeminiApiError("Resposta do Gemini veio sem candidates.", status_code=502)
        parts = candidates[0].get("content", {}).get("parts") or []
        return "\n".join(str(p.get("text", "")) for p in parts).strip()

    def generate_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.4,
        model: str | None = None,
    ) -> str:
        """Generate text via primary model with automatic fallback on 429/503 spikes."""
        chosen = model or self._primary_model
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": temperature},
        }
        try:
            return self._extract_text(self._post_json(chosen, payload))
        except GeminiApiError as exc:
            if exc.status_code == 503 and self._fallback_model and chosen != self._fallback_model:
                return self._extract_text(self._post_json(self._fallback_model, payload))
            raise

    def transcribe_audio_verbatim(self, audio_path: Path) -> str:
        """Transcribe a lightweight MP3/WAV verbatim in Brazilian Portuguese preserving pauses."""
        mime = "audio/wav" if audio_path.suffix.lower() == ".wav" else "audio/mpeg"
        audio_b64 = base64.b64encode(audio_path.read_bytes()).decode("ascii")
        prompt = (
            "Transcrição fiel e literal da fala espontânea em português brasileiro. "
            "Mantenha gírias, contrações faladas (tá, né, pra, cê), conectivos reais e use "
            "reticências (...) e vírgulas onde houver pausas. "
            "Retorne APENAS o texto falado pelo locutor principal, sem títulos nem markdown."
        )
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": mime, "data": audio_b64}},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.1},
        }
        return self._extract_text(self._post_json(self._transcribe_model, payload, timeout_sec=120))
