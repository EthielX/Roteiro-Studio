#!/usr/bin/env bash
set -euo pipefail

# Gera o lote diário de 10 roteiros inéditos 100% na nuvem (Gemini API).
# Uso:
#   ./scripts/gerar_10_hoje.sh [nicho_ou_campanha_opcional]

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
NICHO="${1:-}"

CMD=(
  python3 "${SCRIPT_DIR}/07_gerar_lote_diario.py"
  --count 10
  --provider gemini
  --model gemini-3.5-flash
  --fallback-model gemini-3.5-flash-lite
  --workers 2
)

if [[ -n "${NICHO}" ]]; then
  CMD+=(--nicho "${NICHO}")
fi

"${CMD[@]}"
