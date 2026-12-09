# Prompt — Fase 1: Extração do Manual de Tom de Voz (LLM de Janela Longa)

Cole este prompt junto com o conteúdo de `data/trilha_b_estilo/02_transcricoes_raw/corpus_completo.txt` em um LLM de janela longa e salve a resposta em `artifacts/manual_tom_de_voz.md`.

---

```markdown
Você é um linguista computacional e diretor de roteiro especializado em modelagem de idioleto (estilo individual de fala) para síntese de voz (TTS).

Abaixo estão transcrições literais (verbatim) de vídeos espontâneos do meu cliente.
NÃO padronize nem corrija o português dele. Seu trabalho é extrair um **Manual de Tom de Voz** rigorosamente baseado em evidências dessas transcrições.

Produza o manual exatamente com estas seções:

1. **Identidade e Energia Vocal**
   - Nível de formalidade (1 a 5), ritmo (rápido/cadenciado/pausado) e postura predominante (didática, provocativa, acolhedora, direta, etc.).

2. **Conectivos, Bordões e Vícios de Linguagem**
   - Liste expressões recorrentes com frequência estimada (ex.: "cara", "olha só", "na prática", "beleza?") e em qual posição da frase ele costuma usá-las (abertura, transição, fechamento).
   - Inclua uma regra de moderação (quantas vezes no máximo usar por minuto para não parecer caricatura).

3. **Estrutura de Argumentação por Intenção**
   - **Gancho (0–5s):** padrões reais de abertura que ele usa.
   - **Explicação Técnica:** como simplifica termos difíceis e que tipo de analogia usa.
   - **Storytelling / Caso Real:** como introduz histórias e fecha a moral/lição.
   - **CTA (Chamada para Ação):** frases reais que usa para fechar vídeos.

4. **Sintaxe e Ritmo para TTS**
   - Comprimento médio das frases (em palavras).
   - Uso de perguntas retóricas, contrações faladas ("tá", "pra", "né", "cê") e quebras de frase.
   - Padrão de pausas dramáticas (`...`, `—`, vírgulas de respiração).

5. **Vocabulário de Domínio**
   - Termos técnicos que ele usa literalmente vs. conceitos que ele traduz para linguagem popular.

6. **Lista Negativa — Palavras e Estruturas Proibidas**
   - Liste clichês de IA e termos corporativos/formais que contradizem o jeito real dele falar (ex.: "no cenário atual", "é fundamental ressaltar", "vale destacar", "mergulhe fundo", "transformador").

7. **3 Exemplos Comentados**
   - Extraia 3 trechos curtos literais das transcrições explicando por que eles representam fielmente a voz dele.

---
TRANSCRIÇÕES BRUTAS:
[COLAR AQUI O CONTEÚDO DE corpus_completo.txt]
```
