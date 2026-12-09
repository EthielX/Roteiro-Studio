"""Script generation, batch orchestration (10/day), QA validation, regeneration, and export."""

from __future__ import annotations

import concurrent.futures
import json
import re
from typing import Any, Sequence

from app.gemini_client import GeminiClient
from app.models import ScriptRecord, StyleExample, VALID_INTENTS
from app.repository import Repository

AI_CLICHES: tuple[str, ...] = (
    "no cenário atual",
    "é fundamental ressaltar",
    "vale destacar",
    "mergulhe fundo",
    "desvendar",
    "em um mundo cada vez mais",
    "revolucionário",
    "jornada transformadora",
    "sem precedentes",
    "neste vídeo vamos explorar",
)

DEFAULT_INTENT_MIX: tuple[str, ...] = (
    "tecnico",
    "tecnico",
    "tecnico",
    "tecnico",
    "historia",
    "historia",
    "historia",
    "cta",
    "cta",
    "cta",
)


def compute_speech_metrics(content: str) -> tuple[int, int]:
    """Return (word_count, estimated_seconds) assuming ~2.4 words/sec (~145 wpm)."""
    words = len(content.split())
    return words, max(1, round(words / 2.4))


def check_script_qa(content: str, target_seconds: int) -> tuple[str, ...]:
    """Run automated TTS-readiness and anti-AI-cliché QA checks."""
    warnings: list[str] = []
    lower = content.lower()
    for cliche in AI_CLICHES:
        if cliche in lower:
            warnings.append(f"Clichê de IA detectado: '{cliche}'")
    if "**" in content or re.search(r"^#{1,6}\s", content, re.MULTILINE):
        warnings.append("Contém marcação Markdown (remover antes do TTS)")
    if re.search(r"\[[^\]]{2,30}\]", content):
        warnings.append("Contém marcação entre colchetes (ex.: cena/emoção)")

    words, _ = compute_speech_metrics(content)
    expected = max(30, int(target_seconds * 2.4))
    if words < int(expected * 0.55):
        warnings.append(f"Muito curto ({words} palavras vs. alvo ~{expected})")
    elif words > int(expected * 1.55):
        warnings.append(f"Muito longo ({words} palavras vs. alvo ~{expected})")
    return tuple(warnings)


def extract_json_array(raw_text: str) -> list[dict[str, Any]]:
    """Parse JSON array from an LLM response, stripping optional code fences."""
    cleaned = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", cleaned, re.DOTALL)
    candidate = fence.group(1) if fence else cleaned
    if not candidate.startswith("["):
        start, end = candidate.find("["), candidate.rfind("]")
        if start != -1 and end > start:
            candidate = candidate[start : end + 1]
    parsed = json.loads(candidate)
    if not isinstance(parsed, list):
        raise ValueError("Planejador não retornou uma lista JSON válida.")
    return parsed


def build_intent_slots(count: int, custom_intents: Sequence[str] | None = None) -> list[str]:
    pool = tuple(custom_intents) if custom_intents else DEFAULT_INTENT_MIX
    return [pool[i % len(pool)] for i in range(max(1, count))]


def format_examples_block(examples: Sequence[StyleExample], intent: str, max_examples: int = 6) -> str:
    matching = [ex for ex in examples if ex.intent == intent]
    fallback = [ex for ex in examples if ex.intent != intent]
    selected = (matching + fallback)[:max_examples]
    if not selected:
        return "(Nenhum exemplo real cadastrado; siga estritamente o Manual de Tom de Voz.)"
    return "\n\n".join(
        f"--- EXEMPLO REAL {idx} ({ex.intent}: {ex.title}) ---\n{ex.content}"
        for idx, ex in enumerate(selected, start=1)
    )


class ScriptService:
    """Orchestrates daily batch script generation, editing, approval, regen, and export."""

    def __init__(self, repo: Repository, gemini: GeminiClient) -> None:
        self._repo = repo
        self._gemini = gemini

    def _plan_topics(
        self,
        *,
        manual: str,
        niche_context: str,
        history: Sequence[dict[str, str]],
        slots: Sequence[str],
        campaign: str,
    ) -> list[dict[str, Any]]:
        history_lines = [
            f"- {h['date']} [{h['intent']}]: {h['title']} ({h['hook_idea']})"
            for h in history
        ]
        history_block = "\n".join(history_lines) if history_lines else "(Nenhum tema anterior registrado.)"

        system_prompt = (
            "Você é um estrategista editorial para Reels/TikTok de especialistas. "
            "Retorne EXCLUSIVAMENTE um JSON válido (array de objetos), sem texto extra."
        )
        user_prompt = (
            f"Planeje exatamente {len(slots)} roteiros inéditos para o cliente.\n\n"
            f"## Distribuição de intenções (siga exatamente esta ordem)\n{json.dumps(list(slots), ensure_ascii=False)}\n\n"
            f"## Contexto do nicho\n{niche_context}\n\n"
            f"## Filtro de campanha/foco do lote\n{campaign or 'Sem campanha específica; temas perenes e práticos do dia a dia.'}\n\n"
            f"## Temas já gerados anteriormente (PROIBIDO repetir ângulos ou ganchos)\n{history_block}\n\n"
            f"## Manual de Tom de Voz\n{manual}\n\n"
            "Retorne um array JSON com objetos contendo EXATAMENTE as chaves:\n"
            '{"intencao": "tecnico|historia|cta", "titulo": "título curto", '
            '"gancho_ideia": "frase forte de abertura", "angulo": "argumento central em 1 frase", '
            '"duracao_seg": 45, "cta": "chamada para ação natural do cliente"}\n'
            "Regras: varie duração entre 35 e 60s; seja concreto, prático e local."
        )
        raw = self._gemini.generate_text(system_prompt=system_prompt, user_prompt=user_prompt, temperature=0.5)
        items = extract_json_array(raw)
        planned: list[dict[str, Any]] = []
        for idx, slot in enumerate(slots):
            item = items[idx] if idx < len(items) else {}
            intent = str(item.get("intencao", slot)).strip().lower()
            if intent not in VALID_INTENTS:
                intent = slot
            planned.append({
                "intent": intent,
                "title": str(item.get("titulo") or f"Roteiro {idx + 1}").strip(),
                "hook_idea": str(item.get("gancho_ideia") or "").strip(),
                "angle": str(item.get("angulo") or "").strip(),
                "target_seconds": max(20, min(120, int(item.get("duracao_seg") or 45))),
                "cta": str(item.get("cta") or "").strip(),
            })
        return planned

    def _write_script_text(
        self,
        *,
        manual: str,
        examples: Sequence[StyleExample],
        topic: dict[str, Any],
        campaign: str,
        extra_instruction: str = "",
    ) -> str:
        examples_block = format_examples_block(examples, topic["intent"])
        target_words = int(topic["target_seconds"] * 2.4)
        system_prompt = (
            "Você escreve roteiros falados prontos para leitura direta por síntese de voz (TTS). "
            "Imite fielmente o idioleto, vocabulário, ritmo e conectivos do Manual de Tom de Voz e dos Exemplos Reais.\n"
            "REGRAS ESTRITAS:\n"
            "- Use pontuação fonética natural: vírgulas de respiração, reticências (...) em pausas e travessões (—).\n"
            "- Mantenha contrações naturais da fala (tá, pra, né, cê) conforme o manual.\n"
            "- Escreva números, valores, porcentagens e unidades por extenso falado (ex.: trezentos e oitenta volts).\n"
            "- PROIBIDO emojis, markdown (**negrito**, # título), rótulos ('Gancho:') ou marcações de cena ([sorri]).\n"
            "- Retorne APENAS o texto falado pronto para TTS."
        )
        user_prompt = (
            f"## Manual de Tom de Voz\n{manual}\n\n"
            f"## Exemplos Reais ({topic['intent']})\n{examples_block}\n\n"
            "## Briefing\n"
            f"- Título interno: {topic['title']}\n"
            f"- Intenção: {topic['intent']}\n"
            f"- Ideia de gancho: {topic['hook_idea']}\n"
            f"- Ângulo principal: {topic['angle']}\n"
            f"- Campanha/restrições: {campaign or 'Nenhuma'}\n"
            f"- Duração alvo: {topic['target_seconds']} segundos (~{target_words} palavras)\n"
            f"- CTA: {topic['cta']}\n"
        )
        if extra_instruction:
            user_prompt += f"- Ajuste obrigatório solicitado pelo editor: {extra_instruction}\n"
        user_prompt += "\nEscreva agora o texto falado pronto para TTS."
        return self._gemini.generate_text(system_prompt=system_prompt, user_prompt=user_prompt, temperature=0.45).strip()

    def generate_batch(
        self,
        *,
        batch_date: str,
        count: int = 10,
        campaign: str = "",
        intents: Sequence[str] | None = None,
        workers: int = 2,
    ) -> list[ScriptRecord]:
        """Generate a batch of `count` non-repeating scripts and persist them in SQLite."""
        profile = self._repo.get_style_profile()
        if not profile.manual_markdown.strip():
            raise ValueError("Manual de Tom de Voz ainda está vazio. Cadastre ou gere o manual primeiro.")

        examples = self._repo.list_all_examples()
        history = self._repo.get_recent_topic_history(limit=60)
        slots = build_intent_slots(count, intents)

        topics = self._plan_topics(
            manual=profile.manual_markdown,
            niche_context=profile.niche_context,
            history=history,
            slots=slots,
            campaign=campaign,
        )

        generated_texts: list[tuple[int, dict[str, Any], str]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = {
                pool.submit(
                    self._write_script_text,
                    manual=profile.manual_markdown,
                    examples=examples,
                    topic=topic,
                    campaign=campaign,
                ): (idx, topic)
                for idx, topic in enumerate(topics)
            }
            for future in concurrent.futures.as_completed(futures):
                idx, topic = futures[future]
                generated_texts.append((idx, topic, future.result()))

        generated_texts.sort(key=lambda item: item[0])
        seq = self._repo.next_sequence_for_date(batch_date)
        saved: list[ScriptRecord] = []
        for offset, (_, topic, content) in enumerate(generated_texts):
            words, est_sec = compute_speech_metrics(content)
            warnings = check_script_qa(content, topic["target_seconds"])
            rec = self._repo.create_script(
                batch_date=batch_date,
                sequence_num=seq + offset,
                intent=topic["intent"],
                title=topic["title"],
                hook_idea=topic["hook_idea"],
                angle=topic["angle"],
                cta=topic["cta"] or profile.default_cta,
                campaign=campaign,
                content=content,
                target_seconds=topic["target_seconds"],
                word_count=words,
                est_seconds=est_sec,
                qa_warnings=warnings,
            )
            saved.append(rec)
        return saved

    def edit_script(self, script_id: str, updates: dict[str, Any]) -> ScriptRecord | None:
        """Edit script fields and recompute word_count, est_seconds, and QA warnings."""
        existing = self._repo.get_script(script_id)
        if not existing:
            return None
        new_content = updates.get("content", existing.content)
        new_target = updates.get("target_seconds", existing.target_seconds)
        words, est_sec = compute_speech_metrics(new_content)
        warnings = check_script_qa(new_content, new_target)
        return self._repo.update_script(
            script_id,
            title=updates.get("title"),
            intent=updates.get("intent"),
            cta=updates.get("cta"),
            content=new_content,
            target_seconds=new_target,
            word_count=words,
            est_seconds=est_sec,
            qa_warnings=warnings,
            notes=updates.get("notes"),
            increment_revision=("content" in updates),
        )

    def regenerate_script(
        self,
        script_id: str,
        *,
        instruction: str = "",
        target_seconds: int | None = None,
    ) -> ScriptRecord | None:
        """Regenerate a single script via Gemini while preserving its topic/campaign metadata."""
        existing = self._repo.get_script(script_id)
        if not existing:
            return None
        profile = self._repo.get_style_profile()
        examples = self._repo.list_all_examples()
        final_target = target_seconds or existing.target_seconds

        topic = {
            "intent": existing.intent,
            "title": existing.title,
            "hook_idea": existing.hook_idea,
            "angle": existing.angle,
            "target_seconds": final_target,
            "cta": existing.cta or profile.default_cta,
        }
        new_content = self._write_script_text(
            manual=profile.manual_markdown,
            examples=examples,
            topic=topic,
            campaign=existing.campaign,
            extra_instruction=instruction or "Gere uma nova variação ainda mais natural mantendo a mesma ideia.",
        )
        words, est_sec = compute_speech_metrics(new_content)
        warnings = check_script_qa(new_content, final_target)
        return self._repo.update_script(
            script_id,
            content=new_content,
            target_seconds=final_target,
            word_count=words,
            est_seconds=est_sec,
            qa_warnings=warnings,
            status="draft",
            increment_revision=True,
        )

    @staticmethod
    def export_script_markdown(rec: ScriptRecord) -> str:
        header = (
            f"# {rec.sequence_num:02d}. {rec.title}\n\n"
            f"- **ID:** `{rec.id}` | **Data:** `{rec.batch_date}` | **Intenção:** `{rec.intent}` "
            f"| **Status:** `{rec.status}` | **Duração Est.:** ~{rec.est_seconds}s ({rec.word_count} palavras)\n\n"
        )
        return header + rec.content + "\n"

    @staticmethod
    def export_batch_markdown(batch_date: str, scripts: Sequence[ScriptRecord]) -> str:
        lines = [
            f"# Pacote de Roteiros — {batch_date}",
            "",
            f"- **Total:** {len(scripts)} roteiros",
            "",
            "| # | Status | Intenção | Título | Palavras | Duração Est. | QA |",
            "| :-: | :---: | :---: | :--- | :---: | :---: | :---: |",
        ]
        for s in scripts:
            qa = "OK" if not s.qa_warnings else f"Alertas ({len(s.qa_warnings)})"
            lines.append(
                f"| {s.sequence_num:02d} | `{s.status}` | `{s.intent}` | {s.title} | {s.word_count} | ~{s.est_seconds}s | {qa} |"
            )
        lines.append("")
        for s in scripts:
            lines.extend([
                "---",
                "",
                f"## {s.sequence_num:02d}. {s.title} (`{s.intent}` · `{s.status}` · ~{s.est_seconds}s)",
                "",
                s.content,
                "",
            ])
        return "\n".join(lines)

    @staticmethod
    def export_batch_txt(scripts: Sequence[ScriptRecord]) -> str:
        blocks = [
            f"=== {s.sequence_num:02d}. {s.title} ({s.intent} | ~{s.est_seconds}s) ===\n{s.content}"
            for s in scripts
        ]
        return "\n\n".join(blocks) + ("\n" if blocks else "")
