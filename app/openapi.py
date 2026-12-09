"""OpenAPI 3.1 specification and interactive Swagger UI page."""

from __future__ import annotations

from typing import Any


def build_openapi_spec(server_url: str = "http://127.0.0.1:8080") -> dict[str, Any]:
    """Return a complete OpenAPI 3.1 document describing all Roteiro API endpoints."""
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Roteiro Studio API",
            "version": "1.0.0",
            "description": (
                "API REST 100% nuvem (Gemini) para geração diária em lote (10 roteiros/dia com anti-repetição), "
                "ingestão de estilo via links do Instagram e fluxo de edição/aprovação/exportação pronta para TTS."
            ),
        },
        "servers": [{"url": server_url}],
        "components": {
            "securitySchemes": {
                "ApiKeyAuth": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
                "BearerAuth": {"type": "http", "scheme": "bearer"},
            }
        },
        "security": [{"ApiKeyAuth": []}, {"BearerAuth": []}],
        "paths": {
            "/health": {
                "get": {
                    "summary": "Healthcheck do serviço e banco SQLite",
                    "security": [],
                    "responses": {"200": {"description": "Serviço operacional"}},
                }
            },
            "/api/v1/style-profile": {
                "get": {"summary": "Retorna o perfil do cliente e o Manual de Tom de Voz", "responses": {"200": {"description": "OK"}}},
                "put": {"summary": "Atualiza nome, nicho, CTA padrão ou Manual de Tom de Voz", "responses": {"200": {"description": "Atualizado"}}},
            },
            "/api/v1/style-profile/ingest-instagram": {
                "post": {
                    "summary": "Baixa links do Instagram (yt-dlp), transcreve via Gemini, classifica e opcionalmente reconstrói o Manual",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "example": {
                                    "urls": ["https://www.instagram.com/reel/EXEMPLO/"],
                                    "rebuild_manual": True,
                                    "sync": False,
                                }
                            }
                        },
                    },
                    "responses": {"202": {"description": "Job enfileirado"}, "200": {"description": "Concluído (sync=true)"}},
                }
            },
            "/api/v1/style-profile/rebuild-manual": {
                "post": {
                    "summary": "Reconstrói o Manual de Tom de Voz na nuvem usando todos os exemplos salvos",
                    "responses": {"202": {"description": "Job enfileirado"}, "200": {"description": "Manual reconstruído"}},
                }
            },
            "/api/v1/style-examples": {
                "get": {"summary": "Lista transcrições reais de referência (filtrável por ?intent=tecnico|historia|cta)", "responses": {"200": {"description": "OK"}}},
                "post": {
                    "summary": "Cadastra manualmente uma transcrição/exemplo real de fala",
                    "responses": {"201": {"description": "Criado"}},
                },
            },
            "/api/v1/style-examples/{id}": {
                "delete": {"summary": "Remove um exemplo de estilo", "responses": {"204": {"description": "Removido"}}},
            },
            "/api/v1/batches": {
                "get": {"summary": "Lista lotes diários com contagem por status (draft/approved/rejected/recorded)", "responses": {"200": {"description": "OK"}}},
                "post": {
                    "summary": "Gera um lote diário de roteiros (padrão: 10/dia) com anti-repetição e filtro de campanha",
                    "requestBody": {
                        "required": False,
                        "content": {
                            "application/json": {
                                "example": {
                                    "count": 10,
                                    "date": "2026-01-15",
                                    "campaign": "Campanha promocional de lançamento, foco em economia",
                                    "sync": False,
                                }
                            }
                        },
                    },
                    "responses": {"202": {"description": "Job enfileirado"}, "201": {"description": "Lote criado (sync=true)"}},
                },
            },
            "/api/v1/batches/{date}/export": {
                "get": {
                    "summary": "Exporta o pacote do dia (?format=md|txt|json&status=approved)",
                    "responses": {"200": {"description": "Exportação pronta"}},
                }
            },
            "/api/v1/scripts": {
                "get": {
                    "summary": "Lista roteiros com filtros (?date=&status=&intent=&q=&page=1&per_page=20)",
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/api/v1/scripts/{id}": {
                "get": {"summary": "Retorna 1 roteiro completo", "responses": {"200": {"description": "OK"}, "404": {"description": "Não encontrado"}}},
                "patch": {"summary": "Edita texto fonético, título, CTA, intenção ou notas (recalcula QA automaticamente)", "responses": {"200": {"description": "Atualizado"}}},
                "delete": {"summary": "Remove 1 roteiro", "responses": {"204": {"description": "Removido"}}},
            },
            "/api/v1/scripts/{id}/status": {
                "post": {
                    "summary": "Altera o status de aprovação (draft | approved | rejected | recorded)",
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"example": {"status": "approved", "notes": "Pronto para gravar"}}},
                    },
                    "responses": {"200": {"description": "Status atualizado"}},
                }
            },
            "/api/v1/scripts/{id}/regenerate": {
                "post": {
                    "summary": "Regenera 1 roteiro individual na nuvem com instrução opcional de ajuste",
                    "requestBody": {
                        "required": False,
                        "content": {"application/json": {"example": {"instruction": "Deixe mais curto (~35s) e com chamada mais direta"}}},
                    },
                    "responses": {"200": {"description": "Roteiro regenerado"}},
                }
            },
            "/api/v1/scripts/{id}/export": {
                "get": {
                    "summary": "Exporta 1 roteiro (?format=txt|md|json; txt vem limpo pronto para TTS)",
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/api/v1/jobs": {
                "get": {"summary": "Lista jobs assíncronos recentes (ingestão e geração em lote)", "responses": {"200": {"description": "OK"}}},
            },
            "/api/v1/jobs/{id}": {
                "get": {"summary": "Consulta o andamento e o resultado de um job assíncrono", "responses": {"200": {"description": "OK"}}},
            },
        },
    }


SWAGGER_UI_HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Roteiro API — Documentação Swagger</title>
  <link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css" />
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
  <script>
    window.onload = () => {
      SwaggerUIBundle({ url: '/openapi.json', dom_id: '#swagger-ui' });
    };
  </script>
</body>
</html>
"""
