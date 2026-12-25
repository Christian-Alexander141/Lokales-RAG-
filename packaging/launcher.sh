#!/bin/sh
set -eu
if [ -n "${SNAP_USER_DATA:-}" ]; then
    export LOKAL_RAG_DATA_DIR="$SNAP_USER_DATA/data"
    prefix="$SNAP"
elif [ -n "${FLATPAK_ID:-}" ]; then
    export LOKAL_RAG_DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/lokal-rag"
    prefix="/app"
else
    prefix="/app"
fi
exec "$prefix/lib/lokal-rag/LokalesRAG" "$@"
