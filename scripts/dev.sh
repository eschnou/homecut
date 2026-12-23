#!/bin/bash
# Start Homecut for development: backend (8770) + web dev server (5174).
#   scripts/dev.sh            real tools (ffmpeg, whisper, the local language model)
#   scripts/dev.sh --mock     no speech or language model, data in ./projects/mock
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "${1:-}" = "--mock" ]; then
    export HOMECUT_ENGINE=mock
    export HOMECUT_HOME="${HOMECUT_HOME:-$PWD/projects/mock}"
fi

[ -d web/node_modules ] || (cd web && npm install)

uv run homecut serve &
BACK=$!
(cd web && npm run dev) &
WEB=$!
trap 'kill $BACK $WEB 2>/dev/null || true' EXIT INT TERM
echo
echo "  Homecut → http://127.0.0.1:5174"
echo
wait
