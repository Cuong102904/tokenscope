# header_probe (experiment, not a supported feature)

Question it answers: which rate-limit headers and `usage` fields does a provider really send for
*your* account? Decide with evidence before building anything on it. tokenscope does not use it.

A loopback pass-through proxy. The client's own request (including its `Authorization` header) is
forwarded unchanged and held in memory only. It prints, per request: method and path without the
query string, status, response headers starting with `anthropic-ratelimit-`, `x-codex-`,
`x-ratelimit-`, `retry-after`, and every `usage` object, numbers only.

Never printed or stored: request headers or bodies, response bodies, cookies, query strings,
string values of `usage`.

```sh
python3 scripts/probe/header_probe.py --upstream https://api.anthropic.com --port 8801
# in another shell, point one client at it, e.g.
ANTHROPIC_BASE_URL=http://127.0.0.1:8801 claude
python3 scripts/probe/selftest.py   # hermetic check with a fake upstream and a fake secret
```

Run it only on your own machine and your own accounts, never in a shared or cloud session
(the token would leave your computer), and do not redirect its output into a file you commit.

Known limits: it buffers the whole response, so streaming looks delayed through it; no TLS on the
local side; header names are community-reported and undocumented, so they may change; whether a
client accepts a custom base URL while signed in with a subscription is unverified.
Codex with a ChatGPT login and `agy` signed in with Google cannot be pointed at it.
