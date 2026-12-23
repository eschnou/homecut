#!/bin/bash
# Start Homecut and open it in the browser.
#
# The first time it installs what the app itself needs (its Python packages, and the
# page, which is built from web/). After that it starts in a second or two, and builds
# the page again only when its sources have changed.
#
#   scripts/start.sh                 start, open the browser
#   scripts/start.sh --no-browser    start only
#   scripts/start.sh --port 9000     on another port
set -euo pipefail
cd "$(dirname "$0")/.."

need() {
    command -v "$1" >/dev/null 2>&1 && return
    echo "Homecut needs $1, which is not installed. $2" >&2
    exit 1
}
need uv "Install it with: brew install uv"
need ffmpeg "Install it with: brew install ffmpeg"

# The page: built once, and again when its sources are newer than the build.
if [ ! -f web/dist/index.html ] ||
    [ -n "$(find web/src web/index.html web/package.json -newer web/dist/index.html -print -quit 2>/dev/null)" ]; then
    need npm "Install Node.js with: brew install node"
    echo "Building the page (about a minute the first time)…"
    (
        cd web
        [ -d node_modules ] || npm ci --no-audit --no-fund
        npm run build
    )
fi

exec uv run homecut start "$@"
