#!/bin/sh
# Provisiona credenciales y workflows en n8n, luego arranca el servidor.
# Convención: cada archivo en /provision/workflows/ se llama <id>.json,
# donde <id> es el ID del workflow definido en el propio JSON.
set -e

CREDS=/provision/credentials/credentials.json
WORKFLOWS_DIR=/provision/workflows

if [ -f "$CREDS" ]; then
  echo "[provision] Importando credenciales..."
  n8n import:credentials --input="$CREDS" || true
fi

if ls "$WORKFLOWS_DIR"/*.json >/dev/null 2>&1; then
  echo "[provision] Importando workflows..."
  for f in "$WORKFLOWS_DIR"/*.json; do
    echo "[provision]   -> $f"
    n8n import:workflow --input="$f" || true
  done

  echo "[provision] Publicando (activando) workflows..."
  for f in "$WORKFLOWS_DIR"/*.json; do
    id=$(basename "$f" .json)
    echo "[provision]   -> publish:workflow --id=$id"
    n8n publish:workflow --id="$id" || true
  done
fi

echo "[provision] Iniciando n8n..."
exec n8n start
