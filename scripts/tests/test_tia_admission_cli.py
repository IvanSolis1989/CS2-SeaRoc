"""Offline checks for the work-order TIA CLI and its machine-readable receipt."""
from __future__ import annotations

import copy
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "audit_city_systems.py"
sys.path.insert(0, str(SCRIPT.parent))
from audit_city_systems import evaluate_tia_admission  # noqa: E402

IDENTITY = {"save_id": "sample-save", "run_id": "sample-run", "synthetic": True, "revision": 2}
IDS = {"wo_id": "sample-wo", "proposal_id": "sample-proposal"}


def proposal() -> dict:
    return {
        **IDENTITY,
        **IDS,
        "proposal_types": ["high_density_housing", "hub"],
        "affected_intersection_ids": ["north", "south"],
        "observations": [
            {"intersection_id": "north", "v_c": 0.66, "confirmed": True,
             "source": "game_road_panel", "evidence_ref": "example/north-panel"},
            {"intersection_id": "south", "v_c": 0.85, "confirmed": True,
             "source": "game_road_panel", "evidence_ref": "example/south-panel"},
        ],
        "housing": {"blocks": 2, "population": 5000, "population_increment": 750,
                    "population_evidence_ref": "example/city-overview"},
    }


class TiaAdmissionCliTests(unittest.TestCase):
    def run_cli(self, data: dict, *, input_file: bool = False, raw_input: str | None = None
                ) -> tuple[int, dict]:
        command = [sys.executable, str(SCRIPT), "--tia-only", "--save-id", IDENTITY["save_id"],
                   "--run-id", IDENTITY["run_id"], "--synthetic", "true", "--revision", "2",
                   "--wo-id", IDS["wo_id"], "--proposal-id", IDS["proposal_id"]]
        encoded = json.dumps(data) if raw_input is None else raw_input
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            if input_file:
                input_path = root / "proposal.json"
                output_path = root / "receipt.json"
                input_path.write_text(encoded, encoding="utf-8")
                command.extend(("--input", str(input_path), "--out", str(output_path)))
            completed = subprocess.run(command, input=None if input_file else encoded,
                                       text=True, encoding="utf-8", capture_output=True,
                                       check=False, timeout=15)
            self.assertEqual(completed.stderr, "")
            text = output_path.read_text(encoding="utf-8") if input_file else completed.stdout
            return completed.returncode, json.loads(text)

    def assert_denied(self, data: dict, code: str) -> None:
        exit_code, receipt = self.run_cli(data)
        self.assertEqual(exit_code, 2)
        self.assertEqual(receipt["admission"], "DENY")
        self.assertIn(code, {violation["code"] for violation in receipt["violations"]})

    def test_confirmed_high_density_at_limits_persists_receipt(self) -> None:
        exit_code, receipt = self.run_cli(proposal(), input_file=True)
        self.assertEqual(exit_code, 0)
        self.assertEqual(receipt["admission"], "ALLOW")
        self.assertTrue(receipt["applicable"])
        self.assertEqual(receipt["identity"], IDENTITY)
        self.assertEqual({key: receipt[key] for key in IDS}, IDS)
        self.assertEqual(receipt["worst_intersection_id"], "south")
        self.assertEqual(receipt["v_c"], 0.85)
        self.assertEqual(receipt["observations"], proposal()["observations"])
        self.assertEqual(receipt["housing"], proposal()["housing"])
        self.assertEqual(receipt["warnings"][0]["code"], "TIA_POPULATION_INCREMENT_ABOVE_10PCT")

    def test_nonresidential_tia_and_explicit_nontrigger(self) -> None:
        nonresidential = proposal()
        del nonresidential["housing"]
        for kind in ("landmark", "hub", "commercial_intensification"):
            with self.subTest(kind=kind):
                nonresidential["proposal_types"] = [kind]
                exit_code, receipt = self.run_cli(nonresidential)
                self.assertEqual((exit_code, receipt["admission"]), (0, "ALLOW"))
                self.assertTrue(receipt["applicable"])
                self.assertNotIn("housing", receipt)
        exit_code, receipt = self.run_cli({**IDENTITY, **IDS, "proposal_types": ["other"]})
        self.assertEqual((exit_code, receipt["admission"]), (0, "NOT_APPLICABLE"))
        self.assertFalse(receipt["applicable"])

    def test_proposal_classification_must_be_present_and_consistent(self) -> None:
        for kinds in ([], ["low_risk"], ["other", "hub"], ["other"]):
            with self.subTest(kinds=kinds):
                self.assert_denied({**proposal(), "proposal_types": kinds}, "TIA_PROPOSAL_TYPES_INVALID")
        missing_types = proposal()
        del missing_types["proposal_types"]
        self.assert_denied(missing_types, "TIA_PROPOSAL_TYPES_INVALID")

    def test_governing_identity_must_match_current_cli(self) -> None:
        for field, value in (("save_id", "other-save"), ("run_id", "other-run"),
                             ("synthetic", False), ("synthetic", "true"), ("revision", 1),
                             ("revision", True), ("revision", None),
                             ("wo_id", "other-order"), ("proposal_id", "other-proposal")):
            with self.subTest(field=field, value=value):
                self.assert_denied({**proposal(), field: value}, "TIA_IDENTITY_MISMATCH")

    def test_each_affected_intersection_requires_a_confirmed_numeric_measurement(self) -> None:
        self.assert_denied({**proposal(), "affected_intersection_ids": []}, "TIA_INTERSECTION_SCOPE_INVALID")
        one = proposal()["observations"][:1]
        self.assert_denied({**proposal(), "observations": one}, "TIA_OBSERVATIONS_INCOMPLETE")
        self.assert_denied({**proposal(), "observations": one + one}, "TIA_OBSERVATION_INVALID")
        for field, value, code in (
            ("intersection_id", "off-scope", "TIA_OBSERVATIONS_INCOMPLETE"),
            ("confirmed", False, "TIA_VC_UNCONFIRMED"),
            ("confirmed", "manual", "TIA_VC_UNCONFIRMED"),
            ("source", "flowPercent", "TIA_VC_EVIDENCE_REQUIRED"),
            ("evidence_ref", "", "TIA_VC_EVIDENCE_REQUIRED"),
            ("v_c", "85%", "TIA_VC_INVALID"),
            ("v_c", float("nan"), "TIA_VC_INVALID"),
            ("v_c", True, "TIA_VC_INVALID"),
            ("v_c", 0.851, "TIA_VC_EXCEEDED"),
        ):
            with self.subTest(field=field, value=value):
                data = proposal()
                data["observations"][1][field] = value
                self.assert_denied(data, code)

    def test_vc_boundary_is_strict_in_cli_and_legacy_evaluator(self) -> None:
        for value, admission, status_code in (
            (math.nextafter(0.85, -math.inf), "ALLOW", 0),
            (0.85, "ALLOW", 0),
            (math.nextafter(0.85, math.inf), "DENY", 2),
        ):
            with self.subTest(value=value):
                data = proposal()
                data["observations"][1]["v_c"] = value
                status, receipt = self.run_cli(data)
                legacy = evaluate_tia_admission({
                    "blocks": 2, "population": 5000, "population_increment": 750,
                    "v_c": value, "v_c_confirmed": True,
                })
                self.assertEqual((status, receipt["admission"]), (status_code, admission))
                self.assertEqual(legacy["admission"], admission)
                self.assertEqual(receipt["v_c"], value)
                self.assertEqual(legacy["v_c"], value)
                if admission == "DENY":
                    for decision in (receipt, legacy):
                        self.assertEqual(decision["violations"][0]["code"], "TIA_VC_EXCEEDED")
                        self.assertIn(str(value), decision["violations"][0]["message"])

    def test_legacy_source_fallback_cannot_override_explicit_rejection(self) -> None:
        data = {"blocks": 2, "population": 5000, "population_increment": 750, "v_c": 0.85}
        for fallback in ({"v_c_source": "manual"}, {"manual_vc": {"status": "manual"}}):
            with self.subTest(fallback=fallback):
                self.assertEqual(evaluate_tia_admission({**data, **fallback})["admission"], "ALLOW")
        for evidence in ({"v_c_confirmed": False, "v_c_source": "manual"},
                         {"manual_vc": {"status": "manual"}, "traffic_proof": {"confirmed": False}}):
            with self.subTest(evidence=evidence):
                rejected = evaluate_tia_admission({**data, **evidence})
                self.assertEqual(rejected["admission"], "DENY")
                self.assertEqual(rejected["violations"][0]["code"], "TIA_VC_UNCONFIRMED")

    def test_housing_retains_boundaries_and_bootstrap(self) -> None:
        for field, value, code in (
            ("blocks", 3, "TIA_BLOCKS_EXCEEDED"),
            ("population_increment", 751, "TIA_POPULATION_INCREMENT_EXCEEDED"),
            ("population_evidence_ref", "", "TIA_HOUSING_INVALID"),
        ):
            with self.subTest(field=field, value=value):
                data = proposal()
                data["housing"][field] = value
                self.assert_denied(data, code)
        data = proposal()
        del data["housing"]
        self.assert_denied(data, "TIA_HOUSING_INVALID")
        bootstrap = proposal()
        bootstrap["housing"].update(population=0, population_increment=1200)
        exit_code, receipt = self.run_cli(bootstrap)
        self.assertEqual((exit_code, receipt["admission"]), (0, "ALLOW"))
        above_bootstrap = copy.deepcopy(bootstrap)
        above_bootstrap["housing"]["population_increment"] = 1201
        self.assert_denied(above_bootstrap, "TIA_BOOTSTRAP_INCREMENT_EXCEEDED")

    def test_unreadable_proposal_produces_structured_deny(self) -> None:
        exit_code, receipt = self.run_cli({}, raw_input="{")
        self.assertEqual((exit_code, receipt["admission"]), (2, "DENY"))
        self.assertEqual(receipt["violations"][0]["code"], "TIA_INPUT_INVALID")


if __name__ == "__main__":
    unittest.main()
