#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
command -v flatpak-builder >/dev/null || { echo "flatpak-builder wird benötigt." >&2; exit 1; }
command -v flatpak >/dev/null || { echo "flatpak wird benötigt." >&2; exit 1; }
"$ROOT/packaging/build-linux.sh"
bash "$ROOT/packaging/stage-package.sh" flatpak
BUILD_DIR="$ROOT/packaging/build/flatpak"
REPO="$ROOT/packaging/dist/flatpak-repo"
OUTPUT="$ROOT/packaging/dist/LokalesRAG.flatpak"
mkdir -p "$REPO" "$ROOT/packaging/dist"
flatpak-builder --force-clean --repo="$REPO" "$BUILD_DIR" "$ROOT/packaging/flatpak/de.lokalrag.LokalRAG.yml"
flatpak build-bundle "$REPO" "$OUTPUT" de.lokalrag.LokalRAG
printf '\nFlatpak-Bundle: %s\n' "$OUTPUT"
