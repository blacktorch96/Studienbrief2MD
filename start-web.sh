#!/usr/bin/env bash
# Startet die Web-Oberfläche (http://127.0.0.1:5000)
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v uv >/dev/null 2>&1; then
    echo "uv ist nicht installiert (https://docs.astral.sh/uv/)." >&2
    exit 1
fi
uv sync
exec uv run webapp.py
