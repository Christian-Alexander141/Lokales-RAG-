#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
command -v snapcraft >/dev/null || { echo "snapcraft wird benötigt." >&2; exit 1; }
python3 - <<'PY'
import re
import subprocess

output = subprocess.check_output(["ldd", "--version"], text=True, stderr=subprocess.STDOUT)
match = re.search(r"glibc\s+(\d+)\.(\d+)", output, re.IGNORECASE)
if match and tuple(map(int, match.groups())) > (2, 39):
    raise SystemExit(
        "Dieser Host hat ein neueres glibc als das core24-Ziel. "
        "Baue das Bundle in einer Ubuntu-24.04/core24-Umgebung."
    )
PY
"$ROOT/packaging/build-linux.sh"
bash "$ROOT/packaging/stage-package.sh" snap
mkdir -p "$ROOT/packaging/dist"
cd "$ROOT"
snapcraft pack --output "$ROOT/packaging/dist/lokales-rag_1.0.0_amd64.snap"
printf '\nSnap-Paket: %s\n' "$ROOT/packaging/dist/lokales-rag_1.0.0_amd64.snap"
