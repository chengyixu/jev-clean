#!/bin/sh
# Build and prove `jev-clean`'s pure functional Rattle core (`rattle_core/`)
# with AnTT (`rattle-macos prove --dylib`), emitting the self-signed Apple Silicon
# `arm64-macos` shared library `src/jev_clean/domain/_bin/libjev_clean_rattle.dylib`.
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"

PATH="$HOME/.local/bin:$PATH"

if [ -n "${RATTLE_MACOS:-}" ] && [ -x "${RATTLE_MACOS}" ]; then
    DRIVER="${RATTLE_MACOS}"
elif command -v rattle-macos >/dev/null 2>&1; then
    DRIVER="$(command -v rattle-macos)"
else
    echo "error: rattle-macos driver not found (install rattle-macos to ~/.local/bin or set RATTLE_MACOS)" >&2
    exit 1
fi

OUT="$ROOT/src/jev_clean/domain/_bin/libjev_clean_rattle.dylib"
mkdir -p "$(dirname "$OUT")"

"$DRIVER" prove "$ROOT/rattle_core" \
    --crate-name jev_clean_rattle \
    --profile minimal \
    --dylib \
    -o "$OUT"

rm -rf "${OUT}.cache" "${OUT}.axioms"
codesign -v -v "$OUT"
shasum -a 256 "$OUT"
