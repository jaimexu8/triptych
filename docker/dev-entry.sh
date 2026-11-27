#!/bin/sh
set -eu
python -m triptych.devtools.fixtures /fixtures
cd /app/web
node node_modules/vite/bin/vite.js --configLoader native &
cd /app
exec python -m triptych
