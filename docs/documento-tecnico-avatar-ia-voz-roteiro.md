# Documento Técnico: Estratégia de Clonagem de Voz, Estilo de Fala e Avatar de IA (Arquitetura 100% Nuvem)

**Versão:** 2.0 (Cloud-First — Zero IA Local / Zero Uso Pesado de CPU)  
**Data:** 07/12/2026  
**Escopo:** Arquitetura de dados, critérios de curadoria e pipeline automatizado via APIs na nuvem para criar um avatar de IA com alta fidelidade de timbre, entonação, vocabulário e trejeitos a partir de vídeos existentes (Instagram e fontes correlatas), sem executar modelos de IA na CPU local.

---

## 1. Resumo Executivo e Diagnóstico do Problema

Em projetos de avatares de IA sob encomenda para clientes, a percepção de artificialidade ("efeito vale da estranheza") raramente decorre de uma única falha. Ela surge do desalinhamento simultâneo de **três camadas independentes**:

| Camada | Sintoma Percebido | Causa Raiz Típica |
| :--- | :--- | :--- |
| **1. Acústica (Voz)** | Timbre distante, som metálico/robótico, entonação monótona ou errática | Dataset pequeno ou contaminado com música de fundo (BGM), reverberação, cortes bruscos ou mistura de níveis de energia vocal |
| **2. Linguística (Roteiro)** | Texto com "cara de IA" ou teleprompter engessado; falta dos bordões e do ritmo real do cliente | Geração de roteiros sem base de idioleto (ou baseada apenas em Reels hiper-editados) e pontuação gramatical rígida em vez de pontuação fonética |
| **3. Visual (Avatar)** | Lip-sync falho, distorções na boca/queixo, expressões artificiais | Treinamento visual com vídeos cheios de *jump cuts*, zooms bruscos, legendas sobre o rosto ou oclusões (mãos na frente da boca) |

### Dois Princípios Arquiteturais Centrais

1. **Curadoria Multi-Trilha:** *o melhor vídeo para clonar a voz raramente é o melhor vídeo para copiar o jeito de falar.* Um Reel de estúdio com lapela tem excelente áudio, mas esconde improvisos; um Story espontâneo tem áudio imperfeito, mas concentra os trejeitos reais.
2. **Processamento 100% em Nuvem (Zero IA Local):** a máquina local realiza apenas tarefas instantâneas de I/O (download via `yt-dlp`, leitura de metadados via `ffprobe` e extração leve de faixa de áudio via `ffmpeg -vn`). Toda inferência de IA (isolamento vocal, transcrição, extração de estilo, roteirização, clonagem/síntese de voz e renderização de avatar) roda em servidores na nuvem via API.

---

## 2. Arquitetura Geral do Pipeline (100% Nuvem)

```mermaid
flowchart TD
    A["Acervo do Cliente (Instagram: Reels, Stories, Lives)"] --> B["1. Coleta Leve em Lote (yt-dlp)"]
    B --> C["2. Auditoria Instantânea de Metadados (ffprobe)"]

    C --> D["Trilha A: Triagem Acústica"]
    C --> E["Trilha B: Triagem de Espontaneidade"]
    C --> F["Trilha C: Triagem Visual (Opcional)"]

    subgraph TRILHA_A ["Trilha A — Clonagem de Voz em Nuvem (Timbre e Entonação)"]
        D --> D1["Extração Leve de Áudio (ffmpeg -vn)"]
        D1 --> D2["Isolamento Vocal Condicional na Nuvem (ElevenLabs Audio Isolation)"]
        D2 --> D3["Dataset Limpo: 15–30 min líquidos"]
        D3 --> D4["Clonagem Profissional na Nuvem (Gemini 3.8 TTS / ElevenLabs PVC)"]
    end

    subgraph TRILHA_B ["Trilha B — Estilo de Fala e Roteirização em Nuvem"]
        E --> E1["Transcrição Verbatim PT-BR na Nuvem (Gemini / Groq Whisper / Scribe)"]
        E1 --> E2["Preservação de Pontuação Fonética e Gírias"]
        E2 --> E3["Extração do Manual de Tom de Voz (Gemini / Claude / OpenAI)"]
        E2 --> E4["Banco de Exemplos por Intenção (Técnico, História, CTA)"]
        E3 --> E5["Gerador de Roteiro na Nuvem (Manual + 5–10 Few-Shot)"]
        E4 --> E5
    end

    subgraph TRILHA_C ["Trilha C — Avatar Visual em Nuvem (se aplicável)"]
        F --> F1["Seleção de Clipes Limpos (Sem jump cuts / oclusão)"]
        F1 --> F2["Renderização / Lip-Sync na Nuvem (HeyGen / Tavus / Sync.so)"]
    end

    E5 -->|"Roteiro com Pontuação Fonética"| G["Síntese de Áudio na Nuvem (Gemini 3.8 TTS / ElevenLabs)"]
    D4 --> G
    G -->|"Áudio Final com Timbre + Cadência Reais"| H["Renderização do Avatar Final em Nuvem"]
    F2 --> H
```

---

## 3. Critérios de Curadoria

### Trilha A — Clonagem de Voz (Timbre e Entonação)
- **Qualidade vence volume:** 10–15 minutos secos com lapela rendem muito mais do que 2 horas com eco e música.
- **Rejeitar:** BGM/música de fundo densa, vento, eco de sala vazia, sobreposição de outra voz ou mistura de grito com fala calma.
- **Meta:** 15–30 minutos líquidos de fala limpa (ou 30s–2 min limpos + consentimento falado para Gemini 3.8 Flash TTS Voice Replication).

### Trilha B — Estilo de Fala e Roteiros
- **Prioridade de fontes:** Stories, lives e caixinhas de perguntas > entrevistas informais > Reels de teleprompter.
- **3 pilares obrigatórios:** Técnico/Didático, Storytelling/Caso Real e CTA.
- **Pontuação fonética:** manter contrações naturais (`tá`, `pra`, `né`, `cê`), pausas (`...`, `—`, vírgulas de respiração) e números por extenso falado; nunca corrigir para português formal.

### Trilha C — Avatar Visual
- Planos contínuos sem *jump cuts* a cada 2s, rosto frontal desobstruído (±15°), sem mãos ou legendas sobre a boca/queixo, ≥ 1080p e iluminação consistente.

---

## 4. Estrutura deste Repositório

- `app/` e `run.py` — Backend REST (Roteiro API) com SQLite WAL, autenticação `X-API-Key`, rate limiting, OpenAPI 3.1 (`/docs`) e geração em lote de até 10 roteiros por requisição.
- `web/` — Interface Web **Roteiro Studio** (tema claro/escuro, mesa editorial, ingestão de links do Instagram, editor do Manual de Tom de Voz e monitor de jobs).
- `pipeline-cli/` — Scripts CLI independentes para coleta (`yt-dlp`), auditoria (`ffprobe`), extração de áudio, transcrição na nuvem, síntese `gemini-3.8-flash-tts` e notebook Google Colab.
- `tests/` — Suíte automatizada de testes unitários e de integração HTTP.
