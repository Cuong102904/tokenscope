#!/usr/bin/env python3
"""Privacy & secret guardrail for tokenscope.

Checks staged files, git diffs, or repository files for:
- Real secret/token prefixes (constructed dynamically to avoid self-matching)
- Real /home/<user>/ or /Users/<user>/ paths outside the synthetic allowlist
- Non-synthetic email addresses inside tests/fixtures/
- Forbidden credential filenames (with allowlist for synthetic negative tests)
"""

from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
from pathlib import Path

HOME_USER_ALLOWLIST = {
    "u",
    "user",
    "test",
    "runner",
    "ubuntu",
    "ci",
    "example",
    "demo",
    "dev",
}

FIXTURE_EMAIL_DOMAIN_ALLOWLIST = {
    "example.com",
    "example.org",
    "example.net",
    "example.test",
    "test.local",
    "anthropic.com",
}

ALLOWED_CREDENTIAL_FIXTURES = {
    "tests/fixtures/pi/auth.json",
}

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Anthropic API key", re.compile("sk-" + r"ant-[A-Za-z0-9_-]{10,}")),
    ("OpenAI key", re.compile("sk-" + r"(?:proj-|live-|test-)[A-Za-z0-9_-]{12,}")),
    ("GitHub OAuth token", re.compile("gh" + r"[opusr]_[A-Za-z0-9]{12,}")),
    ("Bearer JWT", re.compile("Bearer " + r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    (
        "Private key block",
        re.compile("-----BEGIN " + r"(?:RSA |EC |OPENSSH |)PRIVATE KEY-----"),
    ),
]

HOME_PATH_RE = re.compile(r"/(?:home|Users)/([A-Za-z0-9][A-Za-z0-9._-]*)/")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")

PATH_SCAN_PREFIXES = ("tests/fixtures/", "src/", "assets/", "docs/")
IGNORED_PARTS = {"target", ".git", ".harness-runs", "__pycache__", "node_modules"}
BINARY_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".db",
    ".sqlite",
    ".woff",
    ".woff2",
}


def is_forbidden_credential_name(rel_path: str) -> bool:
    name = Path(rel_path).name.lower()
    if rel_path in ALLOWED_CREDENTIAL_FIXTURES:
        return False
    if name in {"auth.json", ".credentials.json"}:
        return True
    if name.startswith("openai-codex-accounts.json"):
        return True
    if name.startswith("oauth") and name.endswith(".json"):
        return True
    if name.endswith(".key"):
        return True
    if "credential" in name and name.endswith(".json"):
        return True
    return False


def should_scan_content(rel_path: str) -> bool:
    p = Path(rel_path)
    if any(part in IGNORED_PARTS for part in p.parts):
        return False
    if p.suffix.lower() in BINARY_EXTS:
        return False
    if rel_path.endswith("chart.umd.min.js"):
        return False
    return True


def check_file(root: Path, rel_path: str) -> list[str]:
    violations: list[str] = []
    rel_norm = rel_path.replace("\\", "/").lstrip("./")
    if is_forbidden_credential_name(rel_norm):
        violations.append(f"{rel_norm}: forbidden credential filename")

    full = root / rel_norm
    if not full.is_file() or not should_scan_content(rel_norm):
        return violations

    try:
        raw = full.read_bytes()
    except OSError as exc:
        violations.append(f"{rel_norm}: unable to read file ({exc})")
        return violations

    if b"\x00" in raw[:4096]:
        return violations

    text = raw.decode("utf-8", errors="replace")
    check_home = rel_norm.startswith(PATH_SCAN_PREFIXES)
    check_email = rel_norm.startswith("tests/fixtures/")

    for lineno, line in enumerate(text.splitlines(), start=1):
        for label, pat in SECRET_PATTERNS:
            if pat.search(line):
                violations.append(f"{rel_norm}:{lineno}: potential {label} detected")

        if check_home:
            for match in HOME_PATH_RE.finditer(line):
                user = match.group(1)
                if user not in HOME_USER_ALLOWLIST:
                    violations.append(
                        f"{rel_norm}:{lineno}: non-synthetic home path '/home/{user}/' (use '/home/u/' in fixtures/docs)"
                    )

        if check_email:
            for match in EMAIL_RE.finditer(line):
                domain = match.group(1).lower()
                if domain not in FIXTURE_EMAIL_DOMAIN_ALLOWLIST:
                    violations.append(
                        f"{rel_norm}:{lineno}: non-synthetic email domain '@{domain}' in fixture"
                    )

    return violations


def git_files(root: Path, args: list[str]) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def collect_repo_files(root: Path) -> list[str]:
    try:
        tracked = set(git_files(root, ["ls-files"]))
        untracked = set(git_files(root, ["ls-files", "--others", "--exclude-standard"]))
        return sorted(tracked | untracked)
    except RuntimeError:
        files: list[str] = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in IGNORED_PARTS]
            for fn in filenames:
                rel = os.path.relpath(os.path.join(dirpath, fn), root)
                if not any(fnmatch.fnmatch(fn, pat) for pat in ("*.pyc",)):
                    files.append(rel.replace("\\", "/"))
        return sorted(files)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="tokenscope privacy and secret guard")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--staged", action="store_true", help="Scan staged files only")
    group.add_argument("--diff", metavar="BASE", help="Scan files changed relative to BASE")
    group.add_argument("--repo", action="store_true", help="Scan all tracked & untracked repo files (default)")
    parser.add_argument("--root", default=".", help="Repository root path")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if args.staged:
        files = git_files(root, ["diff", "--cached", "--name-only", "--diff-filter=ACMR"])
    elif args.diff:
        files = git_files(root, ["diff", "--name-only", "--diff-filter=ACMR", args.diff])
    else:
        files = collect_repo_files(root)

    violations: list[str] = []
    for rel in files:
        violations.extend(check_file(root, rel))

    if violations:
        print("privacy_guard: BLOCKED due to privacy/secret violations:", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)
        return 1

    print(f"privacy_guard: ok ({len(files)} files checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
