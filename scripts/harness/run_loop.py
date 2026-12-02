#!/usr/bin/env python3
"""Autonomous coding loop runner for tokenscope.

Reads a structured task ledger (docs/harness/TASKS.json), isolates each task
in a worktree via scripts/harness/worktree.sh (unless --in-place), invokes a
coding agent (claude, codex, or a custom command template), runs mechanical
verification (scripts/harness/verify.sh), optionally runs a reviewer pass, and
retries with structured failure feedback up to max_attempts.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

PROTECTED_BRANCHES = {"main", "master"}


def repo_root(start: Path | None = None) -> Path:
    cwd = str(start or Path.cwd())
    proc = subprocess.run(
        ["git", "-C", cwd, "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return Path(proc.stdout.strip()).resolve()
    return (start or Path.cwd()).resolve()


def load_ledger(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        raise ValueError(f"Invalid task ledger format in {path}")
    return data


def save_ledger(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    tmp.replace(path)


def is_ready(task: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> bool:
    if task.get("status") != "pending":
        return False
    for dep in task.get("depends_on") or []:
        dep_task = by_id.get(dep)
        if not dep_task or dep_task.get("status") != "done":
            return False
    return True


def print_tasks(data: dict[str, Any]) -> None:
    tasks = data["tasks"]
    by_id = {t["id"]: t for t in tasks}
    print(f"Base branch: {data.get('base_branch', 'customer/main')}")
    print(f"{'ID':28s} {'STATUS':9s} {'READY':6s} {'PROFILE':8s} {'TITLE'}")
    print("-" * 88)
    for t in tasks:
        ready = "yes" if is_ready(t, by_id) else "no"
        print(
            f"{t['id']:28s} {t.get('status', 'pending'):9s} {ready:6s} "
            f"{t.get('verify_profile', 'full'):8s} {t.get('title', '')}"
        )


def resolve_worktree(
    root: Path,
    branch: str,
    base_branch: str,
    in_place: bool,
    dry_run: bool,
) -> Path:
    if branch in PROTECTED_BRANCHES:
        raise RuntimeError(f"Refusing to run on protected branch '{branch}'")
    if in_place:
        return root
    if dry_run:
        slug = "".join(c if c.isalnum() or c in "._-" else "-" for c in branch.replace("/", "-"))
        wt_root = Path(os.environ.get("TOKENSCOPE_WT_ROOT") or root.parent)
        return wt_root / f"tokenscope-wt-{slug}"
    proc = subprocess.run(
        ["bash", str(root / "scripts/harness/worktree.sh"), "create", branch, base_branch],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"worktree.sh create failed: {proc.stderr.strip() or proc.stdout.strip()}")
    lines = [l.strip() for l in proc.stdout.splitlines() if l.strip()]
    if not lines:
        raise RuntimeError("worktree.sh create produced no path")
    return Path(lines[-1]).resolve()


def build_prompt(
    worktree: Path,
    task: dict[str, Any],
    attempt: int,
    prev_feedback: str,
) -> str:
    agents_md = worktree / "AGENTS.md"
    agents_text = agents_md.read_text(encoding="utf-8") if agents_md.is_file() else ""
    criteria = "\n".join(f"- {c}" for c in (task.get("acceptance_criteria") or []))
    sections = [
        f"# Task {task['id']}: {task['title']}",
        f"Attempt: {attempt} of {task.get('max_attempts', 3)}",
        f"Branch: {task['branch']}",
        f"Verify profile: --{task.get('verify_profile', 'full')}",
        "",
        "## Specification",
        task.get("spec", ""),
        "",
        "## Acceptance Criteria",
        criteria,
        "",
        "## Repository Hard Rules (from AGENTS.md)",
        agents_text.strip(),
        "",
        "## Execution Instructions",
        f"- Work inside `{worktree}` only. Do NOT push or merge.",
        f"- Ensure `scripts/harness/verify.sh --{task.get('verify_profile', 'full')}` passes before finishing.",
    ]
    if prev_feedback:
        sections.extend(
            [
                "",
                "## Previous Attempt Failure Feedback (Fix These Issues)",
                prev_feedback,
            ]
        )
    return "\n".join(sections).strip() + "\n"


def run_process(
    cmd: list[str] | str,
    cwd: Path,
    env: dict[str, str],
    timeout: int,
    log_path: Path,
    shell: bool = False,
) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=shell,
            check=False,
        )
        combined = proc.stdout + ("\n" + proc.stderr if proc.stderr else "")
        log_path.write_text(combined, encoding="utf-8")
        return proc.returncode, combined
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        err = (exc.stderr or "") if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", "replace")
        combined = f"{out}\n{err}\nTIMEOUT after {timeout}s\n"
        log_path.write_text(combined, encoding="utf-8")
        return 124, combined


def invoke_agent(
    agent: str,
    agent_cmd: str | None,
    prompt: str,
    prompt_file: Path,
    worktree: Path,
    task_id: str,
    attempt: int,
    timeout: int,
    log_path: Path,
) -> tuple[int, str]:
    env = os.environ.copy()
    env["TOKENSCOPE_HARNESS_STRICT"] = "1"
    env["TOKENSCOPE_HARNESS_RUN"] = "1"

    if agent == "cmd":
        if not agent_cmd:
            raise ValueError("--agent-cmd is required when --agent=cmd")
        rendered = agent_cmd.format(
            prompt_file=shlex.quote(str(prompt_file)),
            worktree=shlex.quote(str(worktree)),
            task_id=shlex.quote(task_id),
            attempt=attempt,
        )
        return run_process(rendered, worktree, env, timeout, log_path, shell=True)

    if agent == "claude":
        extra = shlex.split(
            os.environ.get(
                "TOKENSCOPE_CLAUDE_ARGS",
                "-p --permission-mode acceptEdits --allowedTools Read,Edit,Write,Glob,Grep,Bash",
            )
        )
        cmd = ["claude", *extra, "--", prompt]
        return run_process(cmd, worktree, env, timeout, log_path)

    if agent == "codex":
        extra = shlex.split(os.environ.get("TOKENSCOPE_CODEX_ARGS", "exec"))
        cmd = ["codex", *extra, prompt]
        return run_process(cmd, worktree, env, timeout, log_path)

    raise ValueError(f"Unsupported agent: {agent}")


def format_verify_feedback(report_path: Path, verify_out: str) -> str:
    parts: list[str] = []
    if report_path.is_file():
        try:
            rep = json.loads(report_path.read_text(encoding="utf-8"))
            for step in rep.get("steps", []):
                if step.get("status") != "passed":
                    parts.append(
                        f"### Failed step: {step.get('name')}\n```\n{step.get('output_tail', '')}\n```"
                    )
        except json.JSONDecodeError:
            pass
    if not parts:
        tail = "\n".join(verify_out.splitlines()[-40:])
        parts.append(f"### Verification tail\n```\n{tail}\n```")
    return "\n\n".join(parts)


def run_review(
    agent: str,
    review_cmd: str | None,
    worktree: Path,
    base_branch: str,
    task: dict[str, Any],
    attempt_dir: Path,
    timeout: int,
) -> tuple[bool, str]:
    diff_proc = subprocess.run(
        ["git", "-C", str(worktree), "diff", f"{base_branch}..HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    diff_text = diff_proc.stdout
    if not diff_text.strip():
        status_diff = subprocess.run(
            ["git", "-C", str(worktree), "diff"],
            capture_output=True,
            text=True,
            check=False,
        )
        diff_text = status_diff.stdout

    review_prompt_file = attempt_dir / "review_prompt.md"
    review_prompt = (
        f"Review changes for task {task['id']} ({task['title']}).\n"
        "Check correctness, safety rules (src/safety.rs, no real credentials/emails/paths), and acceptance criteria.\n"
        "End your response with exactly one line: `VERDICT: PASS` or `VERDICT: FAIL`.\n\n"
        f"```diff\n{diff_text[:30000]}\n```\n"
    )
    review_prompt_file.write_text(review_prompt, encoding="utf-8")
    review_log = attempt_dir / "review.log"
    env = os.environ.copy()
    env["TOKENSCOPE_HARNESS_RUN"] = "1"

    if review_cmd:
        rendered = review_cmd.format(
            prompt_file=shlex.quote(str(review_prompt_file)),
            worktree=shlex.quote(str(worktree)),
            task_id=shlex.quote(task["id"]),
        )
        rc, out = run_process(rendered, worktree, env, timeout, review_log, shell=True)
    elif agent == "codex":
        rc, out = run_process(["codex", "exec", review_prompt], worktree, env, timeout, review_log)
    else:
        rc, out = run_process(["claude", "-p", review_prompt], worktree, env, timeout, review_log)

    passed = rc == 0 and "VERDICT: PASS" in out and "VERDICT: FAIL" not in out
    return passed, out


def auto_commit(worktree: Path, task: dict[str, Any], exclude_paths: list[str] | None = None) -> str | None:
    st = subprocess.run(
        ["git", "-C", str(worktree), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    )
    if not st.stdout.strip():
        head = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
        return head.stdout.strip()

    subprocess.run(["git", "-C", str(worktree), "add", "-A"], check=True)
    for ex in exclude_paths or []:
        subprocess.run(
            ["git", "-C", str(worktree), "reset", "-q", "HEAD", "--", ex],
            capture_output=True,
            check=False,
        )
    staged = subprocess.run(
        ["git", "-C", str(worktree), "diff", "--cached", "--name-only"],
        capture_output=True,
        text=True,
        check=True,
    )
    if not staged.stdout.strip():
        head = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
        return head.stdout.strip()

    msg = f"feat({task['id']}): {task['title']}"
    subprocess.run(["git", "-C", str(worktree), "commit", "-m", msg], check=True)
    head = subprocess.run(
        ["git", "-C", str(worktree), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    )
    return head.stdout.strip()


def run_task(
    root: Path,
    ledger_path: Path,
    ledger: dict[str, Any],
    task: dict[str, Any],
    args: argparse.Namespace,
) -> bool:
    base_branch = ledger.get("base_branch", "customer/main")
    worktree = resolve_worktree(
        root,
        task["branch"],
        base_branch,
        in_place=args.in_place,
        dry_run=args.dry_run,
    )
    runs_base = Path(args.runs_dir)
    if not runs_base.is_absolute():
        runs_base = root / runs_base

    if args.dry_run:
        prompt = build_prompt(root, task, 1, "")
        print(f"[dry-run] task={task['id']} branch={task['branch']} worktree={worktree} agent={args.agent}")
        print(f"[dry-run] prompt preview ({len(prompt)} chars):")
        print("\n".join(prompt.splitlines()[:20]))
        return True

    max_attempts = int(task.get("max_attempts", 3))
    profile = task.get("verify_profile", "full")
    prev_feedback = ""

    for attempt in range(1, max_attempts + 1):
        attempt_dir = runs_base / task["id"] / f"attempt-{attempt}"
        attempt_dir.mkdir(parents=True, exist_ok=True)
        prompt = build_prompt(worktree, task, attempt, prev_feedback)
        prompt_file = attempt_dir / "prompt.md"
        prompt_file.write_text(prompt, encoding="utf-8")

        print(f"==> [{task['id']}] attempt {attempt}/{max_attempts} in {worktree} (agent={args.agent})")
        rc, agent_out = invoke_agent(
            args.agent,
            args.agent_cmd,
            prompt,
            prompt_file,
            worktree,
            task["id"],
            attempt,
            args.timeout,
            attempt_dir / "agent.log",
        )
        if rc != 0:
            print(f"    agent exited with code {rc}")

        report_path = attempt_dir / "verify.json"
        verify_script = worktree / "scripts/harness/verify.sh"
        v_rc, v_out = run_process(
            [str(verify_script), f"--{profile}", "--report", str(report_path)],
            worktree,
            os.environ.copy(),
            args.timeout,
            attempt_dir / "verify.log",
        )
        if v_rc != 0:
            print(f"    verify.sh --{profile} failed (rc={v_rc})")
            agent_tail = "\n".join(agent_out.splitlines()[-25:])
            prev_feedback = (
                f"Agent exit code: {rc}\n\n"
                + format_verify_feedback(report_path, v_out)
                + (f"\n\n### Last agent output\n```\n{agent_tail}\n```" if agent_tail else "")
            )
            continue

        if args.review:
            rev_ok, rev_out = run_review(
                args.agent,
                args.review_cmd,
                worktree,
                base_branch,
                task,
                attempt_dir,
                args.timeout,
            )
            if not rev_ok:
                print("    reviewer returned FAIL")
                prev_feedback = "### Reviewer Feedback\n```\n" + "\n".join(rev_out.splitlines()[-40:]) + "\n```"
                continue

        commit_sha = None
        if args.auto_commit:
            excludes = []
            for p in (ledger_path, runs_base):
                try:
                    excludes.append(str(p.resolve().relative_to(worktree.resolve())))
                except ValueError:
                    pass
            commit_sha = auto_commit(worktree, task, excludes)

        task["status"] = "done"
        task["attempts"] = attempt
        task["last_run"] = dt.datetime.now(dt.timezone.utc).isoformat()
        task["worktree"] = str(worktree)
        task["commit_sha"] = commit_sha
        task["last_error"] = None
        save_ledger(ledger_path, ledger)
        print(f"<== [{task['id']}] PASSED on attempt {attempt}")
        return True

    task["status"] = "failed"
    task["attempts"] = max_attempts
    task["last_run"] = dt.datetime.now(dt.timezone.utc).isoformat()
    task["worktree"] = str(worktree)
    task["last_error"] = prev_feedback[-2000:] if prev_feedback else "exhausted attempts"
    save_ledger(ledger_path, ledger)
    print(f"<== [{task['id']}] FAILED after {max_attempts} attempts", file=sys.stderr)
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="tokenscope autonomous coding loop runner")
    parser.add_argument("--tasks", default="docs/harness/TASKS.json", help="Path to TASKS.json")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="List tasks and dependency readiness")
    mode.add_argument("--task", metavar="ID", help="Run a specific task ID")
    mode.add_argument("--next", action="store_true", help="Run the next ready pending task")
    mode.add_argument("--all", action="store_true", help="Run all ready pending tasks in order")
    parser.add_argument("--max-tasks", type=int, default=None, help="Max tasks to execute")
    parser.add_argument("--agent", choices=["claude", "codex", "cmd"], default="claude")
    parser.add_argument("--agent-cmd", default=None, help="Command template when --agent=cmd")
    parser.add_argument("--review", action="store_true", help="Run reviewer check after verify passes")
    parser.add_argument("--review-cmd", default=None, help="Optional reviewer command template")
    parser.add_argument("--timeout", type=int, default=900, help="Per-invocation timeout in seconds")
    parser.add_argument("--in-place", action="store_true", help="Run inside current repo instead of creating a worktree")
    parser.add_argument("--auto-commit", action="store_true", help="Commit verified changes on the task branch (never pushes)")
    parser.add_argument("--dry-run", action="store_true", help="Preview prompts and worktree targets without mutating git")
    parser.add_argument("--runs-dir", default=".harness-runs", help="Directory for attempt logs & reports")
    args = parser.parse_args(argv)

    root = repo_root()
    ledger_path = Path(args.tasks)
    if not ledger_path.is_absolute():
        ledger_path = root / ledger_path
    ledger = load_ledger(ledger_path)

    if args.list or not (args.task or args.next or args.all):
        print_tasks(ledger)
        return 0

    tasks = ledger["tasks"]
    by_id = {t["id"]: t for t in tasks}

    if args.task:
        target = by_id.get(args.task)
        if not target:
            print(f"Task '{args.task}' not found", file=sys.stderr)
            return 2
        if not is_ready(target, by_id) and target.get("status") != "pending":
            print(f"Task '{args.task}' has status '{target.get('status')}'", file=sys.stderr)
            return 2
        if not is_ready(target, by_id):
            print(f"Task '{args.task}' has unsatisfied dependencies: {target.get('depends_on')}", file=sys.stderr)
            return 2
        ok = run_task(root, ledger_path, ledger, target, args)
        return 0 if ok else 1

    limit = args.max_tasks if args.max_tasks is not None else (1 if args.next else len(tasks))
    ran = 0
    while ran < limit:
        by_id = {t["id"]: t for t in ledger["tasks"]}
        ready = [t for t in ledger["tasks"] if is_ready(t, by_id)]
        if not ready:
            break
        ok = run_task(root, ledger_path, ledger, ready[0], args)
        ran += 1
        if not ok:
            return 1
        if args.dry_run:
            # Avoid looping forever on unchanged status during dry-run
            break

    if ran == 0:
        print("No ready pending tasks.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
