#!/usr/bin/env python3
"""Unit and integration tests for tokenscope's agent harness scripts & hooks."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/harness"))
sys.path.insert(0, str(ROOT / ".claude/hooks"))

import pre_tool_guard  # noqa: E402
import privacy_guard  # noqa: E402
import revert_check  # noqa: E402
import run_loop  # noqa: E402
import zone_guard  # noqa: E402


class PrivacyGuardTests(unittest.TestCase):
    def test_repo_passes(self) -> None:
        self.assertEqual(privacy_guard.main(["--repo", "--root", str(ROOT)]), 0)

    def test_detects_real_email_home_path_and_secret_in_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fx = root / "tests/fixtures/sample"
            fx.mkdir(parents=True)
            bad = fx / "leak.json"
            fake_secret = "sk-" + "ant-api03-ABCDEFGH1234567890"
            bad.write_text(
                json.dumps(
                    {
                        "email": "alice@gmail.com",
                        "cwd": "/home/alice/project",
                        "key": fake_secret,
                    }
                ),
                encoding="utf-8",
            )
            violations = privacy_guard.check_file(root, "tests/fixtures/sample/leak.json")
            joined = "\n".join(violations)
            self.assertIn("non-synthetic email domain", joined)
            self.assertIn("non-synthetic home path", joined)
            self.assertIn("Anthropic API key", joined)

    def test_allows_synthetic_fixture_and_pi_auth_negative_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pi_auth = root / "tests/fixtures/pi/auth.json"
            pi_auth.parent.mkdir(parents=True)
            pi_auth.write_text('{"anthropic":{"type":"oauth","access":"SECRET"}}', encoding="utf-8")
            self.assertEqual(privacy_guard.check_file(root, "tests/fixtures/pi/auth.json"), [])

            good = root / "tests/fixtures/sample/ok.jsonl"
            good.parent.mkdir(parents=True, exist_ok=True)
            good.write_text('{"cwd":"/home/u/proj","email":"me@example.com"}\n', encoding="utf-8")
            self.assertEqual(privacy_guard.check_file(root, "tests/fixtures/sample/ok.jsonl"), [])


class PreToolGuardTests(unittest.TestCase):
    def test_blocks_credential_reads_outside_fixtures(self) -> None:
        ok, _ = pre_tool_guard.evaluate(
            {"tool_name": "Read", "tool_input": {"file_path": "/home/u/.codex/auth.json"}}
        )
        self.assertFalse(ok)

        ok_fx, _ = pre_tool_guard.evaluate(
            {
                "tool_name": "Read",
                "tool_input": {"file_path": str(ROOT / "tests/fixtures/pi/auth.json")},
            }
        )
        self.assertTrue(ok_fx)

    def test_blocks_unsafe_git_push_and_gh_pr(self) -> None:
        for bad_cmd in [
            "git push origin feat/x",
            "git push customer main",
            "git push --force customer feat/x",
            "gh pr create --title test --body test",
            "cat ~/.codex/auth.json",
        ]:
            ok, _ = pre_tool_guard.evaluate({"tool_name": "Bash", "tool_input": {"command": bad_cmd}})
            self.assertFalse(ok, f"expected block for: {bad_cmd}")

        for good_cmd in [
            "git push customer feat/agent-harness",
            "gh pr create -R Cuong102904/tokenscope --base main --head feat/x",
            "cargo test --all-targets",
        ]:
            ok, reason = pre_tool_guard.evaluate({"tool_name": "Bash", "tool_input": {"command": good_cmd}})
            self.assertTrue(ok, f"expected allow for {good_cmd}, got {reason}")


class GitPrePushHookTests(unittest.TestCase):
    def test_pre_push_blocks_origin_and_main_allows_customer_feature(self) -> None:
        hook = ROOT / ".githooks/pre-push"
        base_env = os.environ.copy()

        def run_hook(remote: str, url: str, ref_line: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["sh", str(hook), remote, url],
                input=ref_line,
                text=True,
                capture_output=True,
                env=base_env,
                check=False,
            )

        self.assertNotEqual(
            run_hook("origin", "git@github.com:theinfitech/tohaku.git", "refs/heads/feat/x 111 refs/heads/feat/x 000\n").returncode,
            0,
        )
        self.assertNotEqual(
            run_hook("customer", "git@github-person:Cuong102904/tokenscope.git", "refs/heads/main 111 refs/heads/main 000\n").returncode,
            0,
        )
        self.assertEqual(
            run_hook("customer", "git@github-person:Cuong102904/tokenscope.git", "refs/heads/feat/x 111 refs/heads/feat/x 000\n").returncode,
            0,
        )


class AutonomousLoopTests(unittest.TestCase):
    def _init_temp_repo(self, root: Path) -> None:
        subprocess.run(["git", "init", "-b", "feat/test-loop"], cwd=root, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test Bot"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.email", "bot@example.com"], cwd=root, check=True)

        (root / "AGENTS.md").write_text("# Test Agents\n", encoding="utf-8")
        verify_dir = root / "scripts/harness"
        verify_dir.mkdir(parents=True)
        shutil.copy2(ROOT / "scripts/harness/run_loop.py", verify_dir / "run_loop.py")

        verify_sh = verify_dir / "verify.sh"
        verify_sh.write_text(
            """#!/usr/bin/env python3
import json, sys
from pathlib import Path
args = sys.argv[1:]
report = args[args.index("--report") + 1] if "--report" in args else None
ok = Path("target.txt").is_file() and Path("target.txt").read_text().strip() == "GOOD"
if report:
    Path(report).write_text(json.dumps({
        "ok": ok,
        "steps": [{"name": "check", "status": "passed" if ok else "failed", "duration_ms": 1, "output_tail": "expected target.txt == GOOD"}]
    }))
if not ok:
    print("target.txt missing or invalid", file=sys.stderr)
    sys.exit(1)
print("verify ok")
""",
            encoding="utf-8",
        )
        verify_sh.chmod(verify_sh.stat().st_mode | stat.S_IEXEC)

        ledger = {
            "schema_version": 1,
            "base_branch": "feat/test-loop",
            "tasks": [
                {
                    "id": "T1",
                    "title": "Produce GOOD target",
                    "status": "pending",
                    "branch": "feat/t1",
                    "depends_on": [],
                    "verify_profile": "fast",
                    "max_attempts": 2,
                    "spec": "Write GOOD to target.txt",
                    "acceptance_criteria": ["target.txt == GOOD"],
                },
                {
                    "id": "T2",
                    "title": "Follow-up task",
                    "status": "pending",
                    "branch": "feat/t2",
                    "depends_on": ["T1"],
                    "verify_profile": "fast",
                    "max_attempts": 1,
                    "spec": "Only runs after T1",
                    "acceptance_criteria": ["done"],
                },
            ],
        }
        docs_dir = root / "docs/harness"
        docs_dir.mkdir(parents=True)
        (docs_dir / "TASKS.json").write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=root, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)

    def test_retry_and_dependency_gating(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._init_temp_repo(repo)

            # T2 must be blocked by dependency on T1
            old_cwd = Path.cwd()
            try:
                os.chdir(repo)
                rc_blocked = run_loop.main(["--task", "T2", "--in-place", "--agent", "cmd", "--agent-cmd", "true"])
                self.assertEqual(rc_blocked, 2)

                # Attempt 1 writes BAD (verify fails), attempt 2 reads feedback and writes GOOD
                agent_script = (
                    "python3 -c 'import pathlib, sys; "
                    "p = pathlib.Path(sys.argv[1]).read_text(); "
                    "pathlib.Path(\"target.txt\").write_text(\"GOOD\\n\" if \"Previous Attempt Failure Feedback\" in p else \"BAD\\n\")' "
                    "{prompt_file}"
                )
                rc = run_loop.main(
                    [
                        "--next",
                        "--in-place",
                        "--agent",
                        "cmd",
                        "--agent-cmd",
                        agent_script,
                        "--auto-commit",
                    ]
                )
                self.assertEqual(rc, 0)
            finally:
                os.chdir(old_cwd)

            updated = json.loads((repo / "docs/harness/TASKS.json").read_text(encoding="utf-8"))
            t1 = updated["tasks"][0]
            self.assertEqual(t1["status"], "done")
            self.assertEqual(t1["attempts"], 2)
            self.assertIsNotNone(t1["commit_sha"])

    def test_exhausting_attempts_marks_failed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            self._init_temp_repo(repo)
            old_cwd = Path.cwd()
            try:
                os.chdir(repo)
                rc = run_loop.main(
                    [
                        "--task",
                        "T1",
                        "--in-place",
                        "--agent",
                        "cmd",
                        "--agent-cmd",
                        "echo BAD > target.txt",
                    ]
                )
                self.assertEqual(rc, 1)
            finally:
                os.chdir(old_cwd)

            updated = json.loads((repo / "docs/harness/TASKS.json").read_text(encoding="utf-8"))
            self.assertEqual(updated["tasks"][0]["status"], "failed")
            self.assertEqual(updated["tasks"][0]["attempts"], 2)


class OriginPushGuardTests(unittest.TestCase):
    def verdict(self, cmd: str) -> bool:
        ok, _ = pre_tool_guard.evaluate({"tool_name": "Bash", "tool_input": {"command": cmd}})
        return ok

    def test_origin_push_allowed_only_for_claude_branches(self) -> None:
        for good in (
            "git push -u origin claude/lucid-wright-oa8bd4",
            "git push origin claude/topic-1",
            "git push origin HEAD:refs/heads/claude/topic-1",
        ):
            self.assertTrue(self.verdict(good), good)
        for bad in (
            "git push origin main",
            "git push -u origin feat/x",
            "git push origin claude/x main",
            "git push --force origin claude/x",
            "git push origin claude/x && git push origin main",
            "git push origin claude/x; git push origin main",
            "git push origin HEAD:main",
        ):
            self.assertFalse(self.verdict(bad), bad)


class ReviewPlanHookTests(unittest.TestCase):
    HOOK = ROOT / ".claude/hooks/review-plan.sh"

    def run_hook(self, path: str, env_extra: dict | None = None) -> str:
        env = {**os.environ, **(env_extra or {})}
        proc = subprocess.run(
            ["sh", str(self.HOOK)],
            input=json.dumps({"tool_name": "Write", "tool_input": {"file_path": path}}),
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def test_blocks_for_new_spec_and_plan(self) -> None:
        for path in ("/r/docs/superpowers/specs/x.md", "docs/superpowers/plans/y.md"):
            out = json.loads(self.run_hook(path))
            self.assertEqual(out["decision"], "block")
            self.assertIn("plan-critic", out["reason"])

    def test_ignores_other_files_and_honours_skip(self) -> None:
        self.assertEqual(self.run_hook("/r/src/main.rs"), "")
        self.assertEqual(self.run_hook("/r/docs/harness/README.md"), "")
        self.assertEqual(
            self.run_hook("docs/superpowers/specs/x.md", {"TOKENSCOPE_SKIP_PLAN_REVIEW": "1"}), ""
        )

    def test_settings_register_hook_and_agent_exists(self) -> None:
        settings = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))
        cmds = [
            h["command"]
            for m in settings["hooks"]["PostToolUse"]
            for h in m["hooks"]
        ]
        self.assertTrue(any("review-plan.sh" in c for c in cmds))
        agent = (ROOT / ".claude/agents/plan-critic.md").read_text(encoding="utf-8")
        self.assertIn("tools: Read, Grep, Glob, WebFetch, WebSearch", agent)
        self.assertNotIn("Edit", agent.split("---")[1])


def _diff(path: str, *lines: str) -> str:
    body = "\n".join(lines)
    return f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n{body}\n"


class ZoneGuardTests(unittest.TestCase):
    def test_schema_change_in_db_rs_is_a_zone(self) -> None:
        d = _diff("src/db.rs", "+CREATE TABLE IF NOT EXISTS x(a INTEGER);")
        self.assertEqual(zone_guard.touched_zones(d), {"schema"})

    def test_ordinary_db_rs_edit_is_not_a_zone(self) -> None:
        d = _diff("src/db.rs", "+    let n = 1;")
        self.assertEqual(zone_guard.touched_zones(d), set())

    def test_workflow_cargo_version_and_safety(self) -> None:
        d = (
            _diff(".github/workflows/ci.yml", "+run: x")
            + _diff("Cargo.toml", '-version = "0.2.0"', '+version = "0.2.1"')
            + _diff("src/safety.rs", "+// x")
        )
        self.assertEqual(zone_guard.touched_zones(d), {"ci", "release", "credentials"})

    def test_cargo_dependency_edit_is_not_a_release(self) -> None:
        d = _diff("Cargo.toml", '-serde = { version = "1" }', '+serde = { version = "2" }')
        self.assertEqual(zone_guard.touched_zones(d), set())

    def test_approval_from_trailer_or_env(self) -> None:
        msg = "feat: x\n\nOwner-Approved: schema, ci\n"
        self.assertEqual(zone_guard.approved(msg, ""), {"schema", "ci"})
        self.assertEqual(zone_guard.approved("feat: x", "release"), {"release"})
        self.assertEqual(zone_guard.approved("Owner-Approved is not a trailer here", ""), set())


class RevertCheckTests(unittest.TestCase):
    def test_pick_finds_integration_tests_and_product_changes(self) -> None:
        tests, product = revert_check.pick(["tests/limits.rs", "tests/common/mod.rs", "src/x.rs"])
        self.assertEqual(tests, ["limits"])
        self.assertTrue(product)

    def test_docs_only_change_has_no_product(self) -> None:
        self.assertEqual(revert_check.pick(["README.md", "tests/a.rs"]), (["a"], False))


if __name__ == "__main__":
    unittest.main()
