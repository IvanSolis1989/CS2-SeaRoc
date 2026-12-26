"""离线验证放地核对表的水务证据和当前快照边界。"""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_table as checks
import city_facts
import source_contract


def _point(x=10, y=2, z=20):
    return {"x": x, "y": y, "z": z}


def _listed(*items):
    return {"count": len(items), "items": {"totalMatches": len(items), "returned": len(items), "truncated": False, "items": list(items)}}


def _water():
    return {
        "pumps": {"capacity": 10, "polluted": 0, **_listed({"prefab": "SurfacePump", "source": "surface", "intakePosition": _point()},
                                                            {"prefab": "WaterTower", "source": "none", "intakePosition": None})},
        "outlets": {"capacity": 10, **_listed({"prefab": "SewageOutlet", "outfallPosition": _point(x=100)},
                                              {"prefab": "TreatmentPlant", "outfallPosition": None})},
        "buildingsWithoutWater": 0, "buildingsWithDirtyWater": 0, "buildingsWithSewageBackup": 0,
    }


def _snapshot(water=None):
    return {
        "save_id": "city", "synthetic": True, "revision": "7", "run_id": "capture-1", "captured_at": "2026-12-26T09:32:00+08:00",
        "state": {"simulation": {"frameIndex": 20_000}}, "city_overview": {"gameDateTime": "2029-01-10 03:47"},
        "road_graph": {"roads": []}, "rail_graph": {"roads": []},
        "traffic": {"bottlenecks": {"count": 0}}, "vehicles": {"deadlocks": {"count": 0}, "queueHeads": []},
        city_facts.BLOCK: {"schemaVersion": city_facts.SCHEMA_VERSION, "gameVersion": "game", "bridgeVersion": "bridge",
                           "sections": {"water": {"ok": True, "data": _water() if water is None else water}}},
    }


def _now(snapshot=None, **changes):
    return checks.conditions(_snapshot() if snapshot is None else snapshot, None, "b1", {})._replace(**changes)


class WaterDigestTests(unittest.TestCase):
    def test_complete_lists_identify_the_water_points_independent_of_row_order(self):
        water = _water()
        original = checks._water_digest(_snapshot(water))
        self.assertIsNotNone(original)
        water["outlets"]["items"]["items"].reverse()
        water["pumps"]["items"]["items"].reverse()
        self.assertEqual(checks._water_digest(_snapshot(water)), original)
        water["pumps"]["items"]["items"][1]["intakePosition"]["y"] += 1
        self.assertNotEqual(checks._water_digest(_snapshot(water)), original)
        self.assertIsNotNone(checks._water_digest(_snapshot({name: _listed() for name in water})))

    def test_incomplete_count_or_listing_is_not_an_empty_inventory(self):
        for section in ("pumps", "outlets"):
            for field, invalid in (("totalMatches", 3), ("returned", 1), ("truncated", True), ("items", [None, None])):
                with self.subTest(section=section, field=field):
                    water = _water()
                    water[section]["items"][field] = invalid
                    self.assertIsNone(checks._water_digest(_snapshot(water)))
            with self.subTest(section=section, field="count"):
                water = _water()
                water[section]["count"] += 1
                self.assertIsNone(checks._water_digest(_snapshot(water)))

    def test_missing_pump_type_or_outfall_cannot_disappear_from_the_digest(self):
        for section, field, index in (("pumps", "source", 0), ("pumps", "intakePosition", 0),
                                      ("outlets", "outfallPosition", 0), ("outlets", "outfallPosition", 1)):
            with self.subTest(section=section, field=field, index=index):
                water = _water()
                del water[section]["items"]["items"][index][field]
                self.assertIsNone(checks._water_digest(_snapshot(water)))

    def test_unread_surface_pump_coordinate_and_malformed_outfall_are_unknown(self):
        for section, position, invalid in (("pumps", "intakePosition", None), ("pumps", "intakePosition", {"x": 5, "z": 6}),
                                            ("outlets", "outfallPosition", {}), ("outlets", "outfallPosition", _point(y=True))):
            with self.subTest(section=section, position=position, invalid=invalid):
                water = _water()
                water[section]["items"]["items"][0][position] = invalid
                self.assertIsNone(checks._water_digest(_snapshot(water)))

    def test_confirmed_water_section_still_needs_complete_evidence_to_close_the_blind_spot(self):
        known_absence = _water()
        known_absence["outlets"]["items"]["items"][0]["outfallPosition"] = None
        missing_outfall = deepcopy(known_absence)
        del missing_outfall["outlets"]["items"]["items"][0]["outfallPosition"]
        missing_source = _water()
        del missing_source["pumps"]["items"]["items"][0]["source"]
        missing_row = deepcopy(known_absence)
        missing_row["outlets"]["items"]["items"].pop()
        blind = source_contract.UNOBSERVABLE
        with patch.object(city_facts, "confirmed_sections", return_value={"water"}):
            for water, status in ((_water(), blind), (known_absence, city_facts.OBSERVED), (missing_outfall, blind),
                                  (missing_source, blind), (missing_row, blind)):
                with self.subTest(status=status, water=water):
                    observed = city_facts.observe(_snapshot(water))
                    entry = city_facts.apply_observation({"metric": checks.WATER, "status": blind}, observed, blind)
                    self.assertEqual(entry["status"], status)


class SnapshotVerdictTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "verdicts.json"
        self.ledger = Path(directory.name) / "looked.json"
        self.snapshot = _snapshot()
        self.now = _now(self.snapshot)

    def book(self):
        return checks.Verdicts(self.path, self.ledger)

    def write(self, *metrics, **fields):
        items = [{"metric": metric, "conclusion": checks.FINE, "basis": "人工查看当前快照和面板",
                  "checked_by": "主控", "revision": "7", "proxy": False, "snapshot_id": self.now.snapshot_id, **fields}
                 for metric in metrics]
        self.path.write_text(json.dumps({"save_id": self.now.save_id, "items": items}), encoding="utf-8")

    def test_traffic_and_other_human_verdicts_require_the_exact_current_capture(self):
        metrics = (checks.TRAFFIC, checks.WATER, "births_deaths_counts")
        self.write(*metrics)
        self.book().absorb(self.now)
        reloaded = _now(json.loads(json.dumps(self.snapshot)))
        self.assertEqual(reloaded.snapshot_id, self.now.snapshot_id)
        fresh_payload = deepcopy(self.snapshot)
        fresh_payload["captured_at"] = "2026-12-26T09:33:00+08:00"  # 同 revision、同帧，另一次采集
        fresh = _now(fresh_payload, since=7)
        revised_payload = {**self.snapshot, "revision": "8"}
        revised = _now(revised_payload, since=7)
        for metric in metrics:
            with self.subTest(metric=metric):
                self.assertIsNotNone(self.book().answer(metric, reloaded)[0])
                self.assertIsNone(self.book().answer(metric, fresh)[0])
                self.assertIsNone(self.book().answer(metric, revised)[0])
                expired = reloaded._replace(frame=reloaded.frame + int(checks.ROUND_H * checks.pe.FRAMES_PER_HOUR) + 1)
                self.assertIsNone(self.book().answer(metric, expired)[0])

    def test_unread_old_verdict_is_not_rebound_to_a_new_capture(self):
        self.write(checks.TRAFFIC)
        fresh = _now({**self.snapshot, "run_id": "capture-2"})
        book = self.book()
        book.absorb(fresh)
        self.assertEqual(book.looked, [])
        self.assertIsNone(book.answer(checks.TRAFFIC, fresh)[0])

    def test_historical_rows_without_snapshot_identity_are_rejected(self):
        self.write(checks.TRAFFIC, snapshot_id=None)
        book = self.book()
        book.absorb(self.now)
        self.assertTrue(book.errors)
        self.assertIsNone(book.answer(checks.TRAFFIC, self.now)[0])
        self.write(checks.TRAFFIC)
        self.book().absorb(self.now)
        legacy = self.book()
        del legacy.looked[0]["snapshot_id"]
        self.assertIsNone(legacy.answer(checks.TRAFFIC, self.now)[0])

    def test_verdict_needs_real_text_and_a_human_signature(self):
        for invalid in ({"basis": True, "checked_by": True}, {"checked_by": "  程序自动填（zone_release）"},
                        {"basis": " \t"}, {"checked_by": " \n"}, {"conclusion": checks.OPEN}):
            with self.subTest(invalid=invalid):
                self.ledger.unlink(missing_ok=True)
                self.write(checks.TRAFFIC, **invalid)
                book = self.book()
                book.absorb(self.now)
                self.assertTrue(book.errors)
                self.assertEqual(book.looked, [])
                self.assertIsNone(book.answer(checks.TRAFFIC, self.now)[0])
        self.ledger.unlink(missing_ok=True)
        self.write(checks.TRAFFIC, basis="  看过当前快照  ", checked_by="  主控  ")
        self.book().absorb(self.now)
        valid, _ = self.book().answer(checks.TRAFFIC, self.now)
        self.assertEqual((valid["basis"], valid["checked_by"]), ("看过当前快照", "主控"))

    def test_invalid_latest_ledger_entry_does_not_reuse_an_older_normal_entry(self):
        skeleton = "infrastructure_skeleton_flags"
        self.write(checks.TRAFFIC, skeleton)
        self.book().absorb(self.now)
        for metric in (checks.TRAFFIC, skeleton):
            for invalid in ({"basis": True}, {"checked_by": "  程序自动填（zone_release）"},
                            {"conclusion": checks.BAD, "checked_by": True}, {"conclusion": checks.OPEN},
                            {"conclusion": "异常 "}, {"proxy": "false"}):
                with self.subTest(metric=metric, invalid=invalid):
                    book = self.book()
                    genuine, _ = book.answer(metric, self.now)
                    self.assertIsNotNone(genuine)
                    book.looked.append({**genuine, **invalid})
                    self.assertIsNone(book.answer(metric, self.now)[0])
        book = self.book()
        genuine, _ = book.answer(skeleton, self.now)
        book.looked.append({**genuine, "conclusion": checks.BAD})
        self.assertEqual(book.answer(skeleton, self.now)[0]["conclusion"], checks.BAD)

    def test_resource_reviews_do_not_count_an_older_invalid_record_or_cross_it(self):
        metric = checks.RESOURCES
        first = {"Z1": [0, 0, 8, 8]}
        second = {"Z2": [0, 8, 8, 16]}
        whole = {**first, **second}
        self.write(metric, basis="查看第一框")
        self.book().absorb(self.now._replace(rects=first))
        self.write(metric, basis="查看第二框")
        self.book().absorb(self.now._replace(rects=second))
        now = self.now._replace(rects=whole, resources={"沃土": list(whole)})
        book = self.book()
        self.assertIsNotNone(book.answer(metric, now)[0])
        for invalid in ({"basis": True}, {"conclusion": "异常 "}, {"conclusion": checks.BAD}):
            with self.subTest(invalid=invalid):
                book = self.book()
                book.looked[0].update(invalid)
                self.assertIsNone(book.answer(metric, now)[0])
                self.assertIsNotNone(book.answer(metric, now._replace(rects=second, resources={"沃土": list(second)}))[0])
        third = {"Z3": [0, 16, 8, 24]}
        self.write(metric, basis="查看第三框")
        self.book().absorb(self.now._replace(rects=third))
        ends = {**first, **third}
        now = self.now._replace(rects=ends, resources={"沃土": list(ends)})
        book = self.book()
        self.assertIsNotNone(book.answer(metric, now)[0])
        book.looked[1]["checked_by"] = "  程序自动填（zone_release）"
        self.assertIsNone(book.answer(metric, now)[0])

    def test_future_revision_is_rejected_even_for_authorized_group_c(self):
        skeleton = "infrastructure_skeleton_flags"
        self.write(skeleton, revision="8")
        later = _now({**self.snapshot, "revision": "8"}, since=6)
        self.book().absorb(later)
        book = self.book()
        self.assertFalse(checks._this_round(book.looked[-1], self.now._replace(since=6)))
        self.assertIsNone(book.answer(skeleton, self.now)[0])
        after = _now({**self.snapshot, "revision": "9"})
        self.assertIsNotNone(book.answer(skeleton, after)[0])

    def test_current_water_verdict_requires_readable_water_identity(self):
        self.write(checks.WATER)
        self.book().absorb(self.now)
        self.assertIsNotNone(self.book().answer(checks.WATER, self.now)[0])
        for water in (None, "changed water infrastructure"):
            with self.subTest(water=water):
                self.assertIsNone(self.book().answer(checks.WATER, self.now._replace(water=water))[0])

    def test_preflight_asks_for_traffic_with_no_positive_jam_evidence(self):
        unknown = deepcopy(self.snapshot)
        del unknown["vehicles"]["queueHeads"]
        jammed = deepcopy(self.snapshot)
        jammed["traffic"]["bottlenecks"]["count"] = 1
        for snapshot, asks in ((self.snapshot, True), (unknown, True), (jammed, False)):
            with self.subTest(asks=asks, vehicles=snapshot["vehicles"]):
                metrics = {item["metric"] for item in checks.to_look(snapshot, _now(snapshot), self.book())}
                self.assertEqual(checks.TRAFFIC in metrics, asks)

    def test_filled_table_reports_current_review_without_clearing_a_severe_water_issue(self):
        self.write(checks.TRAFFIC, checks.WATER)
        book = self.book()
        book.absorb(self.now)
        filler = checks.Filler(self.snapshot, self.now, book, "unlimited", [], 0)
        issue = {"code": "SEWAGE_BACKUP", "severity": "critical", "detail": "污水倒灌"}
        with patch.object(checks.audit_city_systems, "audit", return_value={"issues": [issue]}):
            table = filler([{"metric": checks.TRAFFIC}, {"metric": checks.WATER}])
        self.assertEqual(table["snapshot_id"], self.now.snapshot_id)
        traffic, water = table["items"]
        self.assertEqual((traffic["conclusion"], traffic["checked_by"], traffic["proxy"]), (checks.FINE, "主控", False))
        self.assertEqual((water["conclusion"], water["checked_by"], water["proxy"]), (checks.BAD, checks.PROGRAM, True))

    def test_invalid_latest_ledger_leaves_the_filled_table_open(self):
        self.write(checks.TRAFFIC)
        self.book().absorb(self.now)
        book = self.book()
        genuine, _ = book.answer(checks.TRAFFIC, self.now)
        book.looked.append({**genuine, "checked_by": "  程序自动填（zone_release）"})
        filler = checks.Filler(self.snapshot, self.now, book, "unlimited", [], 0)
        with patch.object(checks.audit_city_systems, "audit", return_value={"issues": []}):
            row, = filler([{"metric": checks.TRAFFIC}])["items"]
        self.assertEqual((row["conclusion"], row["checked_by"], row["proxy"]), (checks.OPEN, "", None))
        self.assertEqual([item["metric"] for item in filler.missing], [checks.TRAFFIC])


class ManualAuditFileTests(unittest.TestCase):
    def test_manual_table_rejects_non_text_but_keeps_program_proxy_rows(self):
        parse = checks.run_audit._manual_file
        row = {"metric": checks.TRAFFIC, "conclusion": checks.BAD, "revision": "7", "proxy": True,
               "basis": "  读到交通异常  ", "checked_by": "  程序自动填（zone_release）  "}
        for invalid, expected in (({"basis": True, "checked_by": True}, "basis,checked_by"),
                                  ({"basis": " \t"}, "basis"), ({"checked_by": " \t"}, "checked_by")):
            with self.subTest(invalid=invalid):
                records, errors = parse({"save_id": "city", "items": [{**row, **invalid}]}, save_id="city", revision="7")
                self.assertEqual(records, {})
                self.assertEqual(errors, [f"MANUAL_FILE_MISSING_FIELD:{checks.TRAFFIC}:{expected}"])
        for conclusion, actor in ((checks.BAD, checks.PROGRAM), (checks.FINE, "程序沿用（原核对人：主控）")):
            with self.subTest(conclusion=conclusion):
                records, errors = parse({"save_id": "city", "items": [{**row, "conclusion": conclusion, "checked_by": actor}]},
                                        save_id="city", revision="7")
                self.assertEqual(errors, [])
                self.assertEqual(records[checks.TRAFFIC]["checked_by"], actor)
                self.assertIs(records[checks.TRAFFIC]["proxy"], True)


if __name__ == "__main__":
    unittest.main()
