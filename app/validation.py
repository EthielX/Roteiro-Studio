"""Strict schema validation and structured 422 error helpers."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from app.models import VALID_INTENTS, VALID_STATUSES

INSTAGRAM_HOSTS: frozenset[str] = frozenset({"instagram.com", "www.instagram.com", "m.instagram.com"})
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_SCRIPTS_PER_REQUEST = 10


@dataclass(frozen=True)
class FieldError:
    field: str
    message: str
    code: str

    def to_dict(self) -> dict[str, str]:
        return {"field": self.field, "message": self.message, "code": self.code}


class ValidationError(Exception):
    """Raised when request data fails schema or semantic validation."""

    def __init__(self, details: list[FieldError], message: str = "Validação de entrada falhou") -> None:
        super().__init__(message)
        self.message = message
        self.details = details


def validate_date_str(value: Any, field: str = "date") -> str:
    if not isinstance(value, str) or not DATE_RE.match(value):
        raise ValidationError([FieldError(field, "Formato deve ser YYYY-MM-DD", "invalid_date")])
    try:
        dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError([FieldError(field, "Data inválida no calendário", "invalid_date")]) from exc
    return value


def validate_instagram_url(url: Any, field: str = "urls") -> str:
    """Strictly allow only https://instagram.com/... URLs to prevent SSRF/injection."""
    if not isinstance(url, str) or not url.strip():
        raise ValidationError([FieldError(field, "URL deve ser uma string não vazia", "invalid_url")])
    cleaned = url.strip()
    if len(cleaned) > 500 or any(ch in cleaned for ch in ("\n", "\r", "\t", " ")):
        raise ValidationError([FieldError(field, "URL contém caracteres inválidos", "invalid_url")])
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in INSTAGRAM_HOSTS or not parsed.path or parsed.path == "/":
        raise ValidationError([
            FieldError(field, f"Apenas URLs públicas https://www.instagram.com/... são aceitas: {cleaned}", "invalid_host")
        ])
    return cleaned


def validate_style_profile_update(body: dict[str, Any]) -> dict[str, str]:
    errors: list[FieldError] = []
    out: dict[str, str] = {}
    for key, max_len in (("client_name", 120), ("niche_context", 2000), ("manual_markdown", 50000), ("default_cta", 500)):
        if key in body:
            val = body[key]
            if not isinstance(val, str) or not val.strip():
                errors.append(FieldError(key, "Deve ser texto não vazio", "invalid_type"))
            elif len(val) > max_len:
                errors.append(FieldError(key, f"Máximo de {max_len} caracteres", "max_length"))
            else:
                out[key] = val.strip()
    if not out and not errors:
        errors.append(FieldError("body", "Informe ao menos um campo para atualizar", "empty_update"))
    if errors:
        raise ValidationError(errors)
    return out


def validate_create_example(body: dict[str, Any]) -> dict[str, str]:
    errors: list[FieldError] = []
    intent = str(body.get("intent", "")).strip().lower()
    title = str(body.get("title", "")).strip()
    content = str(body.get("content", "")).strip()
    source_url = str(body.get("source_url", "")).strip()

    if intent not in VALID_INTENTS:
        errors.append(FieldError("intent", f"Deve ser um de: {', '.join(VALID_INTENTS)}", "invalid_choice"))
    if not title or len(title) > 160:
        errors.append(FieldError("title", "Obrigatório (1–160 caracteres)", "invalid_length"))
    if not content or len(content) < 20 or len(content) > 15000:
        errors.append(FieldError("content", "Obrigatório (20–15000 caracteres)", "invalid_length"))
    if source_url:
        try:
            source_url = validate_instagram_url(source_url, field="source_url")
        except ValidationError as exc:
            errors.extend(exc.details)
    if errors:
        raise ValidationError(errors)
    return {"intent": intent, "title": title, "content": content, "source_url": source_url}


def validate_ingest_instagram(body: dict[str, Any]) -> dict[str, Any]:
    errors: list[FieldError] = []
    raw_urls = body.get("urls")
    if not isinstance(raw_urls, list) or not raw_urls:
        raise ValidationError([FieldError("urls", "Informe uma lista com 1 a 20 URLs do Instagram", "required")])
    if len(raw_urls) > 20:
        raise ValidationError([FieldError("urls", "Máximo de 20 URLs por requisição", "max_items")])

    urls: list[str] = []
    for idx, item in enumerate(raw_urls):
        try:
            urls.append(validate_instagram_url(item, field=f"urls[{idx}]"))
        except ValidationError as exc:
            errors.extend(exc.details)

    rebuild_manual = bool(body.get("rebuild_manual", True))
    sync = bool(body.get("sync", False))
    if errors:
        raise ValidationError(errors)
    return {"urls": urls, "rebuild_manual": rebuild_manual, "sync": sync}


def validate_create_batch(body: dict[str, Any]) -> dict[str, Any]:
    errors: list[FieldError] = []
    count_raw = body.get("count", MAX_SCRIPTS_PER_REQUEST)
    if not isinstance(count_raw, int) or isinstance(count_raw, bool) or not (1 <= count_raw <= MAX_SCRIPTS_PER_REQUEST):
        errors.append(FieldError("count", f"Deve ser inteiro entre 1 e {MAX_SCRIPTS_PER_REQUEST} por requisição", "out_of_range"))

    date_val = body.get("date") or dt.date.today().isoformat()
    try:
        date_str = validate_date_str(date_val, field="date")
    except ValidationError as exc:
        errors.extend(exc.details)
        date_str = dt.date.today().isoformat()

    campaign = str(body.get("campaign", "")).strip()
    if len(campaign) > 500:
        errors.append(FieldError("campaign", "Máximo de 500 caracteres", "max_length"))

    intents = body.get("intents")
    validated_intents: list[str] | None = None
    if intents is not None:
        if not isinstance(intents, list) or not intents or any(str(i).lower() not in VALID_INTENTS for i in intents):
            errors.append(FieldError("intents", f"Lista inválida; valores aceitos: {', '.join(VALID_INTENTS)}", "invalid_choice"))
        else:
            validated_intents = [str(i).lower() for i in intents]

    if errors:
        raise ValidationError(errors)
    return {
        "count": int(count_raw),
        "date": date_str,
        "campaign": campaign,
        "intents": validated_intents,
        "sync": bool(body.get("sync", False)),
    }


def validate_patch_script(body: dict[str, Any]) -> dict[str, Any]:
    errors: list[FieldError] = []
    out: dict[str, Any] = {}
    if "title" in body:
        val = str(body["title"]).strip()
        if not val or len(val) > 200:
            errors.append(FieldError("title", "Deve ter 1–200 caracteres", "invalid_length"))
        else:
            out["title"] = val
    if "content" in body:
        val = str(body["content"]).strip()
        if not val or len(val) > 10000:
            errors.append(FieldError("content", "Deve ter 1–10000 caracteres", "invalid_length"))
        else:
            out["content"] = val
    if "intent" in body:
        val = str(body["intent"]).strip().lower()
        if val not in VALID_INTENTS:
            errors.append(FieldError("intent", f"Valores aceitos: {', '.join(VALID_INTENTS)}", "invalid_choice"))
        else:
            out["intent"] = val
    if "cta" in body:
        out["cta"] = str(body["cta"]).strip()[:300]
    if "notes" in body:
        out["notes"] = str(body["notes"]).strip()[:1000]
    if "target_seconds" in body:
        ts = body["target_seconds"]
        if not isinstance(ts, int) or isinstance(ts, bool) or not (15 <= ts <= 180):
            errors.append(FieldError("target_seconds", "Deve ser inteiro entre 15 e 180", "out_of_range"))
        else:
            out["target_seconds"] = ts

    if not out and not errors:
        errors.append(FieldError("body", "Informe ao menos um campo para editar", "empty_update"))
    if errors:
        raise ValidationError(errors)
    return out


def validate_status_transition(body: dict[str, Any]) -> dict[str, str]:
    status = str(body.get("status", "")).strip().lower()
    if status not in VALID_STATUSES:
        raise ValidationError([
            FieldError("status", f"Status inválido. Use: {', '.join(VALID_STATUSES)}", "invalid_choice")
        ])
    notes = str(body.get("notes", "")).strip()[:1000]
    return {"status": status, "notes": notes}


def validate_regenerate_script(body: dict[str, Any]) -> dict[str, Any]:
    instruction = str(body.get("instruction", "")).strip()
    if len(instruction) > 1000:
        raise ValidationError([FieldError("instruction", "Máximo de 1000 caracteres", "max_length")])
    target_seconds = body.get("target_seconds")
    if target_seconds is not None:
        if not isinstance(target_seconds, int) or isinstance(target_seconds, bool) or not (15 <= target_seconds <= 180):
            raise ValidationError([FieldError("target_seconds", "Deve ser inteiro entre 15 e 180", "out_of_range")])
    return {"instruction": instruction, "target_seconds": target_seconds}
