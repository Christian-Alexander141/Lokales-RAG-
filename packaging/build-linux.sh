#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
npm ci
npm run build
if [[ ! -d .venv-build ]]; then
    python3 -m venv --system-site-packages .venv-build
fi
source .venv-build/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt
if [[ "${INSTALL_HUGGINGFACE:-0}" == "1" ]]; then
    python -m pip install -r requirements-huggingface.txt
fi
python -m PyInstaller \
    --noconfirm \
    --clean \
    --distpath "$ROOT/packaging/dist/linux" \
    --workpath "$ROOT/packaging/build/linux" \
    "$ROOT/packaging/LocalRAG.spec"
printf '\nLinux-Bundle: %s\n' "$ROOT/packaging/dist/linux/LokalesRAG"
