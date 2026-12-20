"""Regression checks for independent economy-mode and unlock evidence."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import detect_game_mode  # noqa: E402


class ModeManualEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name) / "profile.json"
        self.identity = {"save_id": "mode-save", "run_id": "mode-run", "synthetic": False}

    def detect(self, state: dict, *, revision: str = "1", **kwargs) -> dict:
        return detect_game_mode.detect(
            state, profile_path=self.profile, revision=revision, **self.identity, **kwargs,
        )

    def test_economy_confirmation_without_unlock_evidence_persists_null(self) -> None:
        confirmed = self.detect({}, confirm="finite", save=True)
        self.assertEqual(confirmed["status"], "MANUAL_CONFIRMED")
        self.assertIsNone(confirmed["unlock_all"])
        self.assertTrue(confirmed["manual_check_hint"])
        self.assertFalse(confirmed["needs_user_confirmation"])
        saved = json.loads(self.profile.read_text(encoding="utf-8"))
        self.assertIsNone(saved["profiles"]["mode-save"]["unlock_all"])

        reused = self.detect({}, revision="2")
        self.assertEqual(reused["status"], "PROFILE_CONFIRMED")
        self.assertIsNone(reused["unlock_all"])

    def test_api_mode_preserves_known_unlock_and_only_reports_explicit_values(self) -> None:
        unknown = self.detect({"unlimited_money": True, "unlock_all": 2})
        self.assertEqual(unknown["status"], "SOURCE_DIRECT")
        self.assertIsNone(unknown["unlock_all"])

        self.detect({}, confirm="finite", unlock_all=True, save=True)
        updated = self.detect({"unlimited_money": True}, revision="2", save=True)
        self.assertIs(updated["unlock_all"], True)
        self.assertIs(self.detect({}, revision="3")["unlock_all"], True)

        explicit_off = self.detect({"unlock_all": False}, revision="3")
        self.assertIs(explicit_off["unlock_all"], False)
        confirmed_off = self.detect({}, confirm="finite", unlock_all=False, revision="3", save=True)
        self.assertIs(confirmed_off["unlock_all"], False)
        self.assertIs(self.detect({}, revision="4")["unlock_all"], False)

    def test_pending_cli_confirmation_carries_live_identity(self) -> None:
        run = subprocess.run(
            [sys.executable, str(SCRIPTS / "detect_game_mode.py"), "--input", "-",
             "--profile", str(self.profile), "--save-id", "mode-save", "--run-id", "mode-run",
             "--revision", "5", "--synthetic", "false"],
            input="{}", capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(run.returncode, 2, run.stderr)
        command = json.loads(run.stdout)["next_command"]
        self.assertIn("--revision '5'", command)
        self.assertIn("--synthetic false", command)
        self.assertIn(str(self.profile), command)
