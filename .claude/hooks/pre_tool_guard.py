#!/usr/bin/env python3
"""Claude Code PreToolUse safety guard for tokenscope.

Exit codes (Claude Code hook contract):
  0 -> allow
  2 -> block tool call and feed stderr message back to Claude
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

BLOCKED_BASENAMES = {"auth.json", ".credentials.json"}
FORCE_PUSH_RE = re.compile(r"(?:^|\s)(?:-f|--force|--force-with-lease)(?:\s|$)")


# `git push [-u] origin claude/<topic>` (optionally src: or refs/heads/ prefix) and nothing else.
# `^` and `$` keep `&&`, `;` or extra refspecs from riding along.
CLAUDE_BRANCH_PUSH_RE = re.compile(
    r"^git\s+push\s+(?:-u\s+|--set-upstream\s+)?origin\s+"
    r"(?:HEAD:|[\w./-]+:)?(?:refs/heads/)?claude/[\w./-]+$"
)


def is_repo_test_or_source(path_str: str) -> bool:
    norm = path_str.replace("\\", "/")
    if "/tests/fixtures/" in norm or norm.startswith("tests/fixtures/"):
        return True
    if any(
        marker in norm
        for marker in ("/src/", "/tests/", "/scripts/harness/", "/.claude/")
    ):
        return norm.endswith((".rs", ".py", ".sh", ".md", ".toml"))
    return False


def is_forbidden_credential_path(path_str: str) -> bool:
    if not path_str or is_repo_test_or_source(path_str):
        return False
    name = Path(path_str).name.lower()
    if name in BLOCKED_BASENAMES:
        return True
    if name.startswith("openai-codex-accounts.json"):
        return True
    if name.startswith("oauth") and name.endswith(".json"):
        return True
    if name.endswith(".key"):
        return True
    if "credential" in name:
        return True
    return False


def check_bash_command(cmd: str) -> str | None:
    stripped = " ".join(cmd.strip().split())

    # Block dangerous git push targets / force pushes
    if re.search(r"\bgit\s+(?:-C\s+\S+\s+)?push\b", stripped):
        if FORCE_PUSH_RE.search(stripped):
            return "Blocked force push. Use normal commits on a feature branch."
        if re.search(r"\bgit\s+(?:-C\s+\S+\s+)?push\s+(?:--?\S+\s+)*origin\b", stripped):
            if CLAUDE_BRANCH_PUSH_RE.search(stripped):
                return None  # cloud sessions: origin is tokenscope; only claude/* branches
            return "Blocked 'git push origin': remote 'origin' is not tokenscope. Use 'git push customer <branch>'."
        if re.search(r"\bmain\b", stripped) and not re.search(r":\s*(?!main\b)\S+", stripped):
            # Allow `git push customer main:feat/...` only if explicitly pushing to a non-main branch,
            # otherwise block pushing `main` directly.
            if re.search(r"(?:^|\s)(?:customer\s+)?(?:refs/heads/)?main(?:\s|$)", stripped):
                return "Blocked direct push to 'main'. Push a feature branch to 'customer' and open a PR."

    # Block gh pr create unless targeting Cuong102904/tokenscope
    if re.search(r"\bgh\s+pr\s+create\b", stripped):
        if not re.search(r"(?:-R|--repo)\s*=?\s*Cuong102904/tokenscope\b", stripped):
            return "Blocked 'gh pr create' without '-R Cuong102904/tokenscope'."

    # Block shell commands reading well-known credential files directly
    cred_cmd_patterns = [
        r"\.codex/auth\.json",
        r"\.claude/\.credentials\.json",
        r"openai-codex-accounts\.json",
        r"\.local/share/opencode/auth\.json",
    ]
    for pat in cred_cmd_patterns:
        if re.search(pat, stripped) and "tests/fixtures/" not in stripped:
            return f"Blocked bash command referencing forbidden credential file ({pat})."

    return None


def evaluate(payload: dict) -> tuple[bool, str]:
    tool = payload.get("tool_name", "")
    tool_input = payload.get("tool_input") or {}

    if tool in {"Read", "Edit", "Write"}:
        file_path = str(tool_input.get("file_path") or "")
        if is_forbidden_credential_path(file_path):
            return (
                False,
                f"Blocked {tool} on credential path '{file_path}' (violates tokenscope safety rules).",
            )

    if tool == "Bash":
        cmd = str(tool_input.get("command") or "")
        reason = check_bash_command(cmd)
        if reason:
            return False, reason

    return True, ""


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        return 0
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return 0

    allowed, reason = evaluate(payload)
    if not allowed:
        print(f"tokenscope pre_tool_guard: {reason}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
