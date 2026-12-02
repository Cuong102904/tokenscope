#!/bin/sh
set -u

if [ "${TOKENSCOPE_HARNESS_STRICT:-0}" != "1" ]; then
  exit 0
fi

ROOT=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
cd "$ROOT"

OUT=$(mktemp)
trap 'rm -f "$OUT"' EXIT

if scripts/harness/verify.sh --fast >"$OUT" 2>&1; then
  exit 0
fi

echo "stop_gate: verify.sh --fast failed; please fix before finishing:" >&2
tail -n 40 "$OUT" >&2
exit 2
