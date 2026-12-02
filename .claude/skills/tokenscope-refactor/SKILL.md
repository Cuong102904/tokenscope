---
name: tokenscope-refactor
description: Standard TDD refactor workflow for tokenscope in an isolated worktree using TestSandbox and verify.sh.
---

# tokenscope Refactor Workflow

1. **Read context first**:
   - Read `AGENTS.md`, `CLAUDE.md`, and the target task in `docs/harness/TASKS.json`.
2. **Isolate in a worktree**:
   - Never work directly on `main`. Use `scripts/harness/worktree.sh create <branch> customer/main`.
3. **Follow architectural & safety invariants**:
   - All adapter file opens/reads MUST go through `src/safety.rs` (`open_guarded` / `read_to_string_guarded`).
   - All external CLI calls MUST have bounded timeouts, never run real `claude`/`codex`/`agy`/`cswap` in tests, and use `tests/common/mod.rs` (`TestSandbox`).
   - Do not commit real emails, real machine home paths, or real session logs to `tests/fixtures/`.
4. **TDD cycle**:
   - Add failing test(s) first using `TestSandbox` (`fake_ok`, `fake_fail`, `fake_hang`, `fake_malformed`).
   - Implement the minimal clean change.
   - Run `scripts/harness/verify.sh --fast` during iteration, then `scripts/harness/verify.sh --full` before completion.
