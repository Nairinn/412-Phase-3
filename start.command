#!/bin/bash
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
fi
if [ ! -f .env ]; then
  cp .env.example .env
  .venv/bin/python - <<'PY'
from pathlib import Path
import secrets
p=Path('.env')
p.write_text(p.read_text().replace('replace-this-with-a-random-local-secret',secrets.token_hex(32)))
PY
fi
.venv/bin/python database/setup.py
printf '\nOpen http://127.0.0.1:5050 in your browser. Press Control+C here to stop.\n'
exec .venv/bin/python backend/app.py
