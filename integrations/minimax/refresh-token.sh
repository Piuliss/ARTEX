#!/bin/bash
# refresh-token.sh — renueva el token bearer que ARTEX usa contra el gateway de MiniMax.
#
# La credencial de MiniMax no es una API key estática: es un token OAuth con
# caducidad (unas 8 h) que el cliente de escritorio emite y rota por su cuenta.
# Por eso ARTEX lo lee de un fichero, y ese fichero hay que reescribir cuando el
# token rota.
#
# Uso:
#   ./refresh-token.sh <origen> [destino]
#
#   origen   fichero JSON con el token. Se aceptan dos formas:
#              - {"records": {"<id>": {"accessToken": "..."}}}   (MCode desktop)
#              - {"access_token": "..."}                        (formato plano)
#            También puede ser un fichero de texto con el token solo.
#            Si se omite, se usa $MINIMAX_TOKEN_SOURCE.
#   destino  fichero donde se escribe el token (por defecto, junto a este script).
#
# Entorno:
#   MINIMAX_TOKEN_SOURCE   ruta por defecto del fichero de origen
#
# Tras refrescar, reinicia ARTEX para que el provider se reconstruya con el
# token nuevo (el token se lee al construir el provider):
#   docker compose up -d --force-recreate artex
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="${1:-${MINIMAX_TOKEN_SOURCE:-}}"
DST="${2:-$HERE/minimax-token}"

if [ -z "$SRC" ]; then
  echo "uso: $0 <origen> [destino]" >&2
  echo "     o define MINIMAX_TOKEN_SOURCE" >&2
  exit 2
fi

if [ ! -f "$SRC" ]; then
  echo "ERROR: no existe el fichero de origen: $SRC" >&2
  exit 1
fi

python3 - "$SRC" "$DST" <<'PY'
import json, os, sys

src, dst = sys.argv[1], sys.argv[2]
token = None
expiry = None

try:
    with open(src) as fh:
        data = json.load(fh)
except (json.JSONDecodeError, OSError):
    data = None

if isinstance(data, dict):
    if isinstance(data.get("records"), dict):
        for rec in data["records"].values():
            if isinstance(rec, dict) and rec.get("accessToken"):
                token = rec["accessToken"]
                expiry = rec.get("expiresAtMs")
                break
    if token is None and data.get("access_token"):
        token = data["access_token"]
        expiry = data.get("expiresAtMs")

if token is None:
    # fichero de texto plano con el token
    with open(src) as fh:
        token = fh.read().strip()

if not token:
    raise SystemExit("no se pudo extraer un token de: %s" % src)

with open(dst, "w") as fh:
    fh.write(token)
os.chmod(dst, 0o600)

if expiry:
    import datetime
    print("caduca:", datetime.datetime.fromtimestamp(expiry / 1000))
print("token escrito en %s (%d bytes)" % (dst, len(token)))
PY

echo
echo "Reinicia ARTEX para que tome el token nuevo:"
echo "  docker compose up -d --force-recreate artex"
