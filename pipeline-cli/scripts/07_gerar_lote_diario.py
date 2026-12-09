#!/usr/bin/env python3
"""Etapa 7 — Gerador diário em lote (10 roteiros/dia) 100% na nuvem com memória anti-repetição."""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import importlib.util
import json
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS_DIR.parent
sys.path.insert(0, str(SCRIPTS_DIR))

from common import ensure_directories  # noqa: E402


def _load_llm_module():
    spec = importlib.util.spec_from_file_location("llm_stage", SCRIPTS_DIR / "05_gerar_manual_e_roteiro.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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


@dataclass(frozen=True)
class PlannedTopic:
    numero: int
    intencao: str
    titulo: str
    gancho_ideia: str
    angulo: str
    duracao_seg: int
    cta: str


@dataclass(frozen=True)
class GeneratedScript:
    topic: PlannedTopic
    text: str
    word_count: int
    est_seconds: int
    warnings: tuple[str, ...]
    file_path: str


def slugify(text: str, max_len: int = 42) -> str:
    """Turn a Portuguese title into an ASCII filesystem-safe slug."""
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", norm.lower()).strip("-")
    return (slug[:max_len].rstrip("-")) or "roteiro"


def build_intent_slots(count: int) -> list[str]:
    """Build a balanced list of intents (40% tecnico, 30% historia, 30% cta)."""
    return [DEFAULT_INTENT_MIX[i % len(DEFAULT_INTENT_MIX)] for i in range(max(1, count))]


def extract_json_array(raw_text: str) -> list[dict]:
    """Extract and parse a JSON array from an LLM response (handling optional markdown fences)."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\[.*?\])\s*```", cleaned, re.DOTALL)
    candidate = fence_match.group(1) if fence_match else cleaned
    if not candidate.startswith("["):
        start = candidate.find("[")
        end = candidate.rfind("]")
        if start != -1 and end != -1 and end > start:
            candidate = candidate[start : end + 1]
    parsed = json.loads(candidate)
    if not isinstance(parsed, list):
        raise ValueError("Resposta do planejador não retornou uma lista JSON.")
    return parsed


def load_history(history_path: Path) -> list[dict]:
    """Read previous generated topics from JSON history file."""
    if not history_path.exists():
        return []
    data = json.loads(history_path.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else []


def save_history(history_path: Path, previous: Sequence[dict], new_entries: Sequence[dict]) -> None:
    """Persist combined topic history immutably."""
    history_path.parent.mkdir(parents=True, exist_ok=True)
    combined = [*previous, *new_entries]
    history_path.write_text(json.dumps(combined, indent=2, ensure_ascii=False), encoding="utf-8")


def load_examples_for_intent(examples_root: Path, intent: str, max_examples: int = 6) -> str:
    """Load real verbatim transcripts matching the intent, with fallback to all available examples."""
    intent_dir = examples_root / intent
    files = sorted(intent_dir.glob("*.txt")) if intent_dir.exists() else []
    if len(files) < 2 and examples_root.exists():
        all_files = sorted(p for p in examples_root.rglob("*.txt") if p.is_file() and p.name != "corpus_completo.txt")
        for f in all_files:
            if f not in files:
                files.append(f)
    selected = files[:max_examples]
    if not selected:
        return "(Sem exemplos curados disponíveis; siga estritamente o Manual de Tom de Voz.)"
    return "\n\n".join(
        f"--- EXEMPLO REAL {idx} ({p.name}) ---\n{p.read_text(encoding='utf-8').strip()}"
        for idx, p in enumerate(selected, start=1)
    )


def check_script_quality(text: str, target_seconds: int) -> tuple[str, ...]:
    """Validate script for TTS readiness and absence of AI clichés."""
    warnings: list[str] = []
    lower = text.lower()
    for cliche in AI_CLICHES:
        if cliche in lower:
            warnings.append(f"Clichê de IA detectado: '{cliche}'")
    if "**" in text or re.search(r"^#{1,6}\s", text, re.MULTILINE):
        warnings.append("Contém marcação Markdown (remover antes do TTS)")
    if re.search(r"\[[^\]]{2,30}\]", text):
        warnings.append("Contém marcação entre colchetes (ex.: indicação de cena)")

    words = len(text.split())
    expected_words = max(30, int(target_seconds * 2.4))
    if words < int(expected_words * 0.55):
        warnings.append(f"Muito curto ({words} palavras vs. alvo ~{expected_words})")
    elif words > int(expected_words * 1.55):
        warnings.append(f"Muito longo ({words} palavras vs. alvo ~{expected_words})")
    return tuple(warnings)


def call_llm_with_fallback(
    *,
    llm_mod,
    provider: str,
    model: str,
    fallback_model: str | None,
    system_prompt: str,
    user_prompt: str,
) -> str:
    """Call primary cloud model and fall back on persistent 503/429 unavailability."""
    try:
        return llm_mod.call_cloud_llm(
            provider=provider,
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )
    except RuntimeError as exc:
        if fallback_model and fallback_model != model and ("HTTP 503" in str(exc) or "HTTP 429" in str(exc)):
            print(f"  [fallback] {model} indisponível; usando {fallback_model}...", flush=True)
            return llm_mod.call_cloud_llm(
                provider=provider,
                model=fallback_model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            )
        raise


def plan_daily_topics(
    *,
    llm_mod,
    provider: str,
    model: str,
    fallback_model: str | None,
    manual_text: str,
    history: Sequence[dict],
    count: int,
    niche_hint: str,
) -> list[PlannedTopic]:
    """Plan `count` unique, non-repeating daily topics aligned with the client's voice manual."""
    slots = build_intent_slots(count)
    recent_titles = [f"- {h.get('date', '')}: {h.get('titulo', '')} ({h.get('gancho_ideia', '')})" for h in history[-60:]]
    history_block = "\n".join(recent_titles) if recent_titles else "(Nenhum tema anterior registrado.)"

    system_prompt = (
        "Você é um estrategista editorial para Reels/TikTok de especialistas. "
        "Retorne EXCLUSIVAMENTE um JSON válido (array de objetos), sem texto extra."
    )
    user_prompt = (
        f"Com base no Manual de Tom de Voz do cliente abaixo, planeje exatamente {count} roteiros inéditos para hoje.\n\n"
        f"## Distribuição exata de intenções por item (siga esta ordem)\n{json.dumps(slots, ensure_ascii=False)}\n\n"
        f"## Contexto adicional de nicho\n{niche_hint or 'Inferir diretamente do Manual de Tom de Voz.'}\n\n"
        f"## Temas já usados recentemente (PROIBIDO repetir ângulos ou ganchos parecidos)\n{history_block}\n\n"
        f"## Manual de Tom de Voz do Cliente\n{manual_text}\n\n"
        "Retorne um array JSON onde cada objeto tem EXATAMENTE estas chaves:\n"
        '{"numero": 1, "intencao": "tecnico|historia|cta", "titulo": "título curto", '
        '"gancho_ideia": "frase de abertura forte", "angulo": "explicação em 1 frase do argumento principal", '
        '"duracao_seg": 45, "cta": "chamada para ação natural do cliente"}\n'
        "Regras: varie duração entre 35 e 60 segundos; use temas concretos, objeções reais, bastidores e números do dia a dia."
    )

    raw = call_llm_with_fallback(
        llm_mod=llm_mod,
        provider=provider,
        model=model,
        fallback_model=fallback_model,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
    )
    items = extract_json_array(raw)
    topics: list[PlannedTopic] = []
    for idx, item in enumerate(items[:count], start=1):
        topics.append(
            PlannedTopic(
                numero=idx,
                intencao=str(item.get("intencao", slots[idx - 1])).strip().lower(),
                titulo=str(item.get("titulo", f"Roteiro {idx}")).strip(),
                gancho_ideia=str(item.get("gancho_ideia", "")).strip(),
                angulo=str(item.get("angulo", "")).strip(),
                duracao_seg=int(item.get("duracao_seg", 45)),
                cta=str(item.get("cta", "")).strip(),
            )
        )
    return topics


def generate_single_daily_script(
    topic: PlannedTopic,
    *,
    llm_mod,
    provider: str,
    model: str,
    fallback_model: str | None,
    manual_text: str,
    examples_root: Path,
    output_dir: Path,
) -> GeneratedScript:
    """Generate one TTS-ready script with phonetic punctuation using Manual + Few-Shot."""
    examples_text = load_examples_for_intent(examples_root, topic.intencao, max_examples=6)
    target_words = int(topic.duracao_seg * 2.4)

    system_prompt = (
        "Você escreve roteiros falados prontos para leitura direta por um modelo de clonagem de voz (TTS). "
        "Imite fielmente o idioleto, vocabulário, ritmo e conectivos do Manual de Tom de Voz e dos Exemplos Reais. "
        "REGRAS ESTRITAS:\n"
        "- Use pontuação fonética natural: vírgulas de respiração, reticências (...) em pausas, travessões (—) em quebras.\n"
        "- Mantenha contrações reais da fala (tá, pra, né, cê) conforme o manual.\n"
        "- Escreva números, moedas, porcentagens e siglas como se fala (ex.: quinhentos reais, trinta por cento, quilowatt-hora).\n"
        "- PROIBIDO usar emojis, markdown (**negrito**, # títulos), rótulos como 'Gancho:'/'CTA:' ou marcações de cena como [sorri].\n"
        "- Retorne APENAS o texto falado puro pronto para o TTS."
    )
    user_prompt = (
        f"## Manual de Tom de Voz\n{manual_text}\n\n"
        f"## Exemplos Reais do Cliente ({topic.intencao})\n{examples_text}\n\n"
        "## Briefing deste Roteiro\n"
        f"- Título interno: {topic.titulo}\n"
        f"- Intenção: {topic.intencao}\n"
        f"- Ideia de gancho: {topic.gancho_ideia}\n"
        f"- Ângulo principal: {topic.angulo}\n"
        f"- Duração alvo: {topic.duracao_seg} segundos (~{target_words} palavras)\n"
        f"- CTA natural: {topic.cta}\n\n"
        "Escreva agora o roteiro falado pronto para TTS."
    )

    text = call_llm_with_fallback(
        llm_mod=llm_mod,
        provider=provider,
        model=model,
        fallback_model=fallback_model,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
    ).strip()

    slug = slugify(topic.titulo)
    file_path = output_dir / f"{topic.numero:02d}_{topic.intencao}_{slug}.txt"
    file_path.write_text(text + "\n", encoding="utf-8")

    word_count = len(text.split())
    est_seconds = max(1, round(word_count / 2.4))
    warnings = check_script_quality(text, topic.duracao_seg)

    return GeneratedScript(
        topic=topic,
        text=text,
        word_count=word_count,
        est_seconds=est_seconds,
        warnings=warnings,
        file_path=str(file_path),
    )


def render_daily_bundle_md(date_str: str, scripts: Sequence[GeneratedScript]) -> str:
    """Build a consolidated daily production sheet in Markdown."""
    lines = [
        f"# Pacote Diário de Roteiros — {date_str}",
        "",
        f"- **Total gerado:** {len(scripts)} roteiros prontos para TTS (pontuação fonética)",
        "",
        "| # | Intenção | Título | Palavras | Duração Est. | Status QA | Arquivo |",
        "| :-: | :---: | :--- | :---: | :---: | :---: | :--- |",
    ]

    for item in scripts:
        qa = "OK" if not item.warnings else f"Revisar ({len(item.warnings)})"
        fname = Path(item.file_path).name
        lines.append(
            f"| {item.topic.numero:02d} | `{item.topic.intencao}` | {item.topic.titulo} "
            f"| {item.word_count} | ~{item.est_seconds}s | {qa} | `{fname}` |"
        )

    lines.append("")
    for item in scripts:
        lines.extend([
            "---",
            "",
            f"## {item.topic.numero:02d}. {item.topic.titulo} (`{item.topic.intencao}` · ~{item.est_seconds}s)",
            "",
        ])
        if item.warnings:
            lines.append("> **Alertas de QA:** " + " | ".join(item.warnings))
            lines.append("")
        lines.append(item.text)
        lines.append("")

    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Gera lote diário de roteiros (padrão: 10/dia) 100% na nuvem.")
    parser.add_argument("--manual", type=Path, default=PROJECT_ROOT / "artifacts/manual_tom_de_voz.md")
    parser.add_argument("--examples-dir", type=Path, default=PROJECT_ROOT / "data/trilha_b_estilo/03_exemplos_curados")
    parser.add_argument("--history", type=Path, default=PROJECT_ROOT / "artifacts/historico_temas.json")
    parser.add_argument("--output-dir", type=Path, default=None, help="Padrão: outputs/roteiros/<YYYY-MM-DD>")
    parser.add_argument("--date", default=dt.date.today().isoformat(), help="Data do lote (YYYY-MM-DD)")
    parser.add_argument("--count", type=int, default=10, help="Quantidade de roteiros por dia (padrão: 10)")
    parser.add_argument("--nicho", default="", help="Dica opcional de nicho/campanha do dia")
    parser.add_argument("--provider", choices=("gemini", "openai", "anthropic"), default="gemini")
    parser.add_argument("--model", default="gemini-3.5-flash", help="Modelo na nuvem (padrão: gemini-3.5-flash)")
    parser.add_argument(
        "--fallback-model",
        default="gemini-3.5-flash-lite",
        help="Modelo reserva na nuvem se o principal sofrer 503/429 após retries",
    )
    parser.add_argument("--workers", type=int, default=2, help="Chamadas paralelas de API (I/O de rede, 0 CPU)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    llm_mod = _load_llm_module()
    manual_text = args.manual.read_text(encoding="utf-8").strip()
    if not manual_text:
        raise ValueError(f"Manual de Tom de Voz vazio: {args.manual}")

    output_dir = args.output_dir or (PROJECT_ROOT / "outputs/roteiros" / args.date)
    ensure_directories([output_dir])

    fallback = args.fallback_model if args.provider == "gemini" else None
    history = load_history(args.history)
    print(f"[1/2] Planejando {args.count} temas inéditos para {args.date} via {args.provider} ({args.model})...", flush=True)
    topics = plan_daily_topics(
        llm_mod=llm_mod,
        provider=args.provider,
        model=args.model,
        fallback_model=fallback,
        manual_text=manual_text,
        history=history,
        count=args.count,
        niche_hint=args.nicho,
    )

    print(f"[2/2] Gerando {len(topics)} roteiros com pontuação fonética na nuvem...", flush=True)
    results: list[GeneratedScript] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        future_map = {
            pool.submit(
                generate_single_daily_script,
                topic,
                llm_mod=llm_mod,
                provider=args.provider,
                model=args.model,
                fallback_model=fallback,
                manual_text=manual_text,
                examples_root=args.examples_dir,
                output_dir=output_dir,
            ): topic
            for topic in topics
        }
        for future in concurrent.futures.as_completed(future_map):
            script = future.result()
            results.append(script)
            print(
                f"  [{script.topic.numero:02d}/{len(topics)}] {script.topic.titulo} "
                f"({script.word_count} palavras, ~{script.est_seconds}s)",
                flush=True,
            )

    results.sort(key=lambda r: r.topic.numero)
    bundle_path = output_dir / f"pacote_diario_{args.date}.md"
    bundle_path.write_text(render_daily_bundle_md(args.date, results), encoding="utf-8")

    new_history_entries = [
        {
            "date": args.date,
            "intencao": r.topic.intencao,
            "titulo": r.topic.titulo,
            "gancho_ideia": r.topic.gancho_ideia,
            "file": Path(r.file_path).name,
        }
        for r in results
    ]
    save_history(args.history, history, new_history_entries)

    summary_json = output_dir / f"pacote_diario_{args.date}.json"
    summary_json.write_text(
        json.dumps([asdict(r) for r in results], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print("-" * 60)
    print(f"Lote concluído: {len(results)} roteiros salvos em {output_dir}")
    print(f"Pacote consolidado: {bundle_path}")
    print(f"Histórico atualizado: {args.history} ({len(history) + len(new_history_entries)} temas registrados)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
