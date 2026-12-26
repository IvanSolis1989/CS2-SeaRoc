import unittest

from test_plan_executor import ONEWAY, TOP_SEG, RoadworkCase, pe


class LocalTrafficCarryTests(RoadworkCase):
    def setUp(self):
        super().setUp()
        self.start(self.plan(self.work("replace", TOP_SEG, prefab=ONEWAY)))

    def mark(self, state):
        receipt = {"admission_sha256": "a" * 64}
        self.edit_order(lambda order: order["steps"][0].update(
            state=state, attempts=1, result={"local_traffic": receipt}))
        return receipt

    def test_ordinary_and_continuous_resume_stop_before_any_bridge_write(self):
        for state in ("sent", "unknown"):
            with self.subTest(state=state):
                self.mark(state)
                before = self.order()
                with self.assertRaises(pe.Halt) as halted:
                    pe.reopen(before, pe._Bridge("builder-ops", None, self.city))
                self.assertEqual(halted.exception.code, "LOCAL_TRAFFIC_UNSETTLED")
                out = self.run_order(brief=True, keep_going=True, wanted=lambda _: False)
                self.assertEqual(out["code"], "LOCAL_TRAFFIC_UNSETTLED", out)
                self.assertEqual(out["reason"]["op_id"], "RW1")
                self.assertEqual(self.city.posts, [])
                self.assertIn("RW1", self.verify()["missing"])
                self.assertEqual(self.order(), before)

    def test_compile_and_refresh_preserve_unsettled_receipt(self):
        receipt = self.mark("sent")
        self.next_revision()
        step = self.order()["steps"][0]
        self.assertEqual((step["state"], step["result"]["local_traffic"]), ("sent", receipt))

        self.write_plan(self.plan(self.work("replace", TOP_SEG, item_id="RENAMED", prefab=ONEWAY)))
        self.revision += 1
        self.audit()
        refreshed = pe.refresh(self.plan_path, None, [1], self.city.snapshot(self.revision))
        self.assertEqual(refreshed["recompiled"], [1], refreshed)
        orphan, = self.order()["orphaned"]
        self.assertEqual((orphan["op_id"], orphan["state"], orphan["result"]["local_traffic"]), ("RW1@r2", "sent", receipt))
        out = self.run_order()
        self.assertEqual(out["code"], "LOCAL_TRAFFIC_UNSETTLED", out)
        self.assertEqual(self.city.posts, [])


if __name__ == "__main__":
    unittest.main()
