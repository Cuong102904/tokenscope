# Limits refresh optimization (draft)

Status: draft for review. Not implemented. Code references are to `origin/main` (2b2cacf).

## Problem

The dashboard shows 5-hour and weekly limit usage per account. Readings come from three places:

- Claude Code status line snapshots (`src/statusline.rs:99` `write_snapshot`, ingested by
  `src/adapters/claude_snapshots.rs`): free and instant, but only while Claude Code is running.
- On-demand CLI runs: `claude -p /usage` (`src/adapters/claude_usage.rs:263` `refresh_with`),
  `codex app-server` (`src/adapters/codex_usage.rs:78` `ask`), `agy /usage`.
- Codex account switch detection (`src/adapters/codex_usage.rs:218` `follow_switch_with`).

Observed weaknesses:

1. Only the signed-in account can be asked (header comment of `codex_usage.rs`); other accounts
   stay stale until the user logs in again.
2. Freshness rules do not match the data: throttle is 5 min per tool
   (`src/adapters/refresh.rs:9`), a 5h reading is "stale" only after 30 min
   (`src/query/limits.rs:76`), so a reading can be 30 min old and shown as current.
3. Each Claude refresh spawns `claude -p /usage` and also `claude auth status --json`
   (`claude_usage.rs:92` `identify`), even when the account is already known.
4. Auto refresh is driven by the browser (`assets/web/app.js:506` `autoCandidate`, 30 s timer at
   `app.js:923`); with no tab open only Codex switch detection runs (`src/collect.rs`, tick).
5. No measurement of refresh success rate or duration.

## Options

A. Do nothing. No risk; weaknesses 1-4 remain.

B. Adaptive refresh inside the collector: ask right after `resets_at` passes, rarely when far from
   reset, more often when `used_percent` is high. Touches `collect.rs`, `refresh.rs`.

C. Skip `claude /usage` while a status line snapshot is newer than a few minutes. Needs the
   snapshot to carry the same scopes as `/usage`.

D. Call `claude auth status` only on first run or when the login file changes (metadata only,
   like `follow_switch_with`).

E. Real multi-account reading. No known source for non-signed-in accounts; reading credentials
   is forbidden by CLAUDE.md. See branch `docs/multi-account-design`.

## Recommendation

D, then C, then B. Each is reversible and testable with fake binaries and an injected clock.
E needs owner input.

## Verification

`scripts/harness/verify.sh --fast`; new hermetic tests using `TestSandbox` fake binaries
(`fake_ok`, `fake_fail`, `fake_hang`) and the injectable `now` of `refresh_with`.
