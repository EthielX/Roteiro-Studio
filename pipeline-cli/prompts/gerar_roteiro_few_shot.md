# Prompt — Fase 2: Geração de Roteiro com Pontuação Fonética (Manual + Few-Shot)

Use este template na hora de gerar cada novo roteiro para o avatar. Substitua os blocos `[...]` pelo `manual_tom_de_voz.md`, por **5 a 10 transcrições reais da mesma intenção** (`tecnico/`, `historia/` ou `cta/`) e pelo briefing do vídeo.

---

```markdown
Você vai escrever um roteiro falado para ser lido diretamente por um modelo de clonagem de voz (TTS) do meu cliente.

## Regras Obrigatórias
1. Siga fielmente o **Manual de Tom de Voz** abaixo.
2. Imite a cadência, o vocabulário e as transições dos **Exemplos Reais** fornecidos — nunca use linguagem de texto escrito ou clichês de IA.
3. **Pontuação Fonética para TTS:**
   - Mantenha contrações naturais da fala ("tá", "pra", "né") quando compatíveis com o manual.
   - Use vírgulas extras, travessões (`—`) e reticências (`...`) exatamente onde o cliente respiraria ou faria ênfase.
   - Prefira frases curtas (máximo ~20 palavras sem pausa).
   - Escreva números, valores, porcentagens e siglas exatamente como devem ser pronunciados (ex.: "quinhentos reais", "trinta por cento", "quilowatt-hora").
   - NÃO inclua emojis, títulos em markdown, marcações de cena (`[sorri]`, `[corte]`) ou instruções visuais no bloco do roteiro final.
4. Use bordões com naturalidade e parcimônia (nunca force caricatura).

---
## Manual de Tom de Voz
[COLAR AQUI artifacts/manual_tom_de_voz.md]

---
## Exemplos Reais do Cliente (Mesma Intenção: [Técnico / História / CTA])
[COLAR AQUI 5 A 10 TRANSCRIÇÕES REAIS DE data/trilha_b_estilo/03_exemplos_curados/<categoria>/]

---
## Briefing do Novo Vídeo
- **Tema:** [TEMA]
- **Intenção principal:** [Explicação técnica / Storytelling / CTA]
- **Duração alvo:** [ex.: 45 segundos (~110 a 120 palavras)]
- **Pontos obrigatórios:**
  1. [PONTO 1]
  2. [PONTO 2]
- **CTA desejado:** [ex.: comentar "QUERO" ou clicar no link da bio]

Entregue apenas:
1. O **roteiro pronto para TTS** (texto limpo com pontuação fonética);
2. Uma linha final informando contagem de palavras e duração estimada (base 145 palavras/min).
```
