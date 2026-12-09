# tokenscope Coding Agent Harness

This harness wraps `Cuong102904/tokenscope` in five mechanical layers so coding agents can refactor the control plane safely, deterministically, and without leaking credentials or pushing to the wrong remote.

## Layers

1. **Multi-Agent Context & Ledger**
   - `AGENTS.md` (cross-agent rules) and `CLAUDE.md` (domain & code map).
   - `docs/harness/TASKS.json`: structured task ledger with dependencies, verification profile, retry budget, and acceptance criteria.

2. **Git & Claude Code Guardrails**
   - `.githooks/pre-commit`: runs `scripts/harness/privacy_guard.py --staged`, `cargo fmt --all --check`, `node --check`, and `sh -n`.
   - `.githooks/pre-push`: hard-blocks pushes to `origin` (`theinfitech/tohaku.git`) and pushes to `refs/heads/main`.
   - Install git hooks once in your local repo/worktree with:
     ```sh
     scripts/harness/install-hooks.sh
     ```
   - `.claude/settings.json` + `.claude/hooks/`:
     - `pre_tool_guard.py`: blocks reading credential files and dangerous `git push` / `gh pr create` commands.
     - `post_edit_check.sh`: runs `rustfmt --check` / `node --check` immediately after edits.
     - `stop_gate.sh`: when `TOKENSCOPE_HARNESS_STRICT=1` (set automatically by `run_loop.py`), requires `verify.sh --fast` to pass before the agent stops.
   - `.claude/agents/plan-critic.md` + `review-plan.sh`: a read-only adversarial reviewer. After a new file is written under `docs/superpowers/specs|plans/`, a `PostToolUse` hook (matcher `Write` only, so fixes do not retrigger it) asks Claude to run it. Disable with `TOKENSCOPE_SKIP_PLAN_REVIEW=1`.
   - `permissions` in `.claude/settings.json`: `deny` for credential files; `ask` before editing the verification machinery (`verify.sh`, hooks, `.githooks`, `arch_invariants.rs`, CI workflows) so a check cannot be loosened silently. Normal tests stay editable.
   - `docs/harness/ASSUMPTIONS.md`: log of unverified assumptions; risk rules live in `AGENTS.md` rule 6 and the Design rules in `CLAUDE.md`.
   - `.claude/skills/`: `tokenscope-refactor`, `tokenscope-verify`, and `tokenscope-pr`.

3. **Unified Mechanical Verification (`scripts/harness/verify.sh`)**
   - `--fast`: `fmt`, `clippy`, `arch_invariants` + `db_safety`, `js-syntax`, `shell-check`, `privacy`, `harness-tests`.
   - `--full` (default): everything in `--fast`, plus `cargo test --all-targets` and headless Chrome UI E2E (`verify_ui.sh`).
   - `--ui`: runs `verify_ui.sh` only (desktop `1280x900` and phone `390x844`, light and dark theme, all 6 tabs, checks `#status`, console/page errors, API errors, and horizontal overflow).
   - `--no-ui`: full Rust + JS + privacy + harness tests without Chrome.
   - `--strict-ci`: fails if `shellcheck` is not installed locally.
   - `--report <path>`: writes a JSON report with step timings, statuses, and output tails.

4. **Shared Rust Test Sandbox & Architectural Invariants**
   - `tests/common/mod.rs` (`TestSandbox`): isolated `TempDir` home, SQLite connection, deterministic clock, serialized fake-binary generator (`fake_ok`, `fake_fail`, `fake_hang`, `fake_malformed`), and `isolated_cmd` (`env_clear()`).
   - `tests/arch_invariants.rs`: mechanically enforces `safety` guard usage in `src/adapters/`, `Vendor` parity across `model.rs`/`main.rs`/`app.js`, loopback binding + `host_guard`, clean `tests/fixtures/`, sandbox fault injection, and fast `collect::run_all` smoke test.

5. **Autonomous Coding Loop Runner (`scripts/harness/run_loop.py`)**
   - Isolates each task into its own sibling worktree via `scripts/harness/worktree.sh`.
   - Builds attempt prompts from `AGENTS.md`, task spec, acceptance criteria, and prior verification/review failures.
   - Supports `--agent claude`, `--agent codex`, or a custom `--agent cmd --agent-cmd "..."` template.
   - Optionally runs a reviewer pass (`--review`), commits verified work (`--auto-commit`), and updates `docs/harness/TASKS.json`. Never pushes automatically.

## Common Workflows

```sh
# List tasks and see which dependencies are satisfied
python3 scripts/harness/run_loop.py --list

# Preview the next runnable task without touching git or invoking an agent
python3 scripts/harness/run_loop.py --next --dry-run

# Run a single task with Claude Code in an isolated worktree
python3 scripts/harness/run_loop.py --task T1-provider-trait --agent claude --auto-commit

# Run a single task with Codex CLI and a reviewer check
python3 scripts/harness/run_loop.py --task T1-provider-trait --agent codex --review --auto-commit

# Run up to 2 runnable tasks sequentially
python3 scripts/harness/run_loop.py --all --max-tasks 2 --agent claude --auto-commit

# Push a completed task branch safely and open a PR on Cuong102904/tokenscope
git push customer <branch>
GH_TOKEN=$(gh auth token -u Cuong102904) gh pr create -R Cuong102904/tokenscope --base main --head <branch>
```
