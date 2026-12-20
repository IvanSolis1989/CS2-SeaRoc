#!/usr/bin/env python3
"""Unit / integration regression tests for git_privacy_guard."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "git_privacy_guard.py"
sys.path.insert(0, str(ROOT / "scripts"))

import git_privacy_guard as gpg  # noqa: E402


class PrivacyGuardTests(unittest.TestCase):
    def test_redact_local_paths_and_username(self) -> None:
        bs = chr(92)
        synthetic_win = "C:" + bs + "Users" + bs + "alice" + bs + "notes.txt"
        synthetic_unix = "/home/" + "alice" + "/notes.txt"
        text = f"see {synthetic_win} and {synthetic_unix}"
        red, hits = gpg.redact_text(text)
        self.assertGreaterEqual(hits, 2)
        self.assertNotIn(synthetic_win, red)
        self.assertNotIn(synthetic_unix, red)
        self.assertIn("<USER_HOME>", red)

    def test_secret_patterns_are_detected_without_rewrite(self) -> None:
        sample = "token=" + "ghp_" + ("A" * 30)
        self.assertIn("github_token", gpg.find_secrets(sample))
        self.assertIn("credential_assignment", gpg.find_secrets(sample))
        key = "-----BEGIN " + "RSA PRIVATE KEY-----"
        self.assertIn("private_key", gpg.find_secrets(key))
        red, _ = gpg.redact_text(sample)
        self.assertEqual(red, sample)

    def _init_repo(self, td: str) -> Path:
        repo = Path(td)
        subprocess.run(["git", "init", "-q"], cwd=td, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=td, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=td, check=True)
        return repo

    def test_pre_commit_auto_redacts_and_restages(self) -> None:
        bs = chr(92)
        synthetic = "path: C:" + bs + "Users" + bs + "alice" + bs + "data.json"
        with tempfile.TemporaryDirectory() as td:
            repo = self._init_repo(td)
            (repo / "note.md").write_text(synthetic + "\n", encoding="utf-8")
            subprocess.run(["git", "add", "note.md"], cwd=td, check=True)
            cp = subprocess.run([sys.executable, str(SCRIPT), "pre-commit"], cwd=td, capture_output=True, text=True)
            self.assertEqual(cp.returncode, 0, cp.stderr)
            self.assertIn("<USER_HOME>", (repo / "note.md").read_text(encoding="utf-8"))
            staged = subprocess.check_output(["git", "show", ":note.md"], cwd=td, text=True, encoding="utf-8")
            self.assertIn("<USER_HOME>", staged)

    def test_pre_commit_preserves_unstaged_changes_before_any_redaction(self) -> None:
        synthetic = "C:" + chr(92) + "Users" + chr(92) + "alice" + chr(92) + "data.txt"
        with tempfile.TemporaryDirectory() as td:
            repo = self._init_repo(td)
            for name in ("a.md", "b.md"):
                (repo / name).write_text(synthetic + "\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.md", "b.md"], cwd=td, check=True)
            (repo / "b.md").write_text(synthetic + "\nlocal edit\n", encoding="utf-8")
            cp = subprocess.run([sys.executable, str(SCRIPT), "pre-commit"], cwd=td, capture_output=True, text=True)
            self.assertEqual(cp.returncode, 1)
            self.assertIn("unstaged", cp.stderr)
            for name in ("a.md", "b.md"):
                staged = subprocess.check_output(["git", "show", ":" + name], cwd=td, text=True, encoding="utf-8")
                self.assertEqual(staged, synthetic + "\n")
            self.assertEqual((repo / "a.md").read_text(encoding="utf-8"), synthetic + "\n")
            self.assertEqual((repo / "b.md").read_text(encoding="utf-8"), synthetic + "\nlocal edit\n")

    def test_pre_commit_allows_unrelated_unstaged_changes(self) -> None:
        synthetic = "C:" + chr(92) + "Users" + chr(92) + "alice" + chr(92) + "data.txt"
        with tempfile.TemporaryDirectory() as td:
            repo = self._init_repo(td)
            (repo / "a.md").write_text(synthetic + "\n", encoding="utf-8")
            (repo / "b.md").write_text("staged\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.md", "b.md"], cwd=td, check=True)
            (repo / "b.md").write_text("local edit\n", encoding="utf-8")
            cp = subprocess.run([sys.executable, str(SCRIPT), "pre-commit"], cwd=td, capture_output=True, text=True)
            self.assertEqual(cp.returncode, 0, cp.stderr)
            self.assertIn("<USER_HOME>", (repo / "a.md").read_text(encoding="utf-8"))
            self.assertEqual((repo / "b.md").read_text(encoding="utf-8"), "local edit\n")
            self.assertEqual(subprocess.check_output(["git", "show", ":b.md"], cwd=td, text=True), "staged\n")
            self.assertIn("<USER_HOME>", subprocess.check_output(["git", "show", ":a.md"], cwd=td, text=True))

    def test_pre_commit_preserves_crlf_and_blocks_invalid_utf8(self) -> None:
        synthetic = b"C:" + bytes([92]) + b"Users" + bytes([92]) + b"alice"
        with tempfile.TemporaryDirectory() as td:
            repo = self._init_repo(td)
            subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=td, check=True)
            file = repo / "note.md"
            file.write_bytes(synthetic + b"\r\nunchanged\r\n")
            subprocess.run(["git", "add", "note.md"], cwd=td, check=True)
            cp = subprocess.run([sys.executable, str(SCRIPT), "pre-commit"], cwd=td, capture_output=True)
            self.assertEqual(cp.returncode, 0, cp.stderr)
            expected = b"<USER_HOME>\r\nunchanged\r\n"
            self.assertEqual(file.read_bytes(), expected)
            self.assertEqual(subprocess.check_output(["git", "show", ":note.md"], cwd=td), expected)
            invalid = synthetic + b"\ninvalid: \xff\n"
            file.write_bytes(invalid)
            subprocess.run(["git", "add", "note.md"], cwd=td, check=True)
            cp = subprocess.run([sys.executable, str(SCRIPT), "pre-commit"], cwd=td, capture_output=True)
            self.assertEqual(cp.returncode, 1)
            self.assertEqual(file.read_bytes(), invalid)
            self.assertEqual(subprocess.check_output(["git", "show", ":note.md"], cwd=td), invalid)

    @unittest.skipIf(os.name == "nt", "POSIX executable mode")
    def test_pre_commit_blocks_unstaged_mode_change(self) -> None:
        synthetic = "C:" + chr(92) + "Users" + chr(92) + "alice"
        with tempfile.TemporaryDirectory() as td:
            repo = self._init_repo(td)
            subprocess.run(["git", "config", "core.filemode", "true"], cwd=td, check=True)
            file = repo / "note.md"
            file.write_text(synthetic, encoding="utf-8")
            file.chmod(0o644)
            subprocess.run(["git", "add", "note.md"], cwd=td, check=True)
            file.chmod(0o755)
            cp = subprocess.run([sys.executable, str(SCRIPT), "pre-commit"], cwd=td, capture_output=True)
            self.assertEqual(cp.returncode, 1)
            self.assertEqual(file.read_text(encoding="utf-8"), synthetic)
            self.assertEqual(subprocess.check_output(["git", "show", ":note.md"], cwd=td).decode(), synthetic)

    def test_enumeration_failure_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(gpg.cmd_pre_commit(Path(td)), 1)

    def test_pre_commit_blocks_secret_and_pre_push_blocks_history_leak(self) -> None:
        bs = chr(92)
        secret = "ghp_" + ("B" * 30)
        with tempfile.TemporaryDirectory() as td:
            repo = self._init_repo(td)
            (repo / "bad.txt").write_text("token=" + secret + "\n", encoding="utf-8")
            subprocess.run(["git", "add", "bad.txt"], cwd=td, check=True)
            cp = subprocess.run([sys.executable, str(SCRIPT), "pre-commit"], cwd=td, capture_output=True, text=True)
            self.assertEqual(cp.returncode, 1)
            self.assertNotIn(secret, cp.stdout)
            self.assertNotIn(secret, cp.stderr)
            # force a leaky commit to exercise pre-push history scan
            synthetic = "C:" + bs + "Users" + bs + "alice" + bs + "leak.txt"
            (repo / "bad.txt").write_text(synthetic + "\n", encoding="utf-8")
            subprocess.run(["git", "add", "bad.txt"], cwd=td, check=True)
            subprocess.run(["git", "commit", "--no-verify", "-q", "-m", "leak"], cwd=td, check=True)
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=td, text=True).strip()
            hook_input = f"refs/heads/main {head} refs/heads/main {'0' * 40}\n"
            pp = subprocess.run([sys.executable, str(SCRIPT), "pre-push"], cwd=td, input=hook_input, capture_output=True, text=True)
            self.assertEqual(pp.returncode, 1)
            self.assertIn("BLOCKED push", pp.stderr)


if __name__ == "__main__":
    unittest.main()
