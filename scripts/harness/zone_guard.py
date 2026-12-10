#!/usr/bin/env python3
"""Fail when a change touches a zone that needs an owner decision, without a recorded approval.

CLAUDE.md ("Design rules") says these are hard to reverse and must be asked first:
a SQLite schema change, the Cargo.toml version, CI/release workflows, credential-safety code.
This turns that sentence into a check. Approval is a commit trailer in the range
(`Owner-Approved: schema`) or, for uncommitted work, TOKENSCOPE_OWNER_APPROVED=schema,ci.
Only the owner adds a trailer for a decision the owner made; never add one to get green.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

ZONES = {
    "schema": "SQLite schema or migration (src/db.rs CREATE/ALTER/DROP/user_version)",
    "ci": "CI or release workflow (.github/workflows/)",
    "release": "Cargo.toml version",
    "credentials": "credential-safety code (src/safety.rs)",
}
SCHEMA_LINE = re.compile(r"\b(CREATE|ALTER|DROP)\s+(TABLE|INDEX)|user_version|const SCHEMA", re.I)
VERSION_LINE = re.compile(r"^version\s*=")


def changed_lines(diff: str) -> dict[str, list[str]]:
    """Map file -> added/removed lines (without the +/- marker) from a unified diff."""
    out: dict[str, list[str]] = {}
    cur = None
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            cur = line[6:]
            out.setdefault(cur, [])
        elif line.startswith("--- a/"):
            cur = line[6:]
            out.setdefault(cur, [])
        elif cur and line[:1] in "+-" and not line.startswith(("+++", "---")):
            out[cur].append(line[1:])
    return out


def touched_zones(diff: str) -> set[str]:
    zones: set[str] = set()
    for path, lines in changed_lines(diff).items():
        if path.startswith(".github/workflows/"):
            zones.add("ci")
        elif path == "src/safety.rs":
            zones.add("credentials")
        elif path == "src/db.rs" and any(SCHEMA_LINE.search(l) for l in lines):
            zones.add("schema")
        elif path == "Cargo.toml" and any(VERSION_LINE.match(l) for l in lines):
            zones.add("release")
    return zones


def approved(messages: str, env: str) -> set[str]:
    found = {z.strip() for z in env.split(",") if z.strip()}
    for m in re.finditer(r"^Owner-Approved:\s*(.+)$", messages, re.M | re.I):
        found |= {z.strip().lower() for z in m.group(1).split(",") if z.strip()}
    return found


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", default="origin/main")
    args = ap.parse_args(argv)
    try:
        merge_base = git("merge-base", args.base, "HEAD").strip()
    except subprocess.CalledProcessError:
        print(f"zone_guard: cannot find base {args.base}; fetch it first", file=sys.stderr)
        return 2
    diff = git("diff", "-U0", merge_base)
    messages = git("log", "--format=%B", f"{merge_base}..HEAD")
    needed = touched_zones(diff)
    missing = sorted(needed - approved(messages, os.environ.get("TOKENSCOPE_OWNER_APPROVED", "")))
    if not missing:
        print(f"zone_guard: ok (zones touched: {', '.join(sorted(needed)) or 'none'})")
        return 0
    for z in missing:
        print(f"zone_guard: this change touches {ZONES[z]}.", file=sys.stderr)
    print(
        "This needs an owner decision first (CLAUDE.md, Design rules). Stop and ask the owner. "
        "Once they agree, record it as a commit trailer `Owner-Approved: "
        + ",".join(missing)
        + "`. Do not add the trailer yourself to get past this check.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
