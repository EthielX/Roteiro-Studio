# Roteiro API — Backend REST de Geração de Roteiros

API REST leve em **Python 3.12 + SQLite WAL** (zero `pip install`, zero IA local, **100% Gemini na nuvem**) projetada para integrar facilmente com **n8n**, **WhatsApp** ou qualquer frontend/app.

## Módulos incluídos
1. **Gerador em lote (10 roteiros/dia):** memória anti-repetição dos últimos 60 temas em SQLite, filtro de campanha/tema, mix balanceado (`4 tecnico + 3 historia + 3 cta`) e QA automático de pontuação fonética para TTS.
2. **Cadastro de estilo por links do Instagram:** recebe URLs do Instagram → baixa via `yt-dlp` → transcreve verbatim na nuvem via Gemini → classifica intenção → reconstrói o Manual de Tom de Voz.
3. **Editor, aprovação e exportação:** editar texto fonético (recalculando duração e QA na hora), regenerar 1 roteiro com instrução de ajuste, controlar status (`draft` → `approved` → `recorded` / `rejected`) e exportar em `.txt` (limpo p/ TTS), `.md` ou `.json`.

---

## Como iniciar o servidor

```bash
python3 run.py
```

- **Base URL:** `http://127.0.0.1:8080`
- **Swagger UI interativo:** `http://127.0.0.1:8080/docs`
- **OpenAPI 3.1 JSON:** `http://127.0.0.1:8080/openapi.json`
- **Autenticação:** envie `X-API-Key: <API_KEY do .env>` (ou `Authorization: Bearer <API_KEY>`) em todas as rotas `/api/v1/*`.

---

## Exemplos rápidos (`curl` / n8n)

### 1. Listar os roteiros de hoje
```bash
curl -s "http://127.0.0.1:8080/api/v1/scripts?date=2026-01-15" \
  -H "X-API-Key: $API_KEY"
```

### 2. Disparar lote de 10 roteiros/dia (assíncrono — ideal para n8n)
```bash
curl -s -X POST "http://127.0.0.1:8080/api/v1/batches" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{
    "count": 10,
    "date": "2026-01-15",
    "campaign": "Campanha promocional de lançamento, foco em economia",
    "sync": false
  }'
```
Retorna `202 Accepted` com `job.id`. Consulte o progresso em `GET /api/v1/jobs/<job_id>`.

### 3. Ingerir novos links do Instagram para atualizar o estilo
```bash
curl -s -X POST "http://127.0.0.1:8080/api/v1/style-profile/ingest-instagram" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{
    "urls": ["https://www.instagram.com/reel/SEU_REEL/"],
    "rebuild_manual": true,
    "sync": false
  }'
```

### 4. Editar, regenerar e aprovar um roteiro
```bash
# Editar texto fonético (recalcula palavras, duração e QA)
curl -s -X PATCH "http://127.0.0.1:8080/api/v1/scripts/<SCRIPT_ID>" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{"content": "Olha só... novo texto ajustado com pausas naturais... chama no link da bio!"}'

# Regenerar 1 roteiro com instrução específica na nuvem
curl -s -X POST "http://127.0.0.1:8080/api/v1/scripts/<SCRIPT_ID>/regenerate" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{"instruction": "Deixe mais curto (~35s) e com chamada mais direta"}'

# Aprovar roteiro
curl -s -X POST "http://127.0.0.1:8080/api/v1/scripts/<SCRIPT_ID>/status" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{"status": "approved", "notes": "Pronto para gravar"}'
```

### 5. Exportar pronto para TTS ou WhatsApp
```bash
# 1 roteiro em texto puro pronto para TTS:
curl -s "http://127.0.0.1:8080/api/v1/scripts/<SCRIPT_ID>/export?format=txt" \
  -H "X-API-Key: $API_KEY"

# Pacote completo do dia somente dos aprovados (Markdown, TXT ou JSON):
curl -s "http://127.0.0.1:8080/api/v1/batches/2026-01-15/export?format=md&status=approved" \
  -H "X-API-Key: $API_KEY"
```

---

## Testes automatizados

```bash
python3 -m unittest discover -s tests -v
```
