#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"

MODE="full"
RUN_UI="auto"
STRICT_CI=0
REPORT_PATH=""

usage() {
  cat <<'EOF'
Usage: scripts/harness/verify.sh [--fast | --full | --ui] [--no-ui] [--strict-ci] [--report <path>]
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --fast) MODE="fast" ;;
    --full) MODE="full" ;;
    --ui) MODE="ui" ;;
    --no-ui) RUN_UI="no" ;;
    --strict-ci) STRICT_CI=1 ;;
    --report)
      shift
      [ "$#" -gt 0 ] || { echo "--report requires a path" >&2; exit 2; }
      REPORT_PATH="$1"
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

if [ "$RUN_UI" = "auto" ]; then
  if [ "$MODE" = "full" ] || [ "$MODE" = "ui" ]; then
    RUN_UI="yes"
  else
    RUN_UI="no"
  fi
fi

STEPS_FILE=$(mktemp)
STEP_LOG=$(mktemp)
trap 'rm -f "$STEPS_FILE" "$STEP_LOG"' EXIT

OVERALL_RC=0

run_step() {
  local name="$1"
  shift
  local start_ms end_ms dur_ms status rc
  start_ms=$(python3 -c 'import time; print(int(time.time()*1000))')
  echo "==> [$name]"
  if "$@" >"$STEP_LOG" 2>&1; then
    status="passed"
    rc=0
  else
    status="failed"
    rc=1
    OVERALL_RC=1
  fi
  end_ms=$(python3 -c 'import time; print(int(time.time()*1000))')
  dur_ms=$((end_ms - start_ms))
  cat "$STEP_LOG"
  echo "<== [$name] $status (${dur_ms}ms)"
  python3 - "$STEPS_FILE" "$name" "$status" "$dur_ms" "$STEP_LOG" <<'PY'
import json, sys
steps_file, name, status, dur_ms, log_path = sys.argv[1:]
with open(log_path, "r", encoding="utf-8", errors="replace") as f:
    lines = f.read().splitlines()
tail = "\n".join(lines[-40:])
entry = {
    "name": name,
    "status": status,
    "duration_ms": int(dur_ms),
    "output_tail": tail,
}
with open(steps_file, "a", encoding="utf-8") as f:
    f.write(json.dumps(entry) + "\n")
PY
  return 0
}

check_shell() {
  local sh_files=(install.sh scripts/harness/*.sh .githooks/pre-commit .githooks/pre-push .claude/hooks/post_edit_check.sh .claude/hooks/stop_gate.sh)
  if command -v shellcheck >/dev/null 2>&1; then
    shellcheck "${sh_files[@]}"
  else
    if [ "$STRICT_CI" -eq 1 ]; then
      echo "shellcheck not installed (--strict-ci enabled)" >&2
      return 1
    fi
    echo "NOTE: shellcheck not installed locally; falling back to sh -n / bash -n"
    for f in "${sh_files[@]}"; do
      if head -n1 "$f" | grep -q 'bash'; then
        bash -n "$f"
      else
        sh -n "$f"
      fi
    done
  fi
}

check_js() {
  node --check assets/web/app.js
  node --check scripts/demo/capture.mjs
  node --check scripts/harness/verify_ui.mjs
}

if [ "$MODE" != "ui" ]; then
  run_step "fmt" cargo fmt --all --check
  run_step "clippy" cargo clippy --all-targets -- -D warnings
  if [ "$MODE" = "fast" ]; then
    run_step "rust-tests" cargo test --test arch_invariants --test db_safety
  else
    run_step "rust-tests" cargo test --all-targets
  fi
  run_step "js-syntax" check_js
  run_step "shell-check" check_shell
  run_step "privacy" python3 scripts/harness/privacy_guard.py --repo
  run_step "harness-tests" python3 -m unittest scripts/harness/test_harness.py
  # These compare against origin/main; skip quietly where that ref is not available.
  if git rev-parse --verify -q origin/main >/dev/null; then
    run_step "zone-guard" python3 scripts/harness/zone_guard.py
    if [ "$MODE" = "full" ]; then
      run_step "revert-check" python3 scripts/harness/revert_check.py
    fi
  fi
fi

if [ "$RUN_UI" = "yes" ]; then
  run_step "ui-e2e" scripts/harness/verify_ui.sh
fi

python3 - "$STEPS_FILE" "$REPORT_PATH" "$MODE" "$OVERALL_RC" <<'PY'
import json, sys, time
steps_file, report_path, mode, overall_rc = sys.argv[1:]
steps = []
with open(steps_file, "r", encoding="utf-8") as f:
    for line in f:
        if line.strip():
            steps.append(json.loads(line))

print("\n=== Verify Summary ===")
for s in steps:
    print(f"  {s['name']:15s} {s['status']:8s} ({s['duration_ms']}ms)")

if report_path:
    payload = {
        "mode": mode,
        "ok": int(overall_rc) == 0,
        "generated_at": int(time.time()),
        "steps": steps,
    }
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
PY

exit "$OVERALL_RC"
