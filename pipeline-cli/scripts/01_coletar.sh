#!/usr/bin/env bash
set -euo pipefail

# Etapa 1 — Coleta em lote idempotente via yt-dlp.
# Uso:
#   ./scripts/01_coletar.sh [arquivo_links] [pasta_destino] [--browser firefox]

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

LINKS_FILE="${1:-${HOME}/Documents/links-insta.txt}"
OUTPUT_DIR="${2:-${PROJECT_ROOT}/data/raw}"
BROWSER="${3:-}"

if [[ ! -f "${LINKS_FILE}" ]]; then
  echo "Erro: arquivo de links não encontrado: ${LINKS_FILE}" >&2
  exit 1
fi

if ! command -v yt-dlp >/dev/null 2>&1; then
  echo "Erro: yt-dlp não encontrado no PATH." >&2
  exit 1
fi

mkdir -p "${OUTPUT_DIR}"
ARCHIVE_FILE="${OUTPUT_DIR}/baixados.txt"

CMD=(
  yt-dlp
  -a "${LINKS_FILE}"
  -P "${OUTPUT_DIR}"
  -o "%(uploader|instagram)s/%(upload_date>%Y-%m-%d|sem-data)s_%(id)s.%(ext)s"
  --download-archive "${ARCHIVE_FILE}"
  -f "bv*+ba/b"
  --merge-output-format mp4
  --sleep-interval 3
  --max-sleep-interval 7
  -i
)

if [[ -n "${BROWSER}" ]]; then
  CMD+=(--cookies-from-browser "${BROWSER}")
fi

echo "Iniciando coleta em lote..."
echo "  Links:   ${LINKS_FILE}"
echo "  Destino: ${OUTPUT_DIR}"
echo "  Archive: ${ARCHIVE_FILE}"

"${CMD[@]}"
echo "Coleta concluída."
