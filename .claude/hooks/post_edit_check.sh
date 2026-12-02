#!/bin/sh
set -u

FILE=$(python3 -c 'import json, sys
try:
    d = json.load(sys.stdin)
    print((d.get("tool_input") or {}).get("file_path") or "")
except Exception:
    pass')

[ -z "$FILE" ] && exit 0
[ ! -f "$FILE" ] && exit 0

case "$FILE" in
  *.rs)
    if command -v rustfmt >/dev/null 2>&1; then
      rustfmt --edition 2024 --check "$FILE" >/dev/null 2>&1 || \
        echo "post_edit_check: note: $FILE is not rustfmt-formatted yet" >&2
    fi
    ;;
  *.js|*.mjs)
    case "$FILE" in
      *chart.umd.min.js) ;;
      *)
        if command -v node >/dev/null 2>&1; then
          node --check "$FILE" 2>&1 || true
        fi
        ;;
    esac
    ;;
esac

exit 0
