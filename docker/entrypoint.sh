#!/bin/bash
set -euo pipefail

echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Sincronizador de Inventario"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Mode: ${1:-api}"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

case "${1:-api}" in
  api)
    echo "▶ Starting FastAPI server on :8000 ..."
    exec uvicorn app.main:app \
      --host 0.0.0.0 \
      --port 8000 \
      --workers 1 \
      --log-level info \
      --no-access-log
    ;;
  worker)
    echo "▶ Starting ARQ background worker ..."
    exec python -m arq app.services.worker.WorkerSettings
    ;;
  *)
    echo "ERROR: Unknown mode '${1}'. Use 'api' or 'worker'."
    exit 1
    ;;
esac
