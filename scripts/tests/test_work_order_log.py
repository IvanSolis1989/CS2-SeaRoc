"""Exercise the work-order ledger command against disposable file pairs."""
from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _common import parse_city_log_residential_added  # noqa: E402
import work_order_log as ledger  # noqa: E402


class WorkOrderLogTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.logs = self.base / "logs"
        self.logs.mkdir()
        self.city = self.logs / "city-log.md"
        self.state = self.logs / "work-order-state.json"
        self.result_file = self.base / "result.json"
        self.wo_id = "WO-17"
        self.identity = {"save_id": "save-a", "run_id": "run-a", "synthetic": False, "revision": 3}
        order = {**self.identity, "status": "paused", "approval": "plans/fix.approval.json",
                 "steps": [{"id": "road-1", "status": "ok", "retry_count": 0}], "note": "原施工记录"}
        self.old_state = {"schema_version": 2, "city": None, "save_id": None, "run_id": None, "synthetic": None,
                          "identity": {"city": None, "save_id": None, "run_id": None, "synthetic": None},
                          "active_wo": None, "max_retries": 2, "pause_lock": True,
                          "orders": {self.wo_id: order, "WO-other": {"status": "failed", "future": [1, 2]}},
                          "custom": {"keep": "原有扩展"}}
        self._json(self.state, self.old_state)
        self.profile = self.logs / "save-profile.json"
        self._json(self.profile, {"profiles": {"save-a": {"city": "特拉普", "save_id": "save-a",
                                                         "synthetic": False, "economy_mode": "unlimited"}}})
        self.old_city = ("# 城市施工台账\r\n" + ledger.HEADER + "\r\n" + ledger.DIVIDER
                         + "\r\n| 2026-12-25 | 历史行 | · | · | · | WO-170 | · | · | residential_added=2 |"
                         + "\r\n\r\n## 一段既有回执\r\n- 保留原文").encode("utf-8")
        self.city.write_bytes(self.old_city)
        self.result = {"status": "done", "location": "(100, 200)", "action": "重开路口 | 完成",
                       "basis": "验收记录 17", "kpi": "排队 18→4", "risk": "再观察一个周期",
                       "residential_added": 12}
        self._json(self.result_file, self.result)

    def _json(self, path: Path, data: dict) -> None:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _run(self, *args: str, apply: bool = False, confirm: bool = True, wo_id: str | None = None) -> tuple[int, dict]:
        command = ["--logs-dir", str(self.logs), "--wo-id", wo_id or self.wo_id, "--result", str(self.result_file)]
        if apply:
            command.append("--execute")
            if confirm:
                command.append("--confirm-live")
        output = io.StringIO()
        with redirect_stdout(output):
            code = ledger.main([*command, *args])
        return code, json.loads(output.getvalue())

    def _files(self) -> dict[Path, bytes]:
        return {path: path.read_bytes() for path in self.logs.rglob("*") if path.is_file()}

    def _expect(self, expected: str, *args: str, **options) -> dict:
        code, payload = self._run(*args, **options)
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["status"], expected)
        return payload

    def test_preflight_uses_existing_identity_without_writes(self) -> None:
        files = self._files()
        out = self._expect("READY")
        self.assertEqual(out["run_id"], "run-a")
        self.assertEqual(out["result"]["city"], "特拉普")
        self.assertEqual(self._files(), files)

    def test_records_and_verifies_both_without_replacing_existing_fields(self) -> None:
        out = self._expect("RECORDED", apply=True)
        written = json.loads(self.state.read_bytes())
        self.assertEqual(written["orders"][self.wo_id].pop("completions"), [out["result"]])
        self.assertEqual(written, self.old_state)
        self.assertEqual(out["result"]["residential_added"], 12)
        content = self.city.read_bytes()
        self.assertTrue(content.startswith(self.old_city))
        self.assertIn((out["city_log_row"] + "\r\n").encode("utf-8"), content)
        self.assertIn(b"&#124;", content)
        self.assertEqual(content.count(ledger._marker(self.wo_id, self.identity).encode()), 1)
        self.assertEqual(parse_city_log_residential_added(self.city)["entries"], [2, 12])
        files = self._files()
        self._expect("ALREADY_RECORDED", apply=True)
        self._expect("ALREADY_RECORDED")
        self.assertEqual(self._files(), files)

    def test_new_order_reads_compiled_identity_without_copying_approval(self) -> None:
        compiled = self.logs / "work-orders" / "plan-a-p2.json"
        compiled.parent.mkdir()
        self._json(compiled, {**self.identity, "wo_id": "plan-a-p2", "city_name": "特拉普",
                              "approval": "plans/a.approval.json", "steps": [{"state": "pending"}]})
        source = compiled.read_bytes()
        self._expect("RECORDED", apply=True, wo_id="plan-a-p2")
        added = json.loads(self.state.read_bytes())["orders"]["plan-a-p2"]
        self.assertEqual(added["status"], "done")
        self.assertNotIn("approval", added)
        self.assertNotIn("steps", added)
        self.assertEqual(compiled.read_bytes(), source)

    def test_strict_household_units_without_writes(self) -> None:
        for value in ("12", "2 ha", "2公顷", True, False, -1, 1.0, 1.5, None):
            with self.subTest(value=value):
                self._json(self.result_file, {**self.result, "residential_added": value})
                files = self._files()
                code, payload = self._run(apply=True)
                self.assertEqual(code, 2)
                self.assertEqual(payload["status"], "INVALID_RESIDENTIAL_ADDED")
                self.assertEqual(self._files(), files)
        self._json(self.result_file, {**self.result, "residential_added": 0, "action": "划区 2 ha"})
        self.assertIn("residential_added=0 户", self._expect("RECORDED", apply=True)["city_log_row"])

    def test_user_result_cannot_inject_approval_lines_or_household_markers(self) -> None:
        for fields, code_name in (({"approval": "invented"}, "INVALID_RESULT"),
                                  ({"basis": "原值\n额外行"}, "INVALID_FIELD"),
                                  ({"risk": "residential_added=999"}, "INVALID_FIELD")):
            with self.subTest(fields=fields):
                self._json(self.result_file, {**self.result, **fields})
                code, out = self._run(apply=True)
                self.assertEqual((code, out["status"]), (2, code_name))
                self.assertEqual(self.city.read_bytes(), self.old_city)

    def test_execution_requires_formal_confirmation_and_nonconflicting_identity(self) -> None:
        files = self._files()
        code, out = self._run(apply=True, confirm=False)
        self.assertEqual((code, out["status"]), (2, "LIVE_CONFIRMATION_REQUIRED"))
        failures = [(("--save-id", "wrong"), "IDENTITY_MISMATCH"),
                    (("--revision", "5"), "IDENTITY_MISMATCH"), (("--city", "另一城市"), "PROFILE_MISMATCH")]
        for args, expected in failures:
            with self.subTest(expected=expected, args=args):
                code, out = self._run(*args)
                self.assertEqual((code, out["status"]), (2, expected))
        self.assertEqual(self._files(), files)

    def test_compiled_or_explicit_identity_and_known_profile_required(self) -> None:
        code, out = self._run(wo_id="new")
        self.assertEqual((code, out["status"]), (2, "IDENTITY_REQUIRED"))
        self._expect("READY", "--save-id", "save-a", "--run-id", "run-a", "--revision", "3", wo_id="new")
        self.profile.unlink()
        code, out = self._run()
        self.assertEqual((code, out["status"]), (2, "PROFILE_REQUIRED"))
        self._json(self.profile, {"profiles": {"save-a": {"city": "特拉普", "save_id": "save-a", "synthetic": False}}})
        code, out = self._run("--mode", "unlimited")
        self.assertEqual((code, out["status"]), (2, "PROFILE_REQUIRED"))

    def test_second_save_failure_resumes_once_from_json(self) -> None:
        with patch.object(ledger, "_append_city", side_effect=OSError("simulated second save failure")):
            code, out = self._run(apply=True)
        self.assertEqual((code, out["status"]), (2, "RECOVERY_REQUIRED"))
        self.assertEqual(self.city.read_bytes(), self.old_city)
        files = self._files()
        self._expect("READY_TO_RECOVER")
        self.assertEqual(self._files(), files)
        city_today = self.city.read_bytes() + "\r\n- 另一工单的回执\r\n".encode("utf-8")
        self.city.write_bytes(city_today)
        self._expect("RECOVERED", apply=True)
        self.assertEqual(self.state.read_bytes(), files[self.state])
        self.assertTrue(self.city.read_bytes().startswith(city_today))
        self.assertEqual(parse_city_log_residential_added(self.city)["entries"], [2, 12])
        self._expect("ALREADY_RECORDED", apply=True)

    def test_retains_old_result_if_retry_disagrees(self) -> None:
        self._expect("RECORDED", apply=True)
        self._json(self.result_file, {**self.result, "residential_added": 13})
        files = self._files()
        code, out = self._run(apply=True)
        self.assertEqual((code, out["status"]), (2, "RESULT_CONFLICT"))
        self.assertEqual(self._files(), files)

    def test_formal_game_lock_and_ledger_writer_contention(self) -> None:
        lock = self.logs / "work-order.lock"
        lock.write_text("", encoding="utf-8")
        code, out = self._run(apply=True)
        self.assertEqual((code, out["status"]), (2, "WORK_ORDER_LOCKED"))
        lock.unlink()
        with ledger._writer(self.logs / "work-order-log.running.log"):
            files = (self.city.read_bytes(), self.state.read_bytes())
            code, out = self._run(apply=True)
            self.assertEqual((code, out["status"]), (2, "LEDGER_BUSY"))
            self.assertEqual((self.city.read_bytes(), self.state.read_bytes()), files)
        self._expect("RECORDED", apply=True)

    def test_legacy_entries_and_changed_marked_rows_prevent_double_count(self) -> None:
        legacy = self._legacy_row(3)
        self.city.write_bytes(self.old_city + legacy)
        code, out = self._run()
        self.assertEqual((code, out["status"]), (2, "LEGACY_ORDER_LOGGED"))
        self.city.write_bytes(self.old_city)
        self._expect("RECORDED", apply=True)
        self.city.write_bytes(self.city.read_bytes().replace(b"residential_added=12", b"residential_added=21"))
        code, out = self._run()
        self.assertEqual((code, out["status"]), (2, "LEDGER_CONFLICT"))

    def _legacy_row(self, revision: int, basis: str = "原批准；工单 WO-17；基准档 X", run: str = "run-a") -> bytes:
        return (f"\n| 2026-12-26 | 特拉普/unlimited | save-a / {run} / r{revision} (synthetic=false) "
                f"| 某片区 | 已建道路 | {basis} | · | · | residential_added=12 |\n").encode("utf-8")

    def test_owned_legacy_section_without_run_requires_reconciliation_only_for_its_revision(self) -> None:
        section = "\n## 2026-12-26 · WO-17（零散工单；unlimited）\n- r3（22:05）：residential_added=0。\n"
        self.city.write_bytes(self.old_city + section.encode("utf-8"))
        code, out = self._run()
        self.assertEqual((code, out["status"]), (2, "LEGACY_ORDER_UNBOUND"))
        self.city.write_bytes(self.old_city + section.replace("- r3", "- r2").encode("utf-8"))
        self._expect("READY")

    def test_same_order_new_revision_and_run_keep_history_and_exact_legacy_scope(self) -> None:
        compiled = self.logs / "work-orders" / f"{self.wo_id}.json"
        compiled.parent.mkdir()
        self.city.write_bytes(self.old_city + self._legacy_row(2) + self._legacy_row(3, "参照工单 WO-17")
                              + self._legacy_row(3, run="another-run"))
        self._expect("RECORDED", apply=True)
        self._expect("ALREADY_RECORDED", apply=True)
        self._json(compiled, {**self.identity, "wo_id": self.wo_id, "revision": 4})
        self._expect("RECORDED", apply=True)
        self._expect("ALREADY_RECORDED", apply=True)
        self._json(compiled, {**self.identity, "wo_id": self.wo_id, "revision": 4, "run_id": "run-b"})
        self._expect("RECORDED", apply=True)
        self._expect("ALREADY_RECORDED", apply=True)
        older = self._expect("ALREADY_RECORDED", "--revision", "3", "--run-id", "run-a")
        self.assertEqual(older["revision"], 3)
        data = json.loads(self.state.read_bytes())
        history = data["orders"][self.wo_id].pop("completions")
        self.assertEqual([(entry["revision"], entry["run_id"]) for entry in history],
                         [(3, "run-a"), (4, "run-a"), (4, "run-b")])
        self.assertEqual(data, self.old_state)
        self.assertEqual(self.city.read_bytes().count(ledger.MARKER.encode()), 3)

    def test_interrupted_revision_is_recovered_even_after_the_order_is_recompiled(self) -> None:
        with patch.object(ledger, "_append_city", side_effect=OSError("simulated interruption")):
            code, out = self._run(apply=True)
        self.assertEqual((code, out["status"]), (2, "RECOVERY_REQUIRED"))
        compiled = self.logs / "work-orders" / f"{self.wo_id}.json"
        compiled.parent.mkdir()
        self._json(compiled, {**self.identity, "wo_id": self.wo_id, "revision": 4})
        self.assertEqual(self._expect("RECOVERED", apply=True)["revision"], 3)
        self.assertEqual(self._expect("RECORDED", apply=True)["revision"], 4)

    def test_uncoordinated_append_between_check_and_write_is_preserved(self) -> None:
        render = ledger._city_appendix
        note = "\r\n- 另一个程序新增的原始回执\r\n".encode("utf-8")

        def intervene(old: bytes | None, row: str) -> bytes:
            with self.city.open("ab") as handle:
                handle.write(note)
            return render(old, row)

        with patch.object(ledger, "_city_appendix", side_effect=intervene):
            self._expect("RECORDED", apply=True)
        self.assertTrue(self.city.read_bytes().startswith(self.old_city + note))

    def test_demo_uses_separate_files_and_accepts_existing_legacy_table(self) -> None:
        demo = self.logs / "demo"
        demo.mkdir()
        state, city = demo / self.state.name, demo / self.city.name
        self._json(state, {"schema_version": 1, "active_wo": None, "orders": {}})
        old_demo = "# 演示\n| 时间 | 城市/模式 | 住宅新增 |\n|---|---|---|\n| 昨天 | 新港/finite | 0 |\n".encode("utf-8")
        city.write_bytes(old_demo)
        files = {path: path.read_bytes() for path in self.logs.iterdir() if path.is_file()}
        demo_args = ("--synthetic", "true", "--city", "新港", "--mode", "finite", "--save-id", "demo-a",
                     "--run-id", "demo-run", "--revision", "1")
        self._expect("RECORDED", *demo_args, apply=True, confirm=False)
        self.assertEqual({path: path.read_bytes() for path in files}, files)
        self.assertTrue(city.read_bytes().startswith(old_demo))
        self.assertIn(b"synthetic=true", city.read_bytes())
        self.assertTrue(json.loads(state.read_bytes())["orders"][self.wo_id]["synthetic"])
        code, out = self._run("--logs-dir", str(demo))
        self.assertEqual((code, out["status"]), (2, "WRONG_NAMESPACE"))


if __name__ == "__main__":
    unittest.main()
