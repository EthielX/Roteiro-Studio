"""Immutable domain models for the Roteiro API."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

VALID_INTENTS: tuple[str, ...] = ("tecnico", "historia", "cta")
VALID_STATUSES: tuple[str, ...] = ("draft", "approved", "rejected", "recorded")
VALID_JOB_STATUSES: tuple[str, ...] = ("queued", "running", "completed", "failed")


@dataclass(frozen=True)
class StyleProfile:
    id: int
    client_name: str
    niche_context: str
    manual_markdown: str
    default_cta: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StyleExample:
    id: str
    intent: str
    title: str
    content: str
    source_url: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ScriptRecord:
    id: str
    batch_date: str
    sequence_num: int
    intent: str
    title: str
    hook_idea: str
    angle: str
    cta: str
    campaign: str
    content: str
    target_seconds: int
    word_count: int
    est_seconds: int
    status: str
    qa_warnings: tuple[str, ...]
    notes: str
    revision_count: int
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["qa_warnings"] = list(self.qa_warnings)
        return data


@dataclass(frozen=True)
class JobRecord:
    id: str
    job_type: str
    status: str
    payload: dict[str, Any]
    result: dict[str, Any] | None
    error_message: str | None
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
