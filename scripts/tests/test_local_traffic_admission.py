from __future__ import annotations

from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import city_plan  # noqa: E402
import local_traffic_admission as local  # noqa: E402
import plan_executor as pe  # noqa: E402
from test_city_plan import sample  # noqa: E402
from test_plan_executor import LaneCity  # noqa: E402
from test_road_utility_evidence import INSTIGATOR_GUID, native_readback  # noqa: E402


EVIDENCE = "市长点名原位换型 100 米路段并准许按局部安全项核对，测试原话记录"
SUBJECT = "PORT-NORTH-APPROACH"


def entity(index: int) -> dict:
    return {"index": index, "version": 1}


def write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def preview_body() -> dict:
    """Native BridgePreview.cs response for a clean in-place replacement."""
    return {"preview": True, "applied": False, "ok": True, "operation": "replace_road", "verdict": "pass",
            "coverage": {"gameValidated": True}, "unchanged": {"status": "PASS"}, "input": None,
            "ignoreErrorsEnabled": False, "warnings": [], "warningCount": 0, "errors": [], "errorCount": 0, "willHide": 0,
            "willDemolish": {"items": [], "count": 0, "buildings": 0, "truncated": False},
            "demolition": {"target": [], "collateral": [], "collateralCount": 0, "collateralBuildings": 0,
                           "rebuiltRoads": [], "rebuiltRoadCount": 0, "truncated": False},
            "result": {"created": [], "createdCount": 0, "createdTruncated": False, "modified": 1,
                       "deleted": [], "deletedCount": 0, "deletedTruncated": False},
            "zoning": {"changedCells": 0, "occupiedCells": 0}}


def native_preview_body(observation: dict) -> dict:
    raw = observation["road_utility_observation"]
    road, target = raw["road"], observation["target"]
    target_prefab = entity(43)
    structure = {"status": "STRUCTURE_OBSERVED", "continuity": "UNKNOWN", "observedFrame": raw["frameIndex"],
                 "invert": target["invert"], "originalRoad": road["entity"], "targetPrefab": target_prefab}
    for name in ("original", "target"):
        is_target = name == "target"
        end_order = ("end", "start") if is_target and target["invert"] else ("start", "end")
        nodes = {key: {"node": entity(301 + i) if is_target else road[end]["entity"],
                       "liveNode": road[end]["entity"], "position": road[end]["position"]}
                 for i, (key, end) in enumerate(zip(("start", "end"), end_order))}
        structure[name] = {
            "road": entity(700) if is_target else road["entity"],
            "prefab": target_prefab if is_target else road["prefabEntity"],
            "nativeCurveLengthM": road["nativeCurveLengthM"], **nodes,
            "electricity": {"hasNativeComponent": True, "voltage": "Low", "capacity": 40, "direction": "Both",
                            "capacitySource": "Game.Prefabs.ElectricityConnectionData"},
            "water": {"hasNativeComponent": True, "freshCapacity": 80, "sewageCapacity": 80,
                      "capacitySource": ("Game.Prefabs.WaterPipeConnectionData" if is_target else "Game.Net.WaterPipeConnection")},
        }
    return deepcopy({**preview_body(), "roadUtilityStructure": structure})


class LocalTrafficAdmissionTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.plan, self.city = sample(), LaneCity()
        for key in ("nodes", "links", "grids", "facilities", "transit", "districts", "zones"):
            self.plan[key] = []
        self.plan["phases"] = [{"no": 1, "name": "治堵", "growth_window_hours": 0, "population_add_max": 0}]
        self.plan["roadworks"] = [{"id": SUBJECT, "phase": 1, "action": "replace", "prefab": "Medium Road Asymmetric",
                                    "segments": [{"from": [-600, 0], "to": [-500, 0], "prefab": "Medium Road"}]}]
        self.city.add_net("Medium Road", [(-500, 0), (-600, 0)])
        self.old = self.city.nets[-1]["road"]
        target = {"op_id": SUBJECT, "road": self.old, "path": [[-600, 0], [-500, 0]], "native_path": [[-500, 0], [-600, 0]],
                  "from_prefab": "Medium Road", "prefab": "Medium Road Asymmetric", "width_m": 24,
                  "target_width_m": 24, "length_m": 100, "invert": True}
        plans = self.root / "plans"
        plans.mkdir()
        self.plan_path, self.approval_path = plans / "plan-a.json", plans / "plan-a.approval.json"
        write(self.plan_path, self.plan)
        self.approval = city_plan.approve(self.plan, [1], "市长", EVIDENCE)
        self.approval["local_traffic"] = {"op_id": SUBJECT, "scope": "single_road_replacement", "evidence": EVIDENCE,
                                         "target": {key: target[key] for key in ("road", "path", "from_prefab", "prefab", "invert")}}
        write(self.approval_path, self.approval)
        compiled = pe.compile_order(self.plan_path, self.approval_path, 1, self.city.snapshot(7))
        self.wo = Path(compiled["file"])
        self.order = pe.load_json(str(self.wo))
        identity = {key: self.order[key] for key in local.IDENTITY_KEYS}
        common = {"identity": identity, **{key: self.order[key] for key in ("wo_id", "proposal_id", "plan_sha256")}}
        self.tia = {**common, "admission": "NOT_APPLICABLE", "applicable": False, "violations": [], "proposal_types": ["other"]}
        session = {"session_guid": "d29104a3-3370-438a-acc3-2d4f1be30d35", "load_generation": 5, "frame": self.order["snapshot_frame"]}
        source = {"kind": "bridge", "reference": "同帧桥原件"}
        scope = {**{key: target[key] for key in ("road", "path", "from_prefab", "prefab")}, "session": session,
                 "edits_since_checkpoint": 3}
        self.evidence = deepcopy({**common, "kind": local.EVIDENCE_KIND, "target": target, "session": session,
                         "game_version": "test-game", "bridge_version": "test-bridge", "edits_since_checkpoint": 3,
                         "stop_lines": dict.fromkeys(local.STOP_LINES, 0), "stop_line_source": source,
                         "preview": {"session": session, "route": local.PREVIEW_ROUTE,
                                     "status": 200, "params": local.replacement_params(target), "body": preview_body(),
                                     "edits_since_checkpoint": 3},
                         "junctions": [{"node": entity(i), "traffic_lights": True, "complete": True,
                                       "approaches": [{"road": self.old, "crosswalk": True},
                                                      {"road": entity(i + 10), "crosswalk": False}]} for i in (21, 22)],
                         "junction_source": source,
                         "continuity": {key: {"continuous": True, "preserved": True, "scope": scope,
                                             "source": {"kind": "manual", "checked_by": "本关核查人", "reference": f"{key}原始面板"},
                                             "proof": {"method": "independent_route", "connections": [f"{key}上游", f"{key}下游"],
                                                       "reference": f"{key}独立线路留证", "detail": "绕开重铺段的通路在用、施工不触及"}}
                                        for key in local.NETWORKS},
                         "protected": {"complete": True, "unaffected": True, "source": source,
                                       "objects": [{"entity": entity(50), "prefab": "Fire House"}]}})

    def native_evidence(self) -> dict:
        evidence = deepcopy(self.evidence)
        session, target = evidence["session"], evidence["target"]
        evidence.update(bridge_version=local.NATIVE_UTILITY_BRIDGE_VERSION, game_version=local.NATIVE_UTILITY_GAME_RELEASE)
        native_identity = {"sessionGuid": session["session_guid"], "loadGeneration": session["load_generation"],
                           "loadedFrameIndex": session["frame"], "instigatorGuid": INSTIGATOR_GUID,
                           "editsSinceCheckpoint": evidence["edits_since_checkpoint"]}
        scene = {"frame": session["frame"], "identity": native_identity, "paused": True, "city_loaded": True, "loading": False}
        obs = {key: deepcopy(evidence[key]) for key in ("identity", "session", "target", "game_version", "bridge_version",
                                                       "edits_since_checkpoint", "stop_lines", "junctions")}
        obs.update(kind="local_traffic_observation", status="OBSERVED", same_frame=True, after=False, issues=[],
                   scene_before=scene, scene_after=deepcopy(scene),
                   observed_road={"road": self.old, "prefab": target["from_prefab"], "length_m": target["length_m"]})
        for i, end in enumerate(("start", "end")):
            obs["observed_road"][end + "_node"] = evidence["junctions"][1 - i]["node"]
            x, z = target["native_path"][i]
            obs["observed_road"][end] = {"x": x, "y": 0, "z": z}
        obs["road_utility_observation"] = native_readback(obs, connected=True)
        evidence["observation"] = obs
        evidence["preview"]["body"] = native_preview_body(obs)
        return evidence

    def test_native_preview_preparation_keeps_continuity_independent(self):
        evidence = self.native_evidence()
        self.assertEqual(local.admit(self.order, self.tia, evidence)["admission"], "ALLOW")
        evidence.pop("continuity")
        self.assertIn("native_utility_road", local.validate_for_preview(self.order, self.tia, evidence))
        with self.assertRaisesRegex(local.Denied, "附属供电"):
            local.admit(self.order, self.tia, evidence)
        evidence["observation"]["road_utility_observation"]["networks"]["water"] = {"status": "UNOBSERVABLE", "reason": "missing"}
        local.validate_for_preview(self.order, self.tia, evidence)
        with self.assertRaisesRegex(local.Denied, "water .*UNOBSERVABLE"):
            local.admit(self.order, self.tia, evidence)
        evidence["observation"]["road_utility_observation"]["networks"]["water"]["status"] = "ADVERSE"
        with self.assertRaisesRegex(local.Denied, "water .*ADVERSE"):
            local.validate_for_preview(self.order, self.tia, evidence)
        with self.assertRaisesRegex(local.Denied, "附属供电"):
            local.validate_for_preview(self.order, self.tia, {k: v for k, v in self.evidence.items() if k != "continuity"})

    def test_native_observation_requires_exact_binding_and_reciprocal_flow(self):
        native = ("observation", "road_utility_observation")
        cases = (
            (native + ("frameIndex",), lambda value: value + 1, "现场暂停帧"),
            (native + ("instigatorGuid",), lambda value: "00000000-0000-0000-0000-000000000000", "instigatorGuid"),
            (native + ("road", "end", "entity"), lambda value: entity(111), "end 节点"),
            (native + ("road", "nativeCurveLengthM"), lambda value: 100.0000001, "原生 Curve 长"),
            (native + ("road", "nativeCurveLengthM"), lambda value: None, "Curve 长度缺失"),
            (native + ("networks", "water", "middle", "incidentEdges"), lambda value: value[1:], "锚点未完整"),
            (native + ("networks", "electricity", "endHalf", "roadDirection"), lambda value: "Forward", "原生方向"),
            (("observation", "identity", "revision"), lambda value: value + 1, "本工单身份"),
        )
        for path, change, error in cases:
            with self.subTest(path=path), self.assertRaisesRegex(local.Denied, error):
                evidence = self.native_evidence()
                node = evidence
                for key in path[:-1]:
                    node = node[key]
                node[path[-1]] = change(node[path[-1]])
                local.admit(self.order, self.tia, evidence)

    def test_native_preview_checks_asset_binding_and_no_length_tolerance(self):
        for path, changed in (
            (("continuity",), "CONNECTED"),
            (("observedFrame",), -1),
            (("invert",), False),
            (("originalRoad",), entity(801)),
            (("targetPrefab",), entity(802)),
            (("target", "road"), self.old),
            (("target", "start", "liveNode"), entity(803)),
            (("original", "nativeCurveLengthM"), None),
            (("target", "nativeCurveLengthM"), 100.0000001),
            (("target", "nativeCurveLengthM"), 99.99),
            (("target", "water", "capacitySource"), "Game.Net.WaterPipeConnection"),
            (("target", "electricity", "direction"), "None"),
        ):
            evidence = self.native_evidence()
            node = evidence["preview"]["body"]["roadUtilityStructure"]
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = changed
            with self.subTest(path=path, changed=changed), self.assertRaises(local.Denied) as error:
                local.admit(self.order, self.tia, evidence)
            self.assertEqual(error.exception.code, "LOCAL_PREVIEW_UTILITY_UNVERIFIED")

    def test_normal_work_order_can_receive_and_revalidate_receipt(self) -> None:
        receipt = local.admit(self.order, self.tia, self.evidence)
        self.assertEqual(receipt["admission"], "ALLOW")
        self.assertEqual(receipt["target"]["road"], self.old)
        self.assertEqual(local.verify_receipt(receipt, self.order, self.tia, self.evidence), receipt)
        self.assertNotIn("audit_scope", receipt)
        self.assertNotIn("build_allowed", receipt)
        order = deepcopy(self.order)
        order["steps"][0].update(state="unknown", attempts=1, result={"local_traffic": {"sent": True}})
        order["last_stop"] = {"code": "PAUSED_FOR_CHECK"}
        with self.assertRaisesRegex(local.Denied, "未尝试"):
            local.admit(order, self.tia, self.evidence)
        self.assertEqual(local.verify_receipt(receipt, order, self.tia, self.evidence, after=True), receipt)
        order["city_name"] = "其他城"
        with self.assertRaisesRegex(local.Denied, "不一致"):
            local.verify_receipt(receipt, order, self.tia, self.evidence, after=True)

    def test_only_preview_capture_can_omit_preview(self) -> None:
        self.evidence.pop("preview")
        self.assertEqual(local.validate_for_preview(self.order, self.tia, self.evidence)["session"], self.evidence["session"])
        with self.assertRaises(local.Denied) as error:
            local.admit(self.order, self.tia, self.evidence)
        self.assertEqual(error.exception.code, "LOCAL_PREVIEW_INVALID")

    def test_tia_is_independent_current_and_bound_to_the_plan(self) -> None:
        for edit in ({"plan_sha256": None}, {"wo_id": "別单"}, {"applicable": 0}, {"proposal_types": ["hub"]},
                     {"identity": {**self.tia["identity"], "revision": True}}):
            with self.subTest(edit=edit), self.assertRaises(local.Denied) as error:
                local.admit(self.order, {**self.tia, **edit}, self.evidence)
            self.assertEqual(error.exception.code, "LOCAL_TIA_REQUIRED")

    def test_all_four_lines_fail_on_positive_unknown_or_boolean(self) -> None:
        for name in local.STOP_LINES:
            for value in (1, None, False, "0"):
                with self.subTest(line=name, value=value), self.assertRaises(local.Denied) as error:
                    local.admit(self.order, self.tia, {**self.evidence, "stop_lines": {**self.evidence["stop_lines"], name: value}})
                self.assertEqual(error.exception.code, "LOCAL_STOP_LINE")

    def test_preview_fails_on_truncation_warning_other_road_and_wrong_scope(self) -> None:
        other = {**entity(76), "building": False, "prefab": "Medium Road"}
        edits = ({"warnings": ["overlap"], "warningCount": 1}, {"ignoreErrorsEnabled": True},
                 {"willDemolish": {**preview_body()["willDemolish"], "truncated": True}},
                 {"result": {"deleted": [other], "deletedCount": 1, "deletedTruncated": False}},
                 {"demolition": {**preview_body()["demolition"], "rebuiltRoads": [other], "rebuiltRoadCount": 1}},
                 {"result": {**preview_body()["result"], "created": [{"prefab": "Hospital", "position": None}], "createdCount": 1}},
                 {"result": {**preview_body()["result"], "createdTruncated": True}},
                 {"result": {**preview_body()["result"], "modified": 2}},
                 {"zoning": {"changedCells": 1, "occupiedCells": 0}}, {"zoning": {"changedCells": 0, "occupiedCells": False}})
        for edit in edits:
            with self.subTest(edit=edit), self.assertRaises(local.Denied):
                local.validate_preview({**preview_body(), **edit}, self.evidence["target"])
        for index in ("frame", "load_generation"):
            evidence = deepcopy(self.evidence)
            evidence["preview"]["session"] = {**evidence["session"], index: self.evidence["session"][index] + 1}
            with self.subTest(index=index), self.assertRaises(local.Denied):
                local.admit(self.order, self.tia, evidence)
        self.evidence["preview"]["params"]["roads"] += ";8:1"
        with self.assertRaises(local.Denied):
            local.admit(self.order, self.tia, self.evidence)

    def test_same_paused_frame_but_bridge_edits_changed(self) -> None:
        self.evidence["preview"]["edits_since_checkpoint"] += 1
        with self.assertRaises(local.Denied) as error:
            local.admit(self.order, self.tia, self.evidence)
        self.assertEqual(error.exception.code, "LOCAL_PREVIEW_INVALID")

    def test_preview_can_rebuild_only_the_target_in_place(self) -> None:
        body = preview_body()
        road = {**self.old, "prefab": "Medium Road", "building": False}
        body["demolition"].update(rebuiltRoads=[road], rebuiltRoadCount=1)
        body["result"].update(deleted=[road], deletedCount=1)
        local.validate_preview(body, self.evidence["target"])
        body["result"].update(deleted=[], deletedCount=0)
        local.validate_preview(body, self.evidence["target"])
        body["demolition"].update(rebuiltRoads=[], rebuiltRoadCount=0)
        body["result"].update(deleted=[road], deletedCount=1)
        with self.assertRaises(local.Denied):
            local.validate_preview(body, self.evidence["target"])

    def test_scope_cannot_expand_or_change_direction(self) -> None:
        for edit in ({"length_m": 101}, {"target_width_m": 32}, {"invert": False}, {"road": {"index": True, "version": 1}}):
            with self.subTest(edit=edit), self.assertRaises(local.Denied) as error:
                local.admit(self.order, self.tia, {**self.evidence, "target": {**self.evidence["target"], **edit}})
            self.assertEqual(error.exception.code, "LOCAL_TARGET_MISMATCH")
        other = {**self.order["steps"][0], "route": "/build/zone"}
        with self.assertRaises(local.Denied):
            local.admit({**self.order, "steps": [*self.order["steps"], other]}, self.tia, self.evidence)

    def test_pointing_to_another_entity_at_the_same_endpoints_is_refused(self) -> None:
        self.evidence["target"]["road"] = entity(777)
        self.evidence["preview"]["params"] = local.replacement_params(self.evidence["target"])
        with self.assertRaises(local.Denied) as error:
            local.admit(self.order, self.tia, self.evidence)
        self.assertEqual(error.exception.code, "LOCAL_MAYOR_APPROVAL")

    def test_applicable_t0_comparison_is_still_required(self) -> None:
        old, new = "Large Road", "Large Road Asymmetric"
        work = self.plan["roadworks"][0]
        work["prefab"], work["segments"][0]["prefab"] = new, old
        self.city.nets[-1]["prefab"] = old
        write(self.plan_path, self.plan)
        before, after = [self.root / f"{name}.png" for name in ("before", "after")]
        for image in (before, after):
            image.write_bytes(image.stem.encode())
        approval = city_plan.approve(self.plan, [1], "市长", EVIDENCE, t0=[SUBJECT],
                                     compare_files={SUBJECT: [str(before), str(after)]})
        target = {**self.approval["local_traffic"]["target"], "from_prefab": old, "prefab": new}
        approval["local_traffic"] = {**self.approval["local_traffic"], "target": target}
        write(self.approval_path, approval)
        compiled = pe.compile_order(self.plan_path, self.approval_path, 1, self.city.snapshot(7))
        order = local._read_json(compiled["file"])
        write(self.approval_path, {**approval, "compare": {}})
        with self.assertRaises(local.Denied) as error:
            local.admit(order, self.tia, self.evidence)
        self.assertEqual(error.exception.code, "COMPARE_MISSING")

    def test_continuity_without_independent_original_evidence_stays_blocked(self) -> None:
        for network in local.NETWORKS:
            for change in ({"continuous": None}, {"source": {"kind": "bridge", "reference": "同宽、connectsTo、四项0"}},
                           {"source": {"kind": "manual", "reference": "无核对人"}}, {"proof": None}):
                evidence = deepcopy(self.evidence)
                evidence["continuity"][network].update(change)
                with self.subTest(network=network, change=change), self.assertRaises(local.Denied):
                    local.admit(self.order, self.tia, evidence)
        self.evidence["continuity"]["water"]["scope"] = {**self.evidence["continuity"]["water"]["scope"], "road": entity(7)}
        with self.assertRaises(local.Denied):
            local.admit(self.order, self.tia, self.evidence)

    def test_only_complete_junctions_and_protected_readbacks_pass(self) -> None:
        for key, change in (("junctions", [{**self.evidence["junctions"][0], "complete": False}, self.evidence["junctions"][1]]),
                            ("protected", {**self.evidence["protected"], "unaffected": False})):
            with self.subTest(key=key), self.assertRaises(local.Denied):
                local.admit(self.order, self.tia, {**self.evidence, key: change})

    def test_cli_from_normal_approval_outputs_receipt_and_structured_denials(self) -> None:
        tia, evidence, receipt = [self.root / f"{name}.json" for name in ("tia", "evidence", "local")]
        write(tia, self.tia)
        write(evidence, self.evidence)
        args = ["admit", "--wo", str(self.wo), "--tia-receipt", str(tia), "--evidence", str(evidence), "--out", str(receipt)]
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(local.main(args), 0)
        self.assertEqual(json.loads(out.getvalue()), local._read_json(str(receipt)))
        for expected, edit in (("LOCAL_MAYOR_APPROVAL", {"local_traffic": None}), ("APPROVAL_STALE", {"plan_sha256": "0" * 64})):
            write(self.approval_path, {**self.approval, **edit})
            with self.subTest(expected=expected), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(local.main(args), 2)
            found = json.loads(out.getvalue())
            self.assertEqual((found["admission"], found["code"]), ("DENY", expected))
            self.assertTrue(found["detail"])


if __name__ == "__main__":
    unittest.main()
