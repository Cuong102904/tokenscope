#!/bin/sh
set -eu

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"

for cmd in node python3; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "verify_ui: required tool '$cmd' not found" >&2
    exit 1
  fi
done

CHROME=""
for cand in google-chrome chromium chromium-browser; do
  if command -v "$cand" >/dev/null 2>&1; then
    CHROME=$cand
    break
  fi
done
if [ -z "$CHROME" ]; then
  echo "verify_ui: google-chrome or chromium not found" >&2
  exit 1
fi

free_port() {
  python3 -c 'import socket
s = socket.socket()
s.bind(("127.0.0.1", 0))
print(s.getsockname()[1])
s.close()'
}

PORT=$(free_port)
CDP=$(free_port)
while [ "$CDP" = "$PORT" ]; do
  CDP=$(free_port)
done

TMP=$(mktemp -d)
HOME_DIR="$TMP/home"
mkdir -p "$HOME_DIR/.tokenscope" "$TMP/chrome"

SERVER_PID=""
CHROME_PID=""
cleanup() {
  [ -n "$SERVER_PID" ] && kill "$SERVER_PID" 2>/dev/null || true
  [ -n "$CHROME_PID" ] && kill "$CHROME_PID" 2>/dev/null || true
  [ -n "$SERVER_PID" ] && wait "$SERVER_PID" 2>/dev/null || true
  [ -n "$CHROME_PID" ] && wait "$CHROME_PID" 2>/dev/null || true
  rm -rf "$TMP" 2>/dev/null || { sleep 0.3; rm -rf "$TMP" 2>/dev/null || true; }
}
trap cleanup EXIT

if [ "${TOKENSCOPE_VERIFY_RELEASE:-0}" = "1" ]; then
  cargo build --release --quiet
  BIN="$ROOT/target/release/tokenscope"
else
  cargo build --quiet
  BIN="$ROOT/target/debug/tokenscope"
fi

cat > "$HOME_DIR/.tokenscope/config.toml" <<'EOF'
claude_account = "work"

[labels]
"claude:work" = "Work"
"codex:a1b2c3d4" = "Work"
"codex:e5f6a7b8" = "Personal"
"agy:9c8d7e6f" = "Personal"
EOF

env -i HOME="$HOME_DIR" PATH=/usr/bin:/bin TZ="${TZ:-UTC}" "$BIN" collect >/dev/null
python3 -I "$ROOT/scripts/demo/seed.py" "$HOME_DIR/.tokenscope/tokenscope.db"

env -i HOME="$HOME_DIR" PATH=/usr/bin:/bin TZ="${TZ:-UTC}" \
  "$BIN" serve --port "$PORT" >"$TMP/server.log" 2>&1 &
SERVER_PID=$!

"$CHROME" --headless=new --no-sandbox --disable-gpu \
  --remote-debugging-port="$CDP" --user-data-dir="$TMP/chrome" \
  --hide-scrollbars --window-size=1280,900 about:blank >"$TMP/chrome.log" 2>&1 &
CHROME_PID=$!

python3 - "$PORT" "$CDP" <<'PY'
import sys, time, urllib.request

srv_port, cdp_port = sys.argv[1], sys.argv[2]
urls = [
    f"http://127.0.0.1:{srv_port}/api/meta",
    f"http://127.0.0.1:{cdp_port}/json/version",
]
deadline = time.time() + 15.0
for url in urls:
    while True:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as r:
                if r.status == 200:
                    break
        except Exception:
            if time.time() >= deadline:
                raise SystemExit(f"Timed out waiting for {url}")
            time.sleep(0.1)
PY

node "$ROOT/scripts/harness/verify_ui.mjs" "http://127.0.0.1:$PORT" "$CDP"
