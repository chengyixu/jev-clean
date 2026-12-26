#!/bin/sh
# Build and prove `jev-clean`'s pure functional Rattle core (`rattle_core/`)
# with AnTT, emitting the self-signed Apple Silicon `arm64-macos` shared library
# `src/jev_clean/domain/_bin/libjev_clean_rattle.dylib`.
# Compatible with both `rattle-macos prove --dylib` and `rattle-macos` v0.3.0+ (`prove` + `dylib`).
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

if "$DRIVER" prove --help 2>&1 | grep -q -- '--dylib'; then
    "$DRIVER" prove "$ROOT/rattle_core" \
        --crate-name jev_clean_rattle \
        --profile minimal \
        --dylib \
        -o "$OUT"
else
    TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/jev-rattle-prove.XXXXXX")"
    trap 'rm -rf "$TMP_DIR"' EXIT INT TERM
    "$DRIVER" prove "$ROOT/rattle_core/src/main.rt" \
        --crate-name jev_clean_rattle \
        -o "$TMP_DIR/jev_clean_rattle_verdict"
    "$DRIVER" dylib "$ROOT/rattle_core/src/main.rt" \
        --crate-name jev_clean_rattle \
        --profile minimal \
        -o "$OUT"
fi

rm -rf "${OUT}.cache" "${OUT}.axioms"
codesign -v -v "$OUT"
shasum -a 256 "$OUT"
