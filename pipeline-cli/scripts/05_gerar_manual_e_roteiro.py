#!/usr/bin/env python3
"""Etapa 5 (Trilha B) — Extração do Manual de Tom de Voz e geração de roteiros via LLM na nuvem."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import http_post_json, require_env_var

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def call_cloud_llm(*, provider: str, model: str, system_prompt: str, user_prompt: str) -> str:
    """Invoke Gemini, OpenAI, or Anthropic Cloud LLM API using stdlib HTTP."""
    if provider == "gemini":
        api_key = require_env_var("GEMINI_API_KEY")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        resp = http_post_json(
            url,
            headers={"x-goog-api-key": api_key},
            payload={
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": 0.4},
            },
        )
        candidates = resp.get("candidates") or []
        parts = candidates[0]["content"]["parts"] if candidates else []
        return "\n".join(p.get("text", "") for p in parts).strip()

    if provider == "openai":
        api_key = require_env_var("OPENAI_API_KEY")
        resp = http_post_json(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            payload={
                "model": model,
                "temperature": 0.4,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
        )
        return str(resp["choices"][0]["message"]["content"]).strip()

    if provider == "anthropic":
        api_key = require_env_var("ANTHROPIC_API_KEY")
        resp = http_post_json(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            payload={
                "model": model,
                "max_tokens": 4096,
                "temperature": 0.4,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            },
        )
        blocks = resp.get("content") or []
        return "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()

    raise ValueError(f"Provedor não suportado: {provider}")


def default_model_for(provider: str) -> str:
    defaults = {
        "gemini": "gemini-pro-latest",
        "openai": "gpt-4.1",
        "anthropic": "claude-sonnet-4-20250514",
    }
    return defaults[provider]


def collect_few_shot_examples(examples_dir: Path, max_examples: int = 8) -> str:
    """Load up to max_examples real verbatim transcripts for few-shot conditioning."""
    if not examples_dir.exists():
        return "(Nenhum exemplo curado fornecido; usando apenas o Manual de Tom de Voz.)"
    txt_files = sorted(p for p in examples_dir.glob("*.txt") if p.is_file())[:max_examples]
    if not txt_files:
        return "(Nenhum arquivo .txt encontrado na pasta de exemplos.)"
    blocks = [
        f"--- EXEMPLO REAL {idx} ({p.name}) ---\n{p.read_text(encoding='utf-8').strip()}"
        for idx, p in enumerate(txt_files, start=1)
    ]
    return "\n\n".join(blocks)


def cmd_extract_manual(args: argparse.Namespace) -> int:
    corpus_text = args.corpus.read_text(encoding="utf-8").strip()
    if not corpus_text:
        raise ValueError(f"Arquivo de corpus está vazio: {args.corpus}")

    system_prompt = (
        "Você é um linguista computacional e diretor de roteiro especializado em modelagem de "
        "idioleto (estilo individual de fala) para síntese de voz (TTS). "
        "NÃO corrija o português do cliente para norma culta; documente fielmente o jeito real dele falar."
    )
    user_prompt = (
        "Analise as transcrições literais abaixo e gere um Manual de Tom de Voz em Markdown contendo:\n"
        "1. Identidade e Energia Vocal\n"
        "2. Conectivos, Bordões e Vícios de Linguagem (com regra de moderação)\n"
        "3. Estrutura de Argumentação (Gancho, Explicação Técnica, Storytelling, CTA)\n"
        "4. Sintaxe, Ritmo e Pontuação Fonética para TTS\n"
        "5. Vocabulário de Domínio\n"
        "6. Lista Negativa (palavras e clichês de IA proibidos)\n"
        "7. 3 Exemplos Literais Comentados\n\n"
        f"TRANSCRIÇÕES:\n{corpus_text}"
    )

    model = args.model or default_model_for(args.provider)
    result = call_cloud_llm(
        provider=args.provider,
        model=model,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(result + "\n", encoding="utf-8")
    print(f"Manual de Tom de Voz salvo em: {args.output}")
    return 0


def cmd_generate_script(args: argparse.Namespace) -> int:
    manual_text = args.manual.read_text(encoding="utf-8").strip()
    examples_text = collect_few_shot_examples(args.examples_dir, max_examples=args.max_examples)

    system_prompt = (
        "Você escreve roteiros falados prontos para leitura direta por um modelo de clonagem de voz (TTS). "
        "Siga rigorosamente o Manual de Tom de Voz e imite a cadência dos Exemplos Reais. "
        "Use pontuação fonética (reticências, travessões, vírgulas de respiração, contrações naturais, "
        "números e siglas por extenso falado). Não inclua emojis, markdown nem marcações de cena."
    )
    user_prompt = (
        f"## Manual de Tom de Voz\n{manual_text}\n\n"
        f"## Exemplos Reais (Few-Shot)\n{examples_text}\n\n"
        "## Briefing do Novo Vídeo\n"
        f"- Tema: {args.tema}\n"
        f"- Intenção: {args.intencao}\n"
        f"- Duração alvo: {args.duracao_seg} segundos (~{int(args.duracao_seg * 2.4)} palavras)\n"
        f"- CTA: {args.cta}\n\n"
        "Retorne APENAS o texto falado pronto para enviar ao TTS."
    )

    model = args.model or default_model_for(args.provider)
    result = call_cloud_llm(
        provider=args.provider,
        model=model,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(result + "\n", encoding="utf-8")
    word_count = len(result.split())
    print(f"Roteiro salvo em: {args.output} ({word_count} palavras, ~{round(word_count / 2.4)}s estimados)")
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Geração de Manual de Tom de Voz e Roteiros via LLM na nuvem.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_manual = sub.add_parser("extrair-manual", help="Extrai manual_tom_de_voz.md a partir do corpus")
    p_manual.add_argument("--corpus", type=Path, required=True)
    p_manual.add_argument("--output", type=Path, default=PROJECT_ROOT / "artifacts/manual_tom_de_voz.md")
    p_manual.add_argument("--provider", choices=("gemini", "openai", "anthropic"), default="gemini")
    p_manual.add_argument("--model", default=None)

    p_script = sub.add_parser("gerar-roteiro", help="Gera roteiro com pontuação fonética (Manual + Few-Shot)")
    p_script.add_argument("--manual", type=Path, default=PROJECT_ROOT / "artifacts/manual_tom_de_voz.md")
    p_script.add_argument("--examples-dir", type=Path, required=True, help="Pasta com 5-10 .txt reais da mesma intenção")
    p_script.add_argument("--tema", required=True)
    p_script.add_argument("--intencao", choices=("tecnico", "historia", "cta"), default="tecnico")
    p_script.add_argument("--duracao-seg", type=int, default=45)
    p_script.add_argument("--cta", default="Comenta aqui embaixo que eu te explico.")
    p_script.add_argument("--max-examples", type=int, default=8)
    p_script.add_argument("--output", type=Path, required=True)
    p_script.add_argument("--provider", choices=("gemini", "openai", "anthropic"), default="gemini")
    p_script.add_argument("--model", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.command == "extrair-manual":
        return cmd_extract_manual(args)
    return cmd_generate_script(args)


if __name__ == "__main__":
    raise SystemExit(main())
