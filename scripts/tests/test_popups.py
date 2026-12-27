"""Offline checks for the popup receipt when dismissal stops partway through."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import popups  # noqa: E402
from sim_hold import HoldError  # noqa: E402


HELD = {"forcedPause": "popup"}
IDLE = {"forcedPause": None}
MILESTONE = {"pendingMilestonePopup": {"index": 1, "version": 1}}
SIGNATURES = {"pendingSignaturePopups": 2}
DISMISS = call("POST", "/ui/popups/dismiss", {})
PAUSE = call("POST", "/sim/control", {"paused": True})


class PopupReceiptTests(unittest.TestCase):
    def setUp(self) -> None:
        sleep = patch.object(popups.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def bridge(self, reads: list[dict], replies: list[tuple[int, dict]]) -> SimpleNamespace:
        return SimpleNamespace(popups=[], read=Mock(side_effect=reads), call=Mock(side_effect=replies))

    def assert_counts(self, bridge: SimpleNamespace, milestones: int, signatures: int) -> None:
        receipt = popups.receipt(bridge)
        self.assertEqual(len(receipt["popups"]), 1)
        [record] = receipt["popups"]
        self.assertEqual((record["milestones"], record["signature_unlocks"]), (milestones, signatures))

    def test_unknown_popup_preserves_prior_success_without_another_write(self) -> None:
        status_reads = [{"simulation": HELD}] * popups.sim_hold.SETTLE_TRIES
        bridge = self.bridge([MILESTONE, {}, *status_reads], [(200, {})])
        with self.assertRaises(HoldError) as error:
            popups.clear(bridge, keep_paused=True, sim=HELD)
        self.assertEqual(error.exception.code, "POPUP_NEEDS_MAYOR")
        self.assertEqual(bridge.call.call_args_list, [DISMISS])
        self.assert_counts(bridge, 1, 0)

    def test_rejected_dismissal_preserves_only_the_prior_acknowledgment(self) -> None:
        bridge = self.bridge([MILESTONE, SIGNATURES], [(200, {}), (409, {"error": "busy"})])
        with self.assertRaises(HoldError) as error:
            popups.clear(bridge, keep_paused=True, sim=HELD)
        self.assertEqual(error.exception.code, "POPUP_NEEDS_MAYOR")
        self.assertEqual(bridge.call.call_args_list, [DISMISS, DISMISS])
        self.assert_counts(bridge, 1, 0)

    def test_failed_repause_preserves_all_acknowledged_dismissals(self) -> None:
        bridge = self.bridge([MILESTONE, SIGNATURES, {}, {"simulation": IDLE}],
                             [(200, {}), (200, {}), (409, {"error": "busy"})])
        with self.assertRaises(HoldError) as error:
            popups.clear(bridge, keep_paused=True, sim=HELD)
        self.assertEqual(error.exception.code, "GAME_NOT_PAUSED")
        self.assertEqual(bridge.call.call_args_list, [DISMISS, DISMISS, PAUSE])
        self.assert_counts(bridge, 1, 2)

    def test_success_returns_one_existing_receipt_and_idle_repeat_adds_nothing(self) -> None:
        bridge = self.bridge([MILESTONE, SIGNATURES, {}, {"simulation": IDLE}], [(200, {}), (200, {})])
        record = popups.clear(bridge, keep_paused=False, sim=HELD)
        self.assert_counts(bridge, 1, 2)
        self.assertIs(record, bridge.popups[0])
        self.assertIsNone(popups.clear(bridge, keep_paused=True, sim=IDLE))
        self.assertEqual(bridge.call.call_args_list, [DISMISS, DISMISS])
        self.assert_counts(bridge, 1, 2)

    def test_no_acknowledged_dismissal_creates_no_receipt(self) -> None:
        bridge = self.bridge([MILESTONE], [(409, {"error": "busy"})])
        with self.assertRaises(HoldError) as error:
            popups.clear(bridge, keep_paused=True, sim=HELD)
        self.assertEqual(error.exception.code, "POPUP_NEEDS_MAYOR")
        self.assertEqual(bridge.call.call_args_list, [DISMISS])
        self.assertEqual(popups.receipt(bridge), {})


if __name__ == "__main__":
    unittest.main()
