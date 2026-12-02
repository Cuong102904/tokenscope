---
name: tokenscope-verify
description: Run and troubleshoot tokenscope mechanical verification (--fast, --full, --ui) including Rust invariants, privacy checks, and headless Chrome E2E.
---

# tokenscope Verification Guide

- **Fast loop** (`scripts/harness/verify.sh --fast`):
  - `cargo fmt --all --check`
  - `cargo clippy --all-targets -- -D warnings`
  - `cargo test --test arch_invariants --test db_safety`
  - `node --check` on JS assets & scripts
  - `python3 scripts/harness/privacy_guard.py --repo`
  - `python3 -m unittest scripts/harness/test_harness.py`
- **Full loop** (`scripts/harness/verify.sh --full`):
  - Everything in `--fast`, plus `cargo test --all-targets` and `scripts/harness/verify_ui.sh`.
- **UI only** (`scripts/harness/verify_ui.sh`):
  - Boots an ephemeral `tokenscope serve` seeded by `scripts/demo/seed.py` under `env -i` and checks all 6 tabs at desktop (`1280x900`) and phone (`390x844`) in both `light` and `dark` themes via Chrome CDP.
  - Fails on any `Runtime.exceptionThrown`, error log entry, `/api/*` HTTP >= 400, missing `#status` `"Updated at "`, or horizontal overflow (`scrollWidth > innerWidth + 1`).
