"""人工核验的快照绑定与按清单放地续跑。只用离线假桥。"""
from __future__ import annotations

import json
import re
from unittest.mock import patch

import test_zone_release as fixtures
from test_check_table import _snapshot as water_fixture


class ManualReviewCity(fixtures.ZoneCity):
    def run_for(self, frames):
        # 保留脚本推进的快进；人工等待中的游戏时钟由测试明确推进。
        if self.speed != 1:
            super().run_for(frames)


class ManualResumeTests(fixtures.ZoneCase):
    def build_review(self, *, two_batches=False, evening=False):
        self.city = ManualReviewCity()
        self.fixture_snapshot_verdicts = False
        self.build_city(frames=2, release={"evening_only": True} if evening else None)
        if two_batches:
            self.zone_list(["A000"], ["A001"])
        else:
            self.zone_list(["A000", "A001"])
        self.blind += [fixtures.check_table.TRAFFIC, fixtures.check_table.WATER]
        self.city.speed = 1

    def taken(self, revision):
        snapshot = super().taken(revision)
        snapshot[fixtures.city_facts.BLOCK] = water_fixture()[fixtures.city_facts.BLOCK]
        snapshot["state"]["session"] = self.city.session_stamp()
        return snapshot

    def raw_snapshot(self):
        return json.loads(self.raw.read_text(encoding="utf-8"))

    def asked(self):
        stopped = self.release()
        snapshot = self.raw_snapshot()
        reference = fixtures.check_table.snapshot_id(snapshot)
        self.assertEqual(stopped["code"], "NEEDS_MANUAL_CHECK", stopped)
        self.assertIn(f'"snapshot_id":"{reference}"', stopped["reason"])
        self.assertIn(f'"revision":"{snapshot["revision"]}"', stopped["reason"])
        self.assertTrue(stopped["simulation"]["released"], stopped)
        self.assertFalse(self.lock_path.exists())
        return snapshot, reference

    def confirm(self, snapshot, reference):
        for metric in (fixtures.check_table.TRAFFIC, fixtures.check_table.WATER):
            self.verdict(metric, revision=int(snapshot["revision"]), snapshot_id=reference, basis="核对当前游戏面板")

    def test_current_review_reaudits_same_snapshot_without_recording_it_twice(self):
        self.build_review()
        snapshot, reference = self.asked()
        self.assertEqual(self.zoned(), [])
        check = self.job().check()
        self.assertEqual(check["snapshot_id"], reference)
        self.assertTrue(any(reference in row["fix"] for row in check["problems"] if row["code"] == "NEEDS_MANUAL_CHECK"))
        self.confirm(snapshot, reference)
        self.city.frame += round(0.25 * fixtures.FPH)
        captured, registered, audited = len(self.captures), fixtures.bc.record_metrics.record.call_count, len(self.audits)

        result = self.release()

        self.assertEqual(result["code"], "LIST_DONE", result)
        self.assertEqual(len(self.captures), captured)
        self.assertEqual(fixtures.bc.record_metrics.record.call_count, registered)
        self.assertEqual(len(self.audits), audited + 1)
        self.assertEqual(self.audits[-1]["snapshot_id"], reference)
        self.assertEqual(len(self.baselines), 1)
        self.assertEqual(len(self.zoned()), 2)
        self.assertFalse(self.lock_path.exists())

    def test_pasting_the_empty_review_template_does_not_clear_the_gate(self):
        self.build_review()
        _, reference = self.asked()
        reason = self.last.state["stop"]["reason"]
        row = json.loads(re.search(r'模板 (\{[^{}]+\})', reason)[1])
        self.assertEqual((row["conclusion"], row["basis"], row["checked_by"]), ("未核", "", ""))
        path = self.plan_path.with_name("plan-a-verdicts.json")
        saved = json.loads(path.read_text(encoding="utf-8"))
        saved["items"].append(row)
        path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

        _, pending = self.asked()

        self.assertEqual(pending, reference)
        self.assertEqual(self.zoned(), [])

    def test_changed_layout_order_or_load_session_invalidates_prepared_review(self):
        for change in ("layout", "order", "session"):
            with self.subTest(change=change):
                self.setUp()
                self.build_review()
                snapshot, reference = self.asked()
                self.confirm(snapshot, reference)
                if change == "layout":
                    self.city.add_net("Small Road", [(700, 500), (740, 500)])
                elif change == "order":
                    path = self.last.order_path(1)
                    order = json.loads(path.read_text(encoding="utf-8"))
                    path.write_text(json.dumps({**order, "compiled_at": "2000-01-01T00:00:00Z"}), encoding="utf-8")
                else:
                    self.city.session["loadGeneration"] += 1

                _, fresh_id = self.asked()

                self.assertNotEqual(reference, fresh_id)
                self.assertEqual(self.zoned(), [])

    def test_same_revision_replacement_and_expiry_each_require_new_verdicts(self):
        for change in ("new_capture", "expired", "new_revision"):
            with self.subTest(change=change):
                self.setUp()
                self.build_review()
                snapshot, reference = self.asked()
                self.confirm(snapshot, reference)
                if change == "expired":
                    self.city.frame = snapshot["state"]["simulation"]["frameIndex"] + round(3 * fixtures.FPH)
                else:
                    replacement = {**self.taken(int(snapshot["revision"]) + (change == "new_revision")), "run_id": "different-collector"}
                    self.raw.write_text(json.dumps(replacement), encoding="utf-8")

                updated, new_reference = self.asked()

                self.assertNotEqual(reference, new_reference)
                self.assertEqual(self.zoned(), [])
                self.assertEqual(int(updated["revision"]) != int(snapshot["revision"]), change == "new_revision")
                self.confirm(updated, new_reference)
                self.assertEqual(self.release()["code"], "LIST_DONE")
                self.assertEqual(len(self.zoned()), 2)

    def test_later_batch_gets_its_own_snapshot_review(self):
        self.build_review(two_batches=True)
        first, first_id = self.asked()
        self.confirm(first, first_id)
        second, second_id = self.asked()
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(len(self.zoned()), 1)
        self.confirm(second, second_id)
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(len(self.zoned()), 2)

    def test_evening_release_waits_before_requesting_a_fresh_snapshot_review(self):
        self.build_review(evening=True)
        snapshot, reference = self.asked()
        self.assertGreater(len(self.captures), 1)
        self.assertGreaterEqual(int(self.last.seen["game_time"].split(" ")[-1].split(":")[0]), 19)
        self.confirm(snapshot, reference)
        self.assertEqual(self.release()["code"], "LIST_DONE")
        self.assertEqual(len(self.zoned()), 2)

    def test_resume_checks_current_water_outage_before_sending(self):
        self.build_review()
        snapshot, reference = self.asked()
        self.confirm(snapshot, reference)
        outages = fixtures.pe._outages
        with patch.object(fixtures.pe, "_outages", lambda bridge: {**outages(bridge), "no_water": 1}):
            result = self.release()
        self.assertEqual(result["code"], "STOP_LINE", result)
        self.assertEqual(self.zoned(), [])
        self.assertEqual(self.baselines, [])
