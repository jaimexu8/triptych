#!/bin/sh
set -eu
if [ -n "${TRIPTYCH_FIXTURE_TARGET:-}" ]; then
  python -m triptych.devtools.fixtures "$TRIPTYCH_FIXTURE_TARGET"
fi
cd /app/web
node node_modules/vite/bin/vite.js --configLoader native &
cd /app
exec python -m triptych
