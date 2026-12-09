#!/bin/sh
# PostToolUse hook (matcher: Write). When a new spec or plan file is created, ask Claude to run the
# read-only plan-critic subagent on it. Matches Write only, so edits made while addressing the
# review do not trigger another round.
set -u

FILE=$(python3 -c 'import json, sys
try:
    d = json.load(sys.stdin)
    print((d.get("tool_input") or {}).get("file_path") or "")
except Exception:
    pass')

case "$FILE" in
  */docs/superpowers/specs/*.md|*/docs/superpowers/plans/*.md|docs/superpowers/specs/*.md|docs/superpowers/plans/*.md)
    ;;
  *) exit 0 ;;
esac

[ "${TOKENSCOPE_SKIP_PLAN_REVIEW:-0}" = "1" ] && exit 0

python3 - "$FILE" <<'PY'
import json, sys
f = sys.argv[1]
print(json.dumps({
    "decision": "block",
    "reason": (
        f"{f} is a new spec/plan. Before implementing, run the plan-critic subagent on it "
        "(Agent tool, subagent_type plan-critic). Fix every BLOCKER and MAJOR finding, list the "
        "rest in docs/harness/ASSUMPTIONS.md, and tell the user what changed. "
        "Skip only if the user said so."
    ),
}))
PY
exit 0
