import http.client, io, json, sys, threading, importlib.util
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

spec = importlib.util.spec_from_file_location("probe", str(__import__("pathlib").Path(__file__).with_name("header_probe.py")))
probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)

SECRET = "sk" + "-ant" + "-oat-FAKE-SECRET-123456"  # built at runtime: no key-shaped literal in the repo
seen = {}

class Up(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        seen["auth"] = self.headers.get("authorization")
        seen["body"] = self.rfile.read(n)
        if self.path.startswith("/sse"):
            body = (b'event: message_start\ndata: {"message":{"usage":{"input_tokens":11,"output_tokens":1,"service_tier":"standard"}}}\n\n'
                    b'event: message_delta\ndata: {"usage":{"output_tokens":42}}\n\n')
            ctype = "text/event-stream"
        else:
            body = json.dumps({"id": "msg_x", "content": [{"text": "SECRET-BODY-TEXT"}],
                               "usage": {"input_tokens": 100, "output_tokens": 7,
                                         "cache_read_input_tokens": 5, "service_tier": "standard"}}).encode()
            ctype = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("anthropic-ratelimit-unified-5h-utilization", "0.37")
        self.send_header("anthropic-ratelimit-unified-5h-reset", "1790000000")
        self.send_header("x-codex-primary-used-percent", "12")
        self.send_header("set-cookie", "session=SHOULD-NOT-APPEAR")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

up = ThreadingHTTPServer(("127.0.0.1", 0), Up)
threading.Thread(target=up.serve_forever, daemon=True).start()
out = io.StringIO()
pr = probe.serve(f"http://127.0.0.1:{up.server_address[1]}", 0, out)
threading.Thread(target=pr.serve_forever, daemon=True).start()

def call(path):
    c = http.client.HTTPConnection("127.0.0.1", pr.server_address[1], timeout=10)
    c.request("POST", path, body=b'{"prompt":"SECRET-PROMPT"}',
              headers={"Authorization": f"Bearer {SECRET}", "Content-Type": "application/json"})
    r = c.getresponse(); data = r.read(); return r.status, data

ok = True
def check(name, cond):
    global ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name)

st, data = call("/v1/messages?key=QUERYSECRET")
check("json: status 200 forwarded", st == 200)
check("json: body forwarded unchanged", b"SECRET-BODY-TEXT" in data)
check("json: upstream got the client's Authorization", seen["auth"] == f"Bearer {SECRET}")
check("json: upstream got the request body", b"SECRET-PROMPT" in seen["body"])
st, data = call("/sse")
check("sse: status 200", st == 200)

lines = [json.loads(l) for l in out.getvalue().splitlines()]
check("two reports printed", len(lines) == 2)
j, s = lines
check("json: 5h header captured", j["rate_limit_headers"].get("anthropic-ratelimit-unified-5h-utilization") == "0.37")
check("json: codex header captured", j["rate_limit_headers"].get("x-codex-primary-used-percent") == "12")
check("json: usage numbers only", j["usage"] == [{"input_tokens": 100, "output_tokens": 7, "cache_read_input_tokens": 5}])
check("json: query string dropped from path", j["request"] == "POST /v1/messages")
check("sse: usage from both events", s["usage"] == [{"input_tokens": 11, "output_tokens": 1}, {"output_tokens": 42}])
text = out.getvalue()
for needle in (SECRET, "SECRET-PROMPT", "SECRET-BODY-TEXT", "SHOULD-NOT-APPEAR", "QUERYSECRET", "Bearer"):
    check(f"printed output never contains {needle!r}", needle not in text)
print("ALL OK" if ok else "SOME FAILED"); sys.exit(0 if ok else 1)
