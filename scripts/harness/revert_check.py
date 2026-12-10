#!/usr/bin/env python3
"""Prove the tests added in a change actually test the change.

Take the integration test files the change added or edited, put the product code (src/, assets/)
back to what it was at the base, and run just those tests. At least one must fail (a build error
counts: the test needs the new code). If they all pass on the old code, they cannot tell old from
new and prove nothing. Then the real code is run again as a control and must pass.
Runs in a throw-away git worktree; your working tree is not touched.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRODUCT = ("src/", "assets/")


def pick(changed: list[str]) -> tuple[list[str], bool]:
    """(test names to run, whether product code changed) from `git diff --name-only`."""
    tests = sorted(
        {
            m.group(1)
            for p in changed
            if (m := re.fullmatch(r"tests/([A-Za-z0-9_]+)\.rs", p))
        }
    )
    product = any(p.startswith(PRODUCT) for p in changed)
    return tests, product


def run(cmd: list[str], cwd: Path, env: dict[str, str]) -> int:
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True).returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--head", default="HEAD")
    args = ap.parse_args(argv)

    def git(*a: str, cwd: Path = ROOT) -> str:
        return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout

    base = git("merge-base", args.base, args.head).strip()
    tests, product = pick(git("diff", "--name-only", base, args.head).split())
    if not product:
        print("revert_check: skipped (no product code changed)")
        return 0
    if not tests:
        print(
            "revert_check: FAIL: product code changed (src/ or assets/) but no integration test "
            "in tests/ was added or edited. Add a test that fails on the old code.",
            file=sys.stderr,
        )
        return 1

    flags = [f"--test={t}" for t in tests]
    env = {**os.environ, "CARGO_TARGET_DIR": str(ROOT / "target")}
    work = Path(tempfile.mkdtemp(prefix="revert-check-"))
    wt = work / "wt"
    try:
        git("worktree", "add", "--detach", str(wt), args.head)
        git("rm", "-r", "-q", "--", "src", "assets", cwd=wt)
        git("checkout", base, "--", "src", "assets", cwd=wt)
        print(f"revert_check: product code at {base[:8]}, tests {', '.join(tests)}")
        on_old = run(["cargo", "test", *flags], wt, env)
        if on_old == 0:
            print(
                "revert_check: FAIL: the new or edited tests all PASS on the old product code, "
                "so they do not test the change. Make a test assert the new behaviour; do not "
                "weaken or delete one.",
                file=sys.stderr,
            )
            return 1
        print("revert_check: tests fail on old code, as they should")
        git("checkout", args.head, "--", "src", "assets", cwd=wt)
        if run(["cargo", "test", *flags], wt, env) != 0:
            print("revert_check: FAIL: the tests also fail on the new code", file=sys.stderr)
            return 1
        print("revert_check: ok (fail before, pass after)")
        return 0
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=ROOT, capture_output=True)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
