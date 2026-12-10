# AGENTS.md — tokenscope Coding Agent Guide

Shared instructions for any coding agent (Claude Code, Codex CLI, Antigravity, Pi) working on `Cuong102904/tokenscope`.

## Quick Commands

```sh
scripts/harness/verify.sh --fast               # fmt + clippy + invariant/safety tests + js + privacy + harness unit tests
scripts/harness/verify.sh --full               # full CI-equivalent suite + headless Chrome UI E2E
scripts/harness/verify.sh --ui                 # headless Chrome dashboard check (desktop + 390px phone, light + dark)
scripts/harness/worktree.sh create <branch>    # create/reuse isolated sibling worktree off customer/main
scripts/harness/run_loop.py --list             # view refactor task ledger and dependency readiness
scripts/harness/run_loop.py --next --dry-run   # preview next runnable task without mutating git
```

## Hard Rules (Non-Negotiable)

1. **Git remote & branch safety**
   - Push **ONLY** to the `customer` remote (`git push customer <branch>`).
   - **NEVER** push to `origin` (it points to an unrelated repository) and **NEVER** push directly to `main`.
   - Open PRs with: `GH_TOKEN=$(gh auth token -u Cuong102904) gh pr create -R Cuong102904/tokenscope ...`
   - Do not merge PRs; the repository owner merges.
2. **Privacy & credentials (`src/safety.rs`)**
   - **NEVER** open or read credential files (`auth.json`, `.credentials.json`, `openai-codex-accounts.json*`, `oauth*.json`, `*.key`, or filenames containing `credential` / `token`).
   - All adapter file reads MUST go through `safety::open_guarded` or `safety::read_to_string_guarded`.
   - **NEVER** commit real emails, real machine home paths, raw account IDs, or real session logs (`tests/fixtures/` uses synthetic `example.com` / `/home/u/` data only).
3. **Hermetic tests**
   - Tests MUST NEVER spawn real `claude`, `codex`, `agy`, or `cswap` binaries or touch the user's real `$HOME`.
   - Use `tests/common/mod.rs` (`TestSandbox`) with fake binaries and isolated `TempDir` homes.
4. **Loopback server & process endpoints**
   - `tokenscope serve` binds `127.0.0.1` only with `host_guard`. Process-triggering endpoints require the `X-Tokenscope` header.
5. **Verification before completion**
   - Rust changes: `scripts/harness/verify.sh --fast` (or `--full` before PR).
   - Dashboard changes (`assets/web/`): `scripts/harness/verify.sh --ui` must pass with 0 page errors and 0 horizontal overflow on desktop and phone (`390px`).

6. **Risk-based decisions**
   - Reversible and machine-checkable: decide and log the assumption in `docs/harness/ASSUMPTIONS.md`.
   - Hard to reverse (SQLite schema/migrations, deleting user data, releases, CI workflows,
     credentials, remotes): stop and ask the owner.
   - Never weaken or delete a test or harness check to get green.

## Further Reading

- [CLAUDE.md](CLAUDE.md) — detailed architecture, code map, token/cost/limit semantics, and workflow.
- [docs/harness/README.md](docs/harness/README.md) — 5-layer agent harness guide and autonomous loop usage.
- [docs/harness/TASKS.json](docs/harness/TASKS.json) — structured task ledger for the control-plane overhaul.
