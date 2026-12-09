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

1. Only the signed-in account can be asked (header comment, `codex_usage.rs:1-10`); other accounts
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

A. Do nothing. No risk; weaknesses 1, 3, 4 remain. (Weakness 2 is by design, see "Not changed".)

B. Adaptive refresh in the collector (`Collector::tick`, `src/collect.rs:235-286`, which today only
   calls `follow_switch_with`). Conditions, all behind the existing kv throttle:
   - ask once right after a shown window's `resets_at` has passed;
   - otherwise no new ask while a reading is younger than the stale limit (30 min for <=5h windows);
   - never below `MIN_INTERVAL_SECS` (`refresh.rs:9`), so nothing is asked more often than every 5 min;
   - Claude and Codex only; agy stays button-only (its `/usage` may use quota, CLAUDE.md Limits).
   Interaction: the browser's `autoTried` (`app.js:506-510`) keeps working; both paths share the kv
   throttle, so a second spawn inside 5 min returns `Throttled`. Needs a CLAUDE.md Limits update.
   Dropped from the first draft: "more often when `used_percent` is high" (no number, no source).

C. Skip `claude /usage` while a status line snapshot is fresh. NOT feasible as drafted: snapshots
   carry only `five_hour` and `weekly` (`claude_snapshots.rs:88-89`), while `/usage` also yields
   `weekly:<model>` (`claude_usage.rs:149-155`). Allowed only for accounts that have no `weekly:*`
   scope; otherwise dropped. ASSUMPTION logged.

D. Fewer `claude auth status --json` spawns (`claude_usage.rs:92`). Today `identify` runs only when
   `claude_account == default` and rewrites the cached key each time (`claude_usage.rs:292-299`).
   Trigger that uses no credential path: re-identify at most every N hours, and always when a `/usage`
   reading's plan changes. NOT stat-ing a Claude login file: CLAUDE.md allows metadata only for the
   Codex login file, and the file Claude uses is unverified. Risk: a missed account switch writes
   readings under the old `sha8` (hard to undo), so a switch-while-cache-warm test is required and
   N stays small (default 1 h) until the owner agrees otherwise.

E. Real multi-account reading. No known source for non-signed-in accounts; reading credentials is
   forbidden by CLAUDE.md. Branch `origin/docs/multi-account-design` exists and is to be read first.
   Needs owner input; out of scope here.

F. Measure before tuning: record per-tool refresh outcome and duration in kv rows only (no new table:
   `user_version = 1`, a schema change needs the owner), e.g. `claude:last_duration_ms`,
   `claude:fail_count`. Cheap, reversible, and gives B and D numbers.

Not changed: the 30-minute stale rule and the 5-minute throttle are documented rules
(`limits.rs:75-80`, CLAUDE.md Limits). Weakness 2 is a known trade-off, not a defect to fix here.

## Recommendation

F and D first (smallest, reversible), then B. C only in its restricted form. E needs the owner.
Each ships as its own PR; B (changes documented behaviour) and D (identity risk) need owner sign-off.

## Acceptance tests (hermetic, no real `claude`/`codex`/`agy`)

- F: a fake binary that succeeds and one that hangs write the expected kv rows.
- D: with a cached identity `identify` is not spawned (the fake counts calls); after N hours or a plan
  change it is; an account switch while the cache is warm lands readings under the new `sha8` within N.
- B: a window past `resets_at` triggers exactly one ask per throttle window; a fresh reading triggers
  none; agy is never asked by the collector.
- C (restricted): skipped only when no `weekly:*` card exists for that account.

## Verification

`scripts/harness/verify.sh --fast`; new hermetic tests using `TestSandbox` fake binaries
(`fake_ok`, `fake_fail`, `fake_hang`) and the injectable `now` of `refresh_with`.
