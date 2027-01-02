"""守卫对施工执行器开放的口子：预演路由、持锁回读、错误正文带回，以及划区门禁没有因此走漏。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard as bg  # noqa: E402
from work_order_lock import WorkOrderLock  # noqa: E402

# 第一批真预演对应的原路由，照接口约定抄录，不从被测代码取。
PREVIEWED = ("/build/place", "/build/place/roadside", "/build/place/shoreline", "/build/road", "/build/road/connect",
             "/build/road/replace", "/build/net/replace", "/build/upgrade", "/build/demolish", "/build/zone", "/build/network",
             "/build/district", "/transit/stops/place", "/transit/lines/create", "/transit/routes/create")
# 0.9.0-searoc.7/.8 增加的预演与读写路由，照桥源码的路由表抄录。
PREVIEWED += ("/build/junction", "/build/specialized-area", "/build/building-upgrade", "/build/rebuild",
              "/transit/work-routes/create")
NEW_READS = ("/buildings/net-ports", "/buildings/policies", "/buildings/service-districts", "/buildings/upgrades",
             "/buildings/work-areas", "/city/companies", "/city/dev-tree", "/city/road-condition",
             "/city/road-upgrades", "/city/service-vehicles", "/city/taxes/detail", "/city/telecom",
             "/city/traffic-routes", "/city/water-samples", "/transit/work-routes")
NEW_WRITES = ("/build/building-upgrade", "/build/building-upgrade/remove", "/build/rebuild",
              "/buildings/historical/set", "/buildings/policies/set", "/buildings/service-districts/set",
              "/city/dev-tree/buy", "/city/taxes/detail/set", "/transit/work-routes/create",
              "/transit/work-routes/delete")


class WorkOrderGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lock_path = Path(temp.name) / "work-order.lock"
        self.summary = Path(temp.name) / "audit_summary.json"

    def lock(self) -> WorkOrderLock:
        return WorkOrderLock(owner="builder-ops", save_id="s", run_id="r", wo_id="w", synthetic=False, revision=2,
                             lock_path=self.lock_path)

    def authorize(self, method: str, path: str, token: str | None = None, role: str = "builder-ops", **extra) -> dict:
        return bg.authorize_request(method, path, role=role, lock_token=token, lock_path=self.lock_path, environ={},
                                    audit_summary=self.summary, **extra)

    def denied(self, code: str, *args, **kwargs) -> None:
        with self.assertRaises(bg.BridgeGuardError) as caught:
            self.authorize(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_only_the_listed_previews_exist_and_need_the_lock(self):
        previews = {"/build/preview/" + route.removeprefix("/build/").removeprefix("/") for route in PREVIEWED}
        previews |= {"/build/preview/traffic/lanes", "/build/preview/traffic/signals", "/build/preview/zone/batch"}
        # 整批作业的预演另要绑定已批步骤，见 test_a_build_batch_…
        # 装饰和 Placemaker 的预演另要按正文绑定，见 test_decor_… 和 test_decor_placemaker
        self.assertEqual({p for p in bg.MUTATING_POST_PATHS if p.startswith("/build/preview")},
                         previews | {"/build/preview/batch", "/build/preview/decor/batch", "/build/preview/decor/remove",
                                     "/build/preview/placemaker"})
        with self.lock() as lock:
            for path in previews:
                self.assertTrue(self.authorize("POST", path + "?x=1", lock.token)["allowed"])
                self.denied("BRIDGE_LOCK_TOKEN_REQUIRED", "POST", path)
                self.denied("BRIDGE_ROLE_DENIED", "POST", path, lock.token, role="snapshot-analyst")
                self.denied("BRIDGE_METHOD_DENIED", "GET", path, lock.token)
            for path in ("/build/preview/grid", "/build/preview/district/reshape", "/build/preview/building-upgrade/remove",
                         "/build/preview", "/build/preview/zone/x", "/build/preview/terraform"):
                self.denied("BRIDGE_PATH_DENIED", "POST", path, lock.token)
            self.denied("BRIDGE_PATH_INVALID", "POST", "/build/preview/../zone?zone=EU", lock.token)

    DECOR_BODIES = {
        "/build/decor/batch": {"props": [{"op": "B1", "prefab": "GardenBench01", "x": 1.0, "z": 2.0, "rotation": 90.0}],
                               "surfaces": [{"op": "S1", "prefab": "Tiles Surface 01", "nodes": [[0, 0], [4, 0], [4, 4]]}]},
        "/build/decor/remove": {"items": [{"op": "B1", "index": 7, "version": 1, "prefab": "GardenBench01", "x": 1.0, "z": 2.0}]},
    }

    def test_decor_writes_only_send_the_exact_body_bound_to_this_lock_and_route(self):
        with self.lock() as lock:
            record = bg.validate_work_order_lock(lock.token, lock_path=self.lock_path)
            for apply_path, body in self.DECOR_BODIES.items():
                for path in (apply_path, "/build/preview/" + apply_path.removeprefix("/build/")):
                    bound = bg._decor_request(record, lock.token, path, body)
                    self.assertTrue(self.authorize("POST", path, lock.token, body=body, decor=bound)["allowed"])
                    self.denied("DECOR_NOT_BOUND", "POST", path, lock.token, body=body)  # 裸请求
                    self.denied("DECOR_NOT_BOUND", "POST", path, lock.token, decor=bound)  # 没有正文
                    self.denied("DECOR_NOT_BOUND", "POST", path, lock.token, body=json.dumps(body), decor=bound)
                    for query in ("?force=true", "?ignoreErrors=true"):
                        self.denied("DECOR_NOT_BOUND", "POST", path + query, lock.token, body=body, decor=bound)
                        rebound = bg._decor_request(record, lock.token, path + query, body)
                        self.denied("DECOR_NOT_BOUND", "POST", path + query, lock.token, body=body, decor=rebound)
                    for changed in self.tampered(body):
                        self.denied("DECOR_NOT_BOUND", "POST", path, lock.token, body=changed, decor=bound)
                    for other in bg.DECOR_PATHS - {path}:
                        self.denied("DECOR_NOT_BOUND", "POST", other, lock.token, body=body, decor=bound)
                    for stale in (bg._decor_request({**record, "revision": 3}, lock.token, path, body),
                                  bg._decor_request(record, "another-token", path, body), tuple(bound)):
                        self.denied("DECOR_NOT_BOUND", "POST", path, lock.token, body=body, decor=stale)
                    self.denied("BRIDGE_LOCK_TOKEN_MISMATCH", "POST", path, "another-token", body=body, decor=bound)
                    self.denied("BRIDGE_LOCK_TOKEN_REQUIRED", "POST", path, body=body, decor=bound)
                    self.denied("BRIDGE_ROLE_DENIED", "POST", path, lock.token, role="snapshot-analyst",
                                body=body, decor=bound)
                    self.denied("BRIDGE_METHOD_DENIED", "GET", path, lock.token)

    @staticmethod
    def tampered(body):
        """每件的每个字段各改一次，再加上增删件、多一个键。"""
        for key, rows in body.items():
            for index, row in enumerate(rows):
                for name, value in row.items():
                    changed = value + "x" if isinstance(value, str) else value + [[9, 9]] if isinstance(value, list) else value + 1
                    yield {**body, key: [*rows[:index], {**row, name: changed}, *rows[index + 1:]]}
                yield {**body, key: [*rows[:index], {**row, "y": 1}, *rows[index + 1:]]}
            yield {**body, key: [*rows, rows[0]]}
            yield {**body, key: []}
        yield {**body, "allowDemolish": True}

    def test_decor_readback_follows_the_other_read_only_routes(self):
        with self.lock() as lock:
            for role in ("snapshot-analyst", "carto-visual-inspector"):
                self.assertTrue(self.authorize("GET", "/city/decor?x0=0&z0=0&x1=8&z1=8", role=role)["allowed"])
            self.assertTrue(self.authorize("GET", "/city/decor", lock.token)["allowed"])
            self.denied("BRIDGE_ROLE_DENIED", "GET", "/city/decor")
            self.denied("BRIDGE_PATH_DENIED", "POST", "/city/decor", lock.token)

    def test_only_the_release_command_may_write_the_move_out_threshold(self):
        """市长 2027-01-01「同意」：开放离家门槛的写入，只准施工席用固定命令分批放人。"""
        path = "/city/households/move-out/set"
        with self.lock() as lock:
            self.assertTrue(self.authorize("POST", path + "?minFree=4004", lock.token, household_release=True)["allowed"])
            self.denied("BRIDGE_BUILD_SCOPE", "POST", path + "?minFree=4004", lock.token)
            for query in ("", "?minFree=0", "?minFree=4004&minFree=1", "?MINFREE=1&minFree=4004", "?minFree=4004&dryRun=true", "?minFree=%34"):
                self.denied("BRIDGE_BUILD_SCOPE", "POST", path + query, lock.token, household_release=True)
            self.denied("BRIDGE_ROLE_DENIED", "POST", path + "?minFree=4004", lock.token, role="snapshot-analyst", household_release=True)
            self.denied("BRIDGE_LOCK_TOKEN_REQUIRED", "POST", path + "?minFree=4004", household_release=True)
            self.denied("BRIDGE_PATH_DENIED", "POST", "/city/households/move-out?minFree=4004", lock.token, household_release=True)
        with WorkOrderLock(owner="builder-ops", save_id="s", run_id="r", wo_id="w", synthetic=True, revision=2, lock_path=self.lock_path) as lock:
            self.denied("BRIDGE_LOCK_SYNTHETIC", "POST", path + "?minFree=4004", lock.token, household_release=True)

    def test_candidate_bridge_routes_keep_the_read_and_write_split(self):
        for path in NEW_READS:
            for role in ("snapshot-analyst", "carto-visual-inspector"):
                self.assertTrue(self.authorize("GET", path, role=role)["allowed"])
        with self.lock() as lock:
            for path in NEW_WRITES:
                self.assertTrue(self.authorize("POST", path, lock.token)["allowed"])
                self.denied("BRIDGE_LOCK_TOKEN_REQUIRED", "POST", path)
                self.denied("BRIDGE_ROLE_DENIED", "POST", path, lock.token, role="snapshot-analyst")
                self.denied("BRIDGE_ROLE_DENIED", "GET", path, role="road-network-agent")
                self.denied("BRIDGE_METHOD_DENIED", "GET", path, role="snapshot-analyst")
            for path in NEW_READS:
                self.denied("BRIDGE_PATH_DENIED", "POST", path, lock.token)
            for path in ("/buildings/policies/set/x", "/city/dev-tree/sell", "/buildings"):
                self.denied("BRIDGE_PATH_DENIED", "POST", path, lock.token)
                self.denied("BRIDGE_PATH_DENIED", "GET", path, lock.token)

    def test_preview_zoning_is_open_but_real_zoning_still_needs_the_audit(self):
        with self.lock() as lock:
            self.assertTrue(self.authorize("POST", "/build/preview/zone?zone=EU&x1=0", lock.token)["allowed"])
            self.denied("BRIDGE_BUILD_SCOPE", "POST", "/build/zone?zone=EU&x1=0", lock.token)
            self.denied("BRIDGE_BUILD_SCOPE", "POST", "/build/zone?Zone=EU", lock.token)
            audit = {"save_id": "s", "revision": 2, "synthetic": False, "build_allowed": True, "build_scope": "NORMAL"}
            self.summary.write_text(json.dumps(audit), encoding="utf-8")
            self.assertTrue(self.authorize("POST", "/build/zone?zone=EU", lock.token)["allowed"])

    def test_approved_extraction_binds_exact_road_and_owner_without_unlocking_bare_requests(self):
        audit = {"save_id": "s", "revision": 2, "synthetic": False, "build_allowed": False,
                 "build_blockers": ["FORECAST_BREACHED"]}
        self.summary.write_text(json.dumps(audit), encoding="utf-8")
        route = "/build/specialized-area"
        place = {"op_id": "mine", "route": route, "params": {"type": "ore", "variant": "Ore Placeholder"},
                 "expect": {"kind": "extractor"}, "resolve": {"kind": "lot_road"}}
        area = {"op_id": "mine#area", "route": route, "params": {"points": "8,8;16,8;16,16"},
                "expect": {"kind": "extractor_area"}, "resolve": {"kind": "extractor"}}
        placing = route + "?type=ore&variant=Ore+Placeholder&road=3%3A2&side=left&t=0.5"
        shaping = route + "?points=8%2C8%3B16%2C8%3B16%2C16&building=5%3A3"
        with self.lock() as lock:
            record = bg.validate_work_order_lock(lock.token, lock_path=self.lock_path)
            scope = bg._plan_zone_scope(record, [place, area], frozenset({"mine", "mine#area"}), lock.token)
            self.denied("BRIDGE_BUILD_SCOPE", "POST", placing, lock.token,
                        plan_zone=bg._PlanZoneRequest(scope, "mine", placing))
            scope = bg._bind_plan_zone_resolution(scope, "mine", {"road": "3:2", "side": "left", "t": 0.5})
            scope = bg._bind_plan_zone_resolution(scope, "mine#area", {"building": "5:3"})
            for op, target in (("mine", placing), ("mine#area", shaping)):
                for path in (target, target + "&dryRun=true"):
                    self.assertTrue(self.authorize("POST", path, lock.token,
                                                   plan_zone=bg._PlanZoneRequest(scope, op, path))["allowed"])
                    self.denied("BRIDGE_BUILD_SCOPE", "POST", path, lock.token)
            for op, target in (("mine", placing.replace("3%3A2", "3%3A1")),
                               ("mine", placing + "&side=right"), ("mine", placing.replace("ore&", "oil&")),
                               ("mine#area", shaping.replace("5%3A3", "5%3A2")),
                               ("mine#area", shaping.replace("16%2C16", "16%2C24")), ("other-owner", shaping),
                               ("mine", placing + "&dryRun=true&allowDemolish=true")):
                self.denied("BRIDGE_BUILD_SCOPE", "POST", target, lock.token,
                            plan_zone=bg._PlanZoneRequest(scope, op, target))
            self.ledger({"kind": "restore", "slot": "pre_wo_slot_2"})
            self.denied("BRIDGE_ROLLBACK_BLOCKED", "POST", placing, lock.token,
                        plan_zone=bg._PlanZoneRequest(scope, "mine", placing))
            self.ledger()
        with self.lock() as lock:
            self.denied("BRIDGE_BUILD_SCOPE", "POST", shaping, lock.token,
                        plan_zone=bg._PlanZoneRequest(scope, "mine#area", shaping))

    def test_approved_commerce_does_not_admit_office_or_housing_without_an_audit(self):
        route = "/build/zone"
        zones = ["EU Commercial Low", "Office Low", "EU Residential Low"]
        steps = [{"op_id": zone, "route": route, "params": {"zone": zone, "x1": 8},
                  "expect": {"kind": "zone", "zone": zone}} for zone in zones]
        with self.lock() as lock:
            record = bg.validate_work_order_lock(lock.token, lock_path=self.lock_path)
            scope = bg._plan_zone_scope(record, steps, frozenset(zones), lock.token)
            where = route + "?zone=EU+Commercial+Low&x1=8"
            self.assertTrue(self.authorize("POST", where, lock.token,
                                           plan_zone=bg._PlanZoneRequest(scope, zones[0], where))["allowed"])
            for where, op in ((where.replace("x1=8", "x1=0"), zones[0]),
                              (route + "?zone=Office+Low&x1=8", zones[1]),
                              (route + "?zone=EU+Residential+Low&x1=8", zones[2])):
                self.denied("BRIDGE_BUILD_SCOPE", "POST", where, lock.token,
                            plan_zone=bg._PlanZoneRequest(scope, op, where))

    def test_approved_towers_and_housing_need_only_build_allowed_waived(self):
        """市长 2027-01-01「去掉限制」「不等体检」「直接划」（混合住宅）：已批方案里的高层办公和住宅不等 build_allowed，别的照旧。"""
        route = "/build/zone"
        waived = ["Office High", "EU Residential High", "EU Residential Medium Row", "CN Residential Low 02",
                  "EU Residential Mixed", "EU Residential Mixed Old Town"]
        others = ["Office Low", "CN Residential LowRent"]
        steps = [{"op_id": zone, "route": route, "params": {"zone": zone, "x1": 8},
                  "expect": {"kind": "zone", "zone": zone}} for zone in waived + others]
        red = {"save_id": "s", "revision": 2, "synthetic": False, "build_allowed": False, "build_scope": "NORMAL"}
        with self.lock() as lock:
            record = bg.validate_work_order_lock(lock.token, lock_path=self.lock_path)
            scope = bg._plan_zone_scope(record, steps, frozenset(waived + others), lock.token)

            def ask(zone, x1=8):
                path = f"{route}?zone={zone.replace(' ', '+')}&x1={x1}"
                return path, bg._PlanZoneRequest(scope, zone, path)
            self.summary.write_text(json.dumps(red), encoding="utf-8")
            for zone in waived:
                path, bound = ask(zone)
                self.assertTrue(self.authorize("POST", path, lock.token, plan_zone=bound)["allowed"])
                self.denied("BRIDGE_BUILD_SCOPE", "POST", path, lock.token)  # 没绑方案步骤的裸请求
                path, bound = ask(zone, x1=0)
                self.denied("BRIDGE_BUILD_SCOPE", "POST", path, lock.token, plan_zone=bound)
            for zone in others:
                path, bound = ask(zone)
                self.denied("BRIDGE_BUILD_SCOPE", "POST", path, lock.token, plan_zone=bound)
            for wrong in ({"build_scope": "LIFELINES_FIRST"}, {"revision": 1}, {"save_id": "other"}):
                self.summary.write_text(json.dumps({**red, **wrong}), encoding="utf-8")
                for zone in waived:
                    path, bound = ask(zone)
                    self.denied("BRIDGE_BUILD_SCOPE", "POST", path, lock.token, plan_zone=bound)

    def test_a_zone_batch_passes_only_when_every_row_is_an_approved_step(self):
        route, names = "/build/zone/batch", {"A": "EU Commercial Low", "B": "Industrial Manufacturing", "H": "EU Residential Low", "O": "Office Low"}
        steps = [{"op_id": op, "route": "/build/zone", "params": {"zone": zone, "x1": n * 8.0, "z1": 0.0, "x2": n * 8.0 + 8, "z2": 8.0},
                  "expect": {"kind": "zone", "zone": zone}} for n, (op, zone) in enumerate(names.items())]
        row = {op: {"op": op, "zone": zone, "x0": n * 8.0, "z0": 0.0, "x1": n * 8.0 + 8, "z1": 8.0} for n, (op, zone) in enumerate(names.items())}
        red = {"save_id": "s", "revision": 2, "synthetic": False, "build_allowed": False, "build_scope": "NORMAL"}
        with self.lock() as lock:
            record = bg.validate_work_order_lock(lock.token, lock_path=self.lock_path)
            scope = bg._plan_zone_scope(record, steps, frozenset(names), lock.token)

            def ask(*rows, ops=None, target=route, body=None):
                ops = tuple(r["op"] for r in rows) if ops is None else ops
                return {"body": {"zones": list(rows)} if body is None else body, "plan_zone": bg._PlanZoneRequest(scope, ops, target)}
            good = ask(row["A"], row["B"])
            self.assertEqual(bg.zone_batch_body(steps[:2]), good["body"])
            self.assertTrue(self.authorize("POST", route, lock.token, **good)["allowed"])
            self.assertTrue(self.authorize("POST", route, lock.token, **ask(row["B"]))["allowed"])
            a, b = row["A"], row["B"]
            for name, extra in (
                    ("改坐标", ask(a, {**b, "x1": 24.0})), ("改分区", ask(a, {**b, "zone": "EU Commercial Low"})),
                    ("换编号", ask(a, {**b, "op": "A2"})), ("编号重复", ask(a, a)), ("多一项没批的", ask(a, b, {**b, "op": "X"})),
                    ("多带字段", ask(a, {**b, "force": True})), ("坐标写成文字", ask({**a, "x0": "0.0"})), ("低密办公", ask(a, row["O"])),
                    ("正文和绑定的编号不同", ask(a, ops=("A", "B"))), ("空批", ask()), ("正文是文字", ask(body=json.dumps(good["body"]), ops=("A", "B"))),
                    ("裸请求", {"body": good["body"]})):
                with self.subTest(name):
                    self.denied("BRIDGE_BUILD_SCOPE", "POST", route, lock.token, **extra)
            self.denied("BRIDGE_BUILD_SCOPE", "POST", route + "?x=1", lock.token, **good)
            # 含住宅的批次：体检的采集照旧核，只免 build_allowed。
            self.denied("BRIDGE_BUILD_SCOPE", "POST", route, lock.token, **ask(a, row["H"]))
            self.summary.write_text(json.dumps(red), encoding="utf-8")
            self.assertTrue(self.authorize("POST", route, lock.token, **ask(a, row["H"]))["allowed"])
            self.denied("BRIDGE_BUILD_SCOPE", "POST", route, lock.token, body=good["body"])  # 裸请求仍要 build_allowed
            self.summary.write_text(json.dumps({**red, "build_allowed": True}), encoding="utf-8")
            self.assertTrue(self.authorize("POST", route, lock.token, body=good["body"])["allowed"])
            self.summary.unlink()
            self.denied("BRIDGE_LOCK_TOKEN_MISMATCH", "POST", route, "other", **good)
        with self.lock() as lock:
            self.denied("BRIDGE_BUILD_SCOPE", "POST", route, lock.token, **good)  # 换过的锁

    def test_a_build_batch_of_road_line_and_terrain_steps_keeps_the_approved_values(self):
        """换路、升级、线路设置只放开现场编号和朝向；地形的刷点、标高、刷子全由批准的步骤定。"""
        points = [[float(x), 0.0, 104.0] for x in range(70)]
        steps = [{"op_id": "T1", "route": "/build/terraform", "params": {"points": points, "size": 32.0, "strength": 1.0, "frames": 30}, "expect": {"kind": "terrain"}},
                 {"op_id": "RW", "route": "/build/road/replace", "params": {"prefab": "Medium Road"}, "expect": {"kind": "roadwork_replace"}},
                 {"op_id": "UP", "route": "/build/upgrade", "params": {"upgrades": "trees", "side": "both"}, "expect": {"kind": "upgrade"}},
                 {"op_id": "L#fare", "route": "/transit/lines/policies/set", "params": {}, "expect": {"kind": "line_setting", "setting": "fare", "value": 5}},
                 {"op_id": "L#schedule", "route": "/transit/lines/policies/set", "params": {}, "expect": {"kind": "line_setting", "setting": "schedule", "value": "day"}}]
        entity = (("index", "40"), ("version", "1"))
        items = (bg.BuildBatchItem("T1"), bg.BuildBatchItem("RW", (("roads", "7:1"), ("invert", "false"))),
                 bg.BuildBatchItem("UP", (*entity, ("side", "both"))), bg.BuildBatchItem("L#fare", entity))
        with self.lock() as lock:
            record = bg.validate_work_order_lock(lock.token, lock_path=self.lock_path)
            scope = bg._plan_batch_scope(record, steps, frozenset(step["op_id"] for step in steps), lock.token)
            body = bg.build_batch_body("j", 5, scope, items)
            self.assertEqual([(row["id"], row.get("params"), len(row.get("body", {}).get("points", []))) for row in body["items"]], [
                ("T1/1", None, 64), ("T1/2", None, 6), ("RW", {"prefab": "Medium Road", "roads": "7:1", "invert": "false"}, 0),
                ("UP", {"upgrades": "trees", "side": "both", "index": "40", "version": "1"}, 0),
                ("L#fare", {"name": "Route Ticket Price", "active": "true", "adjustment": "5", "index": "40", "version": "1"}, 0)])
            self.assertNotIn("L#schedule", {step.op_id for step in scope.steps})  # 要发两次请求，走单件

            def ask(sent, given=items):
                return {"body": sent, "plan_batch": bg._PlanBatchRequest(scope, given)}
            self.assertTrue(self.authorize("POST", "/build/batch", lock.token, **ask(body))["allowed"])
            for name, n, path, value in (("挪一个刷点", 0, ("body", "points", 3, 0), 9.5), ("改标高", 1, ("body", "points", 0, 2), 105.0),
                                         ("换刷子", 0, ("body", "size"), 64.0), ("换路型", 2, ("params", "prefab"), "Large Road"),
                                         ("改票价", 4, ("params", "adjustment"), "50")):
                with self.subTest(name):
                    sent = json.loads(json.dumps(body))
                    spot = sent["items"][n]
                    for key in path[:-1]:
                        spot = spot[key]
                    spot[path[-1]] = value
                    self.denied("BRIDGE_BUILD_SCOPE", "POST", "/build/batch", lock.token, **ask(sent))
            one_side = (*items[:2], bg.BuildBatchItem("UP", (*entity, ("side", "left"))), items[3])
            self.denied("BRIDGE_BUILD_SCOPE", "POST", "/build/batch", lock.token, **ask(bg.build_batch_body("j", 5, scope, one_side), one_side))
            self.denied("BRIDGE_PATH_DENIED", "POST", "/build/terraform", lock.token, body=body["items"][0]["body"])  # 单件地形请求照旧不放行

    def test_a_build_batch_passes_only_when_every_item_is_an_approved_step(self):
        """编号、次序、路由、参数都要和选中的已批步骤相同；现场解析的参数名由步骤决定，放行拆除必须带清单。"""
        steps = [{"op_id": "F1", "route": "/build/place", "params": {"prefab": "School", "x": 8.0, "z": 16.0}, "expect": {"kind": "building"}},
                 {"op_id": "W1", "route": "/build/building-upgrade", "params": {"upgrade": "Wing"}, "expect": {"kind": "building_upgrade"}},
                 {"op_id": "Z1", "route": "/build/zone", "params": {"zone": "EU Commercial Low"}, "expect": {"kind": "zone", "zone": "EU Commercial Low"}},
                 {"op_id": "T1", "route": "/build/traffic/lanes", "params": {}, "expect": {"kind": "traffic_control"}}]
        item, host = bg.BuildBatchItem, (("index", "40"), ("version", "1"))
        body = {"job": "j", "expectFrame": 5, "items": [
            {"id": "F1", "route": "/build/place", "params": {"prefab": "School", "x": "8.0", "z": "16.0", "allowDemolish": "true"},
             "demolish": [{"index": 7, "version": 2}]},
            {"id": "W1", "route": "/build/building-upgrade", "params": {"upgrade": "Wing", "index": "40", "version": "1"}}]}
        items = (item("F1", demolish=((7, 2),), allow_demolish=True), item("W1", host))
        route, preview = "/build/batch", "/build/preview/batch"
        with self.lock() as lock:
            record = bg.validate_work_order_lock(lock.token, lock_path=self.lock_path)
            scope = bg._plan_batch_scope(record, steps, frozenset(step["op_id"] for step in steps), lock.token)

            def ask(given=items, sent=body):
                return {"body": sent, "plan_batch": bg._PlanBatchRequest(scope, given)}

            def changed(n, **fields):
                return {**body, "items": [{**row, **fields} if i == n else row for i, row in enumerate(body["items"])]}
            self.assertEqual(bg.build_batch_body("j", 5, scope, items), body)
            self.assertTrue(self.authorize("POST", route, lock.token, **ask())["allowed"])
            plain = (item("F1"), item("W1", host))
            self.assertTrue(self.authorize("POST", preview, lock.token, **ask(plain, bg.build_batch_body("j", 5, scope, plain)))["allowed"])
            bare = {key: value for key, value in body["items"][0].items() if key != "demolish"}
            for name, extra in (
                    ("改一个参数", ask(sent=changed(0, params={**body["items"][0]["params"], "x": "9.0"}))),
                    ("换主体", ask(sent=changed(1, params={**body["items"][1]["params"], "index": "41"}))),
                    ("换路由", ask(sent=changed(0, route="/build/place/shoreline"))),
                    ("换次序", ask(sent={**body, "items": body["items"][::-1]})), ("多一件", ask(sent={**body, "items": body["items"] * 2})),
                    ("编号重复", ask((items[0],) * 2, {**body, "items": body["items"][:1] * 2})),
                    ("少拆除清单", ask(sent={**body, "items": [bare, body["items"][1]]})), ("多带字段", ask(sent={**body, "force": True})),
                    ("帧号写成文字", ask(sent={**body, "expectFrame": "5"})), ("裸请求", {"body": body})):
                with self.subTest(name):
                    self.denied("BRIDGE_BUILD_SCOPE", "POST", route, lock.token, **extra)
            for name, given, at in (("放行拆除却没有清单", (item("F1", allow_demolish=True),), route), ("缺现场参数", (item("W1"),), route),
                                    ("多现场参数", (item("F1", host),), route), ("预演带拆除", items, preview),
                                    ("倒着来", items[::-1], route)):
                with self.subTest(name):
                    self.denied("BRIDGE_BUILD_SCOPE", "POST", at, lock.token, **ask(given, bg.build_batch_body("j", 5, scope, given)))
            self.assertEqual({step.op_id for step in scope.steps}, {"F1", "W1"})  # 划区、交通控制不进整批作业
            self.assertTrue(self.authorize("GET", "/build/batch/status?job=j", role="snapshot-analyst")["allowed"])
            self.assertTrue(self.authorize("POST", "/build/batch/cancel?job=j", lock.token)["allowed"])
            self.ledger({"kind": "restore", "slot": "pre_wo_slot_2"})
            self.denied("BRIDGE_ROLLBACK_BLOCKED", "POST", route, lock.token, **ask())
            self.ledger()
        with self.lock() as lock:
            self.denied("BRIDGE_BUILD_SCOPE", "POST", route, lock.token, **ask())  # 换过的锁

    def ledger(self, pending=None, floor: int = 0) -> None:
        path = self.lock_path.parent / "rollback" / "ledger.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"cities": {"s|false": {"session_guid": "g", "revision_floor": floor}}, "slots": {},
                                    "pending": pending, "history": []}), encoding="utf-8")

    def test_batch_archive_is_bound_to_exact_pending_save_and_current_order(self):
        name = "post-wo-r2-f12345-20261228102618000000"
        path = f"/game/save?name={name}"
        record = {"save_id": "s", "run_id": "r", "wo_id": "w", "synthetic": False, "revision": 2}
        pending = {"kind": "save", "archive": True, "slot": name, "record": record}
        with self.lock() as lock:
            self.denied("BRIDGE_ROLLBACK_ONLY", "POST", path, lock.token)
            self.denied("BRIDGE_ROLLBACK_BLOCKED", "POST", path, lock.token, rollback=True)
            self.ledger(pending)
            self.assertTrue(self.authorize("POST", path, lock.token, rollback=True)["allowed"])
            self.denied("BRIDGE_ROLLBACK_BLOCKED", "POST", "/build/road?x=1", lock.token)
            for query in (f"name={name}&name=", f"name=other&name={name}", f"name={name}&x=1", f"Name={name}",
                          f"name={name.upper()}", f"name=some%2F{name}", f"name={name}."):
                for rollback in (True, False):
                    self.denied("BRIDGE_ROLLBACK_ONLY", "POST", f"/game/save?{query}", lock.token, rollback=rollback)
            for changes in ({"archive": False}, {"slot": "pre_wo_slot_1"},
                            *({"record": {**record, key: value}} for key, value in
                              (("save_id", "s2"), ("run_id", "r2"), ("wo_id", "w2"), ("synthetic", 0), ("revision", 3)))):
                self.ledger({**pending, **changes})
                self.denied("BRIDGE_ROLLBACK_BLOCKED", "POST", path, lock.token, rollback=True)

    def test_loading_and_baseline_slots_belong_to_the_rollback_script(self):
        managed = ["/game/load?slot=pre_wo_slot_1", "/game/load?saveId=x", *(f"/game/save?{query}" for query in (
            "name=pre_wo_slot_1", "name=pre_wo_slot_5", "name=pre_restore_hold", "Name=pre_wo_slot_1", "name=PRE_WO_Slot_1",
            "name=pre_wo_slot_1.", "name=pre_wo_slot_1+", "name=x%2Fpre_wo_slot_1", "name=mine&name=pre_wo_slot_2"))]
        ordinary = ["/game/save", "/game/save?name=mine", "/game/save?name=pre_wo_slot_6", "/build/road?x=1"]
        with self.lock() as lock:
            for path in managed:
                with self.subTest(path):
                    self.denied("BRIDGE_ROLLBACK_ONLY", "POST", path, lock.token)
                    self.assertTrue(self.authorize("POST", path, lock.token, rollback=True)["allowed"])
                    self.denied("BRIDGE_ROLE_DENIED", "POST", path, lock.token, role="snapshot-analyst", rollback=True)
            for path in ordinary:
                with self.subTest(path):
                    self.assertTrue(self.authorize("POST", path, lock.token)["allowed"])
                    self.denied("BRIDGE_ROLLBACK_ONLY", "POST", path, lock.token, rollback=True)
            for rollback in (False, True):
                self.denied("BRIDGE_PATH_DENIED", "POST", "/game/new?mapId=1", lock.token, rollback=rollback)
        for path in managed[0], "/game/new?mapId=1":
            with self.assertRaises(SystemExit), patch("sys.stderr", io.StringIO()):  # 命令行没有这个参数
                bg.main(["--role", "builder-ops", "--method", "POST", "--path", path, "--rollback"])

    def test_writes_stop_while_a_rollback_is_unsettled_or_the_lock_is_from_an_abandoned_timeline(self):
        writes = ("/build/road?x=1", "/build/preview/road?x=1", "/game/save?name=mine", "/sim/run?hours=1")
        with self.lock() as lock:
            for name, ledger, allowed in (("没有台账", None, True), ("没有未定的操作", {}, True), ("号正好够", {"floor": 2}, True),
                                          ("号太旧", {"floor": 3}, False),
                                          ("未定的操作缺字段", {"pending": {}}, False),
                                          ("读档未定", {"pending": {"kind": "restore", "slot": "pre_wo_slot_1"}}, False)):
                if ledger is not None:
                    self.ledger(**ledger)
                for path in writes:
                    with self.subTest(name, path=path):
                        if allowed:
                            self.assertTrue(self.authorize("POST", path, lock.token)["allowed"])
                        else:
                            self.denied("BRIDGE_ROLLBACK_BLOCKED", "POST", path, lock.token)
                self.assertTrue(self.authorize("GET", "/state", lock.token)["allowed"])
            self.denied("BRIDGE_ROLLBACK_BLOCKED", "POST", bg.TERRAFORM_CANDIDATE_PATH, lock.token, terraform_candidate=True)

    def test_encoded_slash_is_data_in_the_query_but_never_in_the_path(self):
        with self.lock() as lock:
            for query in ("name=M1%2FM2", "name=M1%5cM2", "name=..%2f..%2Fbuild%2Fzone", "a=1&name=%2F%2F?x"):
                allowed = self.authorize("POST", "/transit/lines/create?" + query, lock.token)
                self.assertEqual((allowed["route"], allowed["path"]), ("/transit/lines/create", "/transit/lines/create?" + query))
            for target in ("/transit%2Flines/create?name=a", "/transit/lines%2f..%2fcreate", "/build%5Czone?x=1",
                           "/transit/lines/create%3Fname=a%2Fb", "/transit/lines/../../build/zone?a=%2F",
                           "/transit/lines/%2e%2e/create?a=%2F", "//host/transit/lines/create?a=%2F",
                           "/transit/lines/create?name=a%00", "/transit/lines/create?name=a%0D", "/transit/lines/create?name=a%0a",
                           "/transit/lines/create?name=a\\b", "/transit/lines/create#%2F"):
                with self.subTest(target=target), self.assertRaises(bg.BridgePathError):
                    self.authorize("POST", target, lock.token)
            # 双重编码在路径里解不出斜杠，仍不在白名单内；划区门禁也不受查询串里的斜杠影响。
            self.denied("BRIDGE_PATH_DENIED", "POST", "/transit%252Flines/create", lock.token)
            self.denied("BRIDGE_BUILD_SCOPE", "POST", "/build/zone?note=%2F&zone=EU", lock.token)

    def test_builder_reads_only_with_its_own_lock(self):
        self.denied("BRIDGE_ROLE_DENIED", "GET", "/city/road-graph")
        self.denied("BRIDGE_LOCK_NOT_HELD", "GET", "/city/road-graph", "stale-token")
        with self.lock() as lock:
            self.assertEqual(self.authorize("GET", "/city/road-graph?x=0", lock.token)["authorization"], "builder_locked_get")
            self.denied("BRIDGE_ROLE_DENIED", "GET", "/city/road-graph")
            self.denied("BRIDGE_LOCK_TOKEN_REQUIRED", "GET", "/city/road-graph", "")
            self.denied("BRIDGE_LOCK_TOKEN_MISMATCH", "GET", "/city/road-graph", "wrong")
            self.denied("BRIDGE_METHOD_DENIED", "GET", "/build/zone", lock.token)
            for role in ("road-network-agent", "redteam-auditor"):
                self.denied("BRIDGE_ROLE_DENIED", "GET", "/city/road-graph", lock.token, role=role)
        self.assertTrue(self.authorize("GET", "/city/outside-connections", role="snapshot-analyst")["allowed"])

    def test_error_body_comes_back_only_on_request(self):
        def opener(*_):
            refusal = io.BytesIO(b'{"error":"would_demolish"}')
            return Mock(open=Mock(side_effect=urllib.error.HTTPError("u", 409, "Conflict", {}, refusal)))

        with self.lock() as lock, patch.object(bg.urllib.request, "build_opener", opener):
            send = dict(role="builder-ops", lock_token=lock.token, lock_path=self.lock_path, environ={})
            with self.assertRaises(bg.BridgeTransportError) as caught:
                bg.guarded_request("POST", "/build/road/connect", **send)
            self.assertEqual((caught.exception.code, str(caught.exception)), ("BRIDGE_HTTP_ERROR", "bridge returned HTTP 409"))
            reply = bg.guarded_request("POST", "/build/road/connect", return_http_error=True, **send)
        self.assertEqual((reply["status"], reply["body"]), (409, '{"error":"would_demolish"}'))

    def test_command_line_shows_why_the_bridge_refused_and_still_fails(self):
        refused = {"status": 409, "body": '{"error":"not destroyed; nothing was built"}'}
        for reply, code, stream in ((refused, bg.BridgeTransportError.exit_code, "stderr"), ({"status": 200, "body": "{}"}, 0, "stdout")):
            with (self.subTest(reply["status"]), patch.object(bg, "guarded_request", return_value=reply),
                  patch("sys.stdout", new_callable=io.StringIO) as out, patch("sys.stderr", new_callable=io.StringIO) as err):
                self.assertEqual(bg.main(["--role", "builder-ops", "--method", "POST", "--path", "/build/road/connect", "--execute"]), code)
            shown = json.loads({"stdout": out, "stderr": err}[stream].getvalue())
            self.assertEqual(shown["body"], reply["body"])
            self.assertEqual(shown.get("error"), "BRIDGE_HTTP_ERROR" if code else None)


if __name__ == "__main__":
    unittest.main()
