#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KIND="${1:?Usage: stage-package.sh flatpak|snap}"
case "$KIND" in
    flatpak|snap) ;;
    *) echo "Unbekannter Pakettyp: $KIND" >&2; exit 2 ;;
esac
STAGE="$ROOT/packaging/dist/$KIND-source"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -a "$ROOT/packaging/dist/linux/LokalesRAG" "$STAGE/bundle"
cp "$ROOT/packaging/launcher.sh" "$STAGE/launcher.sh"
cp "$ROOT/packaging/assets/lokal-rag.svg" "$STAGE/icon.svg"
if [[ "$KIND" == "flatpak" ]]; then
    cp "$ROOT/packaging/flatpak/de.lokalrag.LokalRAG.desktop" "$STAGE/app.desktop"
else
    cp "$ROOT/packaging/snap/lokales-rag.desktop" "$STAGE/app.desktop"
fi
printf '%s\n' "$STAGE"
