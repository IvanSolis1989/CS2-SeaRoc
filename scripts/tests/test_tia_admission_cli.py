"""Offline checks for the work-order TIA CLI and its machine-readable receipt."""
from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "audit_city_systems.py"
sys.path.insert(0, str(SCRIPT.parent))
from audit_city_systems import evaluate_tia_admission, main  # noqa: E402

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


def same_round(data: dict) -> dict:
    """与方案人口一致的同轮次快照。"""
    return {**IDENTITY, "city_overview": {"population": (data.get("housing") or {}).get("population")}}


class TiaAdmissionCliTests(unittest.TestCase):
    def run_cli(self, data: dict, *, input_file: bool = False, raw_input: str | None = None,
                snapshot: dict | None | str = "same") -> tuple[int, dict]:
        if snapshot == "same":
            snapshot = same_round(data)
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
            if snapshot is not None:
                (root / "raw.json").write_text(json.dumps(snapshot), encoding="utf-8")
                command.extend(("--snapshot", str(root / "raw.json")))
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

    def test_snapshot_population_must_match_the_proposal(self) -> None:
        city = {**IDENTITY, "city_overview": {"population": 5000}}
        for name, snapshot, code in (
            ("一致", city, None),
            ("实际只有 207 人", {**city, "city_overview": {"population": 207}}, "TIA_POPULATION_MISMATCH"),
            ("快照没有人口", {**city, "city_overview": {}}, "TIA_POPULATION_MISMATCH"),
            ("没附快照", None, "TIA_POPULATION_UNVERIFIED"),
            ("旧 revision 的快照", {**city, "revision": 1}, "TIA_IDENTITY_MISMATCH"),
        ):
            with self.subTest(name):
                exit_code, receipt = self.run_cli(proposal(), snapshot=snapshot)
                self.assertEqual((exit_code, [v["code"] for v in receipt["violations"]]),
                                 (2, [code]) if code else (0, []))

    def test_plan_hash_is_optional_and_copied_verbatim(self) -> None:
        digest = "0123456789abcdef" * 4
        for data in (proposal(), {**IDENTITY, **IDS, "proposal_types": ["other"]}):
            self.assertNotIn("plan_sha256", self.run_cli(data)[1])
            exit_code, receipt = self.run_cli({**data, "plan_sha256": digest})
            self.assertEqual((exit_code, receipt["plan_sha256"]), (0, digest))
        for bad in (digest[:-1], "z" * 64, None):
            with self.subTest(bad=bad):
                self.assert_denied({**proposal(), "plan_sha256": bad}, "TIA_INPUT_INVALID")

    def test_unreadable_proposal_produces_structured_deny(self) -> None:
        exit_code, receipt = self.run_cli({}, raw_input="{")
        self.assertEqual((exit_code, receipt["admission"]), (2, "DENY"))
        self.assertEqual(receipt["violations"][0]["code"], "TIA_INPUT_INVALID")


DAY = 262144
SIGNAL = {"flow": [95, 62, 70, 58], "inbound": [92, 55, 66, 52]}
EMPTY = {"flow": [100] * 4, "inbound": None, "volume": 0}


def junction(name: str, *, samples: int = 2, node: list | None = None, jam: bool = False, deadlock: bool = False,
             flow: list, inbound: list | None = None, volume: float = 120, queue: float | None = 0) -> dict:
    approach = {"prefab": "Medium Road", "side": "北", "length_m": 96, "volume": volume, "flow_by_period": flow,
                "inbound_flow_by_period": inbound, "queue_m": queue, "display_index": 90, "state": "OK"}
    return {"intersection_id": name, "readings": [
        {"sample": i, "node_flow_by_period": node or [100] * 4, "jam_icon": jam, "deadlock": deadlock,
         "approaches": [approach]} for i in range(samples)]}


def review(*junctions: dict, frames: tuple = (5_000_000, 5_000_000 + DAY), networks: tuple = ("a", "a"), **changes) -> dict:
    return {"schema_version": 1, "kind": "tia_junction_review", **IDENTITY, **IDS, "basis": "approach",
            "required_intersection_ids": [j["intersection_id"] for j in junctions if not j.get("passed")],
            "pass_through_intersection_ids": [j["intersection_id"] for j in junctions if j.get("passed")], "open_ends": [],
            # 首次取样可以来自更早的轮次，最后一次必须属于当前工单。
            "samples": [{"run_id": "earlier-run" if i < len(frames) - 1 else IDENTITY["run_id"],
                         "frame_index": frame, "network": network, "sampled_at": "2026-12-22T20:00:00+08:00"}
                        for i, (frame, network) in enumerate(zip(frames, networks))],
            "junctions": list(junctions), **changes}


def signed(name: str = "J1_2_3", *, checks: dict | None = None, **changes) -> dict:
    return {"intersection_id": name, "source": "game_traffic_view", "confirmed": True, "confirmed_by": "市长",
            "confirmed_at": "2026-12-22T21:10:00+08:00", "evidence_ref": "example/junction.png",
            "checks": {"no_jam_icon": True, "colors_match_sheet": True, **(checks or {})}, **changes}


def passed(**reading) -> dict:
    return {**junction("J7_8_9", **{**EMPTY, **reading}), "passed": True}


OVERALL = {"confirmed": True, "confirmed_by": "市长", "confirmed_at": "2026-12-22T21:10:00+08:00",
           "evidence_ref": "example/sheet.html"}


def panel(name: str, v_c: float) -> dict:
    return {"intersection_id": name, "v_c": v_c, "confirmed": True, "source": "game_road_panel",
            "evidence_ref": "example/panel"}


class JunctionEvidenceTests(unittest.TestCase):
    """方案第 5 节的应放行与应拒绝对照，以及核对单本身的身份、范围和完整性。"""

    def decide(self, sheet: dict, observations: list[dict], *, scope: list[str] | None = None, increment: int = 750,
               tamper: bool = False, subprocess_cli: bool = False, attach: bool = False, **extra) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "review.json"
            path.write_text(json.dumps(sheet, ensure_ascii=False), encoding="utf-8")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if tamper:
                path.write_text(json.dumps(sheet), encoding="utf-8")
            data = {**proposal(), "affected_intersection_ids": scope or [o["intersection_id"] for o in observations],
                    "observations": observations, **extra}
            if attach or any(o["source"] == "game_traffic_view" for o in observations):
                data["junction_review"] = {"path": str(path), "sha256": digest}
            data["housing"]["population_increment"] = increment
            if subprocess_cli:
                return TiaAdmissionCliTests().run_cli(data)
            source, output = Path(directory) / "proposal.json", io.StringIO()
            source.write_text(json.dumps(data), encoding="utf-8")
            (Path(directory) / "raw.json").write_text(json.dumps(same_round(data)), encoding="utf-8")
            with redirect_stdout(output):
                code = main(["--tia-only", "--input", str(source), "--snapshot", str(Path(directory) / "raw.json"),
                             "--save-id", IDENTITY["save_id"],
                             "--run-id", IDENTITY["run_id"], "--synthetic", "true", "--revision", "2",
                             "--wo-id", IDS["wo_id"], "--proposal-id", IDS["proposal_id"]])
            return code, json.loads(output.getvalue())

    def test_admitted_cases(self) -> None:
        good = junction("J1_2_3", **SIGNAL)
        for name, sheet, observations, basis, *extra in (
            ("空路只需一次取样", review(junction("J1_2_3", samples=1, **EMPTY), frames=(9,)), [signed()], ["junction_flow"]),
            ("排队长但能清空", review(junction("J1_2_3", **SIGNAL, queue=80)), [signed(checks={"queue_clears": True})],
             ["junction_flow"]),
            ("指数恰为 50", review(junction("J1_2_3", flow=[50] * 4, node=[50] * 4)), [signed()], ["junction_flow"]),
            ("驶入方向偏低", review(junction("J1_2_3", flow=[57.1] * 4, inbound=[40] * 4)),
             [signed()], ["junction_flow"]),
            ("驶入恰为 25", review(junction("J1_2_3", flow=[57.1] * 4, inbound=[25] * 4)),
             [signed(checks={"queue_clears": True})], ["junction_flow"]),
            ("其他时区的签字晚于取样", review(good), [signed(confirmed_at="2026-12-22T12:30:00+00:00")], ["junction_flow"]),
            ("途经空路口整体确认", review(good, passed()), [signed()], ["junction_flow"], {"pass_through_confirmed": OVERALL}),
            ("原 v/c 证据", review(good), [panel("J1_2_3", 0.75)], ["v_c"]),
            ("两种证据混用", review(good, junction("J4_5_6", **SIGNAL)), [signed(), panel("J4_5_6", 0.80)],
             ["v_c", "junction_flow"]),
        ):
            with self.subTest(name):
                code, receipt = self.decide(sheet, observations, **(extra[0] if extra else {}))
                self.assertEqual((code, receipt["admission"], receipt["evidence_basis"]), (0, "ALLOW", basis), receipt)
                self.assertEqual("post_build_recheck" in receipt, "junction_flow" in basis)

    def test_signal_junction_receipt_claims_no_vc_and_requires_recheck(self) -> None:
        code, receipt = self.decide(review(junction("J1_2_3", **SIGNAL)), [signed()], subprocess_cli=True)
        self.assertEqual((code, receipt["admission"]), (0, "ALLOW"), receipt)
        self.assertIsNone(receipt["v_c"])
        self.assertIsNone(receipt["max_v_c"])
        self.assertEqual((receipt["worst_intersection_id"], receipt["worst_junction_index"]), ("J1_2_3", 59.1))
        self.assertIn("不是 v/c，也不表示剩余通行能力", receipt["evidence_note"])
        self.assertEqual(receipt["post_build_recheck"], {
            "required": True, "intersection_ids": ["J1_2_3"],
            "action": "投用后复测，复测不过则暂停下一批"})
        reasons = evaluate_tia_admission({}, housing_applicable=False, vc_applicable=False)["reasons"]
        self.assertEqual(reasons, ["TIA_ADMITTED: 路口通畅核实满足准入红线"])

    def test_old_bridge_basis_is_admitted_with_direction_warning(self) -> None:
        sheet = review(junction("J1_2_3", flow=[50] * 4, queue=None, samples=1), frames=(9,), basis="segment")
        sheet["junctions"][0]["readings"][0]["node_flow_by_period"] = None
        code, receipt = self.decide(sheet, [signed(checks={"colors_match_sheet": False})])
        self.assertEqual((code, receipt["admission"], receipt["violations"]), (0, "ALLOW", []))
        self.assertEqual({w["code"] for w in receipt["warnings"]},
                         {"TIA_JUNCTION_INDEX_LOW", "TIA_JUNCTION_QUEUE_REVIEW_SUGGESTED",
                          "TIA_JUNCTION_SAMPLES_INSUFFICIENT", "TIA_JUNCTION_DIRECTION_UNSPLIT",
                          "TIA_POPULATION_INCREMENT_ABOVE_10PCT"})

    def test_index_and_sampling_advisories_do_not_block_either_evidence_path(self) -> None:
        cases = (
            (junction("J1_2_3", samples=1, flow=[90, 30, 85, 32]), (9,), "TIA_JUNCTION_INDEX_LOW"),
            (junction("J1_2_3", **SIGNAL, node=[49.9] * 4), (9, 10), "TIA_JUNCTION_INDEX_LOW"),
            (junction("J1_2_3", flow=[57.1] * 4, inbound=[24.9] * 4), (9, 10), "TIA_JUNCTION_INDEX_LOW"),
            (junction("J1_2_3", flow=[0] * 4, volume=0), (9, 10), "TIA_JUNCTION_INDEX_LOW"),
            (junction("J1_2_3", **SIGNAL, queue=95), (9, 10), "TIA_JUNCTION_QUEUE_REVIEW_SUGGESTED"),
            (junction("J1_2_3", **SIGNAL, queue=None), (9, 10), "TIA_JUNCTION_QUEUE_REVIEW_SUGGESTED"),
            (junction("J1_2_3", samples=1, **SIGNAL), (9,), "TIA_JUNCTION_SAMPLES_INSUFFICIENT"),
        )
        for readings, frames, warning in cases:
            for observation in (signed(), panel("J1_2_3", 0.75)):
                with self.subTest(frames=frames, warning=warning, source=observation["source"]):
                    code, receipt = self.decide(review(readings, frames=frames), [observation], attach=True)
                    self.assertEqual((code, receipt["admission"], receipt["violations"]), (0, "ALLOW", []))
                    self.assertIn(warning, {w["code"] for w in receipt["warnings"]})

    def test_unavailable_display_indices_are_left_unknown(self) -> None:
        junction_without_indices = junction("J1_2_3", samples=1, flow=None, inbound=None)
        junction_without_indices["readings"][0]["node_flow_by_period"] = None
        status, receipt = self.decide(review(junction_without_indices, frames=(9,)), [signed()])
        self.assertEqual((status, receipt["admission"], receipt["worst_junction_index"]), (0, "ALLOW", None))
        self.assertIn("TIA_JUNCTION_INDEX_UNOBSERVABLE", {w["code"] for w in receipt["warnings"]})

    def test_denied_cases(self) -> None:
        good = junction("J1_2_3", **SIGNAL)
        jammed_first = copy.deepcopy(good)
        jammed_first["readings"][0]["jam_icon"] = True
        missing_reading = copy.deepcopy(good)
        del missing_reading["readings"][1]
        not_finite = copy.deepcopy(good)
        not_finite["readings"][1]["approaches"][0]["flow_by_period"] = [95, 62, 70, float("nan")]
        ok, prefix = [signed()], "TIA_JUNCTION_"
        for name, sheet, observations, code, options in (
            ("有堵塞图标", review(junction("J1_2_3", **SIGNAL, jam=True)), ok, prefix + "JAM_ICON", {}),
            ("只有首次取样堵", review(jammed_first), ok, prefix + "JAM_ICON", {}),
            ("锁死", review(junction("J1_2_3", **SIGNAL, deadlock=True)), ok, prefix + "DEADLOCK", {}),
            ("两次取样间改了路", review(good, networks=("a", "b")), ok, prefix + "NETWORK_CHANGED", {}),
            ("市长实见排队无法清空", review(good), [signed(checks={"queue_clears": False})], prefix + "CHECK_FAILED", {}),
            ("排队核对误填写成字符串", review(good), [signed(checks={"queue_clears": "false"})], prefix + "CHECK_FAILED", {}),
            ("排队核对误填写成数字", review(good), [signed(checks={"queue_clears": 1})], prefix + "CHECK_FAILED", {}),
            ("市长实见堵塞图标", review(good), [signed(checks={"no_jam_icon": False})], prefix + "CHECK_FAILED", {}),
            ("未签字", review(good), [signed(confirmed="yes")], prefix + "UNCONFIRMED", {}),
            ("缺签字时间", review(good), [signed(confirmed_at="昨晚")], prefix + "UNCONFIRMED", {}),
            ("签字早于取样", review(good), [signed(confirmed_at="2026-12-22T19:59:59+08:00")], prefix + "UNCONFIRMED", {}),
            ("签字时间没有时区", review(good), [signed(confirmed_at="2026-12-22T21:10:00")], prefix + "UNCONFIRMED", {}),
            ("取样没有现实时间", review(good, samples=[
                {"run_id": IDENTITY["run_id"], "frame_index": f, "network": "a"} for f in (0, DAY)]), ok,
             prefix + "REVIEW_INVALID", {}),
            ("途经空路口没有整体确认", review(good, passed()), ok, prefix + "UNCONFIRMED", {}),
            ("途经空路口有图标", review(good, passed(jam=True)), ok, prefix + "JAM_ICON", {"pass_through_confirmed": OVERALL}),
            ("途经路口其实有车", review(good, passed(flow=[90] * 4, volume=120)), ok, prefix + "SCOPE_INCOMPLETE",
             {"pass_through_confirmed": OVERALL}),
            *((f"改报 v/c 绕过{name}", review(good, junction("J4_5_6", **reading)), [signed(), panel("J4_5_6", 0.5)],
               prefix + code, {}) for name, code, reading in (
                ("堵塞图标", "JAM_ICON", {**SIGNAL, "jam": True}), ("锁死", "DEADLOCK", {**SIGNAL, "deadlock": True}))),
            ("少报路口", review(good, junction("J4_5_6", **SIGNAL)), ok, prefix + "SCOPE_INCOMPLETE", {}),
            ("范围没走到头", review(good, open_ends=["J9_9_9"]), ok, prefix + "SCOPE_INCOMPLETE", {}),
            ("多报的路口没有读数", review(good), [signed(), signed("J7_7_7")], prefix + "SCOPE_INCOMPLETE", {}),
            ("冒充 v/c", review(good), [signed(v_c=0.5)], "TIA_OBSERVATION_INVALID", {}),
            ("另一路口 v/c 超限", review(good, junction("J4_5_6", **SIGNAL)), [signed(), panel("J4_5_6", 0.851)],
             "TIA_VC_EXCEEDED", {}),
            ("人口增量 16%", review(good), ok, "TIA_POPULATION_INCREMENT_EXCEEDED", {"increment": 800}),
            ("签字后重采", review(good), ok, prefix + "REVIEW_INVALID", {"tamper": True}),
            ("少一次读数", review(missing_reading), ok, prefix + "REVIEW_INVALID", {}),
            ("读数不是有限数", review(not_finite), ok, prefix + "REVIEW_INVALID", {}),
            ("别的工单的核对单", review(good, wo_id="other-order"), ok, "TIA_IDENTITY_MISMATCH", {}),
            ("最后一次取样属于旧轮次", review(good, samples=[
                {"run_id": "earlier-run", "frame_index": f, "network": "a", "sampled_at": "2026-12-22T20:00:00+08:00"}
                for f in (0, DAY)]), ok, "TIA_IDENTITY_MISMATCH", {}),
            ("全部改报 v/c 仍保留实际堵塞", review(junction("J1_2_3", **SIGNAL, jam=True)), [panel("J1_2_3", 0.75)],
             prefix + "JAM_ICON", {"attach": True}),
            ("只有 v/c，核对单不存在", review(good), [panel("J1_2_3", 0.75)], prefix + "REVIEW_INVALID",
             {"junction_review": {"path": "x", "sha256": "x"}}),
        ):
            with self.subTest(name):
                status, receipt = self.decide(sheet, observations, **options)
                self.assertEqual((status, receipt["admission"]), (2, "DENY"))
                self.assertEqual({v["code"] for v in receipt["violations"]}, {code}, receipt["violations"])
                self.assertNotIn("post_build_recheck", receipt)

    def test_every_failing_junction_is_listed_at_once(self) -> None:
        sheet = review(junction("J1_2_3", flow=[40] * 4, deadlock=True), junction("J4_5_6", **SIGNAL, jam=True))
        _, receipt = self.decide(sheet, [signed(), signed("J4_5_6")])
        self.assertEqual([v["code"] for v in receipt["violations"]], ["TIA_JUNCTION_DEADLOCK", "TIA_JUNCTION_JAM_ICON"])
        self.assertIn("TIA_JUNCTION_INDEX_LOW", {w["code"] for w in receipt["warnings"]})


if __name__ == "__main__":
    unittest.main()
