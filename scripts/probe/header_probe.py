#!/usr/bin/env python3
"""Throwaway probe: which rate-limit headers and `usage` fields does a provider really send?

A loopback pass-through proxy. The client's own request (including its Authorization header)
is forwarded unchanged and only held in memory. What is printed:

  * method, path, status
  * response headers whose name starts with an allow-listed prefix (rate limit headers)
  * for the JSON / SSE body: every `usage` object, numbers only

Never printed or stored: request headers, request bodies, response bodies, any string value from
a `usage` object. Run it only against your own accounts; see scripts/probe/README.md.
"""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HEADER_PREFIXES = ("anthropic-ratelimit-", "x-codex-", "x-ratelimit-", "retry-after")
HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade",
              "proxy-authorization", "proxy-authenticate", "content-length", "content-encoding"}
MAX_BODY = 4 * 1024 * 1024


def numeric_leaves(obj, prefix: str = "") -> dict[str, float]:
    out: dict[str, float] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(numeric_leaves(v, f"{prefix}{k}."))
    elif isinstance(obj, bool):
        pass
    elif isinstance(obj, (int, float)):
        out[prefix.rstrip(".")] = obj
    return out


def find_usage(obj, found: list[dict[str, float]]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("usage", "usageMetadata") and isinstance(v, dict):
                found.append(numeric_leaves(v))
            else:
                find_usage(v, found)
    elif isinstance(obj, list):
        for v in obj:
            find_usage(v, found)


def usage_from_body(body: bytes) -> list[dict[str, float]]:
    found: list[dict[str, float]] = []
    text = body.decode("utf-8", "replace")
    try:
        find_usage(json.loads(text), found)
        return found
    except ValueError:
        pass
    for line in text.splitlines():  # server-sent events
        if line.startswith("data:"):
            try:
                find_usage(json.loads(line[5:].strip()), found)
            except ValueError:
                continue
    return found


def probe_report(method: str, path: str, status: int, headers: list[tuple[str, str]],
                 body: bytes) -> dict:
    return {
        "request": f"{method} {path.split('?')[0]}",
        "status": status,
        "rate_limit_headers": {k.lower(): v for k, v in headers
                               if k.lower().startswith(HEADER_PREFIXES)},
        "usage": usage_from_body(body[:MAX_BODY]),
    }


def make_handler(upstream: urllib.parse.ParseResult, out):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:  # silence default access log
            pass

        def _forward(self) -> None:
            length = int(self.headers.get("content-length") or 0)
            body = self.rfile.read(length) if length else b""
            headers = {k: v for k, v in self.headers.items()
                       if k.lower() not in HOP_BY_HOP | {"host", "accept-encoding"}}
            headers["Accept-Encoding"] = "identity"
            conn_cls = (http.client.HTTPSConnection if upstream.scheme == "https"
                        else http.client.HTTPConnection)
            conn = conn_cls(upstream.netloc, timeout=120)
            conn.request(self.command, self.path, body=body or None, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            rheaders = resp.getheaders()
            print(json.dumps(probe_report(self.command, self.path, resp.status, rheaders, data),
                             sort_keys=True), file=out, flush=True)
            self.send_response(resp.status)
            for k, v in rheaders:
                if k.lower() not in HOP_BY_HOP:
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            conn.close()

        do_GET = do_POST = do_PUT = do_DELETE = _forward

    return Handler


def serve(upstream_url: str, port: int, out=sys.stdout) -> ThreadingHTTPServer:
    up = urllib.parse.urlparse(upstream_url)
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(up, out))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--upstream", required=True, help="e.g. https://api.anthropic.com")
    ap.add_argument("--port", type=int, default=8801)
    args = ap.parse_args()
    srv = serve(args.upstream, args.port)
    print(f"probe on http://127.0.0.1:{args.port} -> {args.upstream} (Ctrl-C to stop)",
          file=sys.stderr)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
