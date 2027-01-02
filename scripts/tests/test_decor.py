"""装饰整批放置：放不下的剔除、结果说不清只读回、现场已有的认账、撤除只撤自己放的。

假桥照桥路由约定回执；布局函数用桩。
"""
from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_guard  # noqa: E402
import decor  # noqa: E402
from work_order_lock import WorkOrderLock  # noqa: E402

APPLY, PREVIEW = bridge_guard.DECOR_PLACE_PATH, bridge_guard.DECOR_PLACE_PREVIEW_PATH
REMOVE, REMOVE_PREVIEW = bridge_guard.DECOR_REMOVE_PATH, bridge_guard.DECOR_REMOVE_PREVIEW_PATH
SQUARE = [[10, 10], [14, 10], [14, 14], [10, 14]]
BENCH = {"op": "B1", "prefab": "GardenBench01", "x": 1.0, "z": 2.0, "rotation": 90}
LAMP = {"op": "L1", "prefab": "GardenLight01", "x": 5.0, "z": 2.0}
TILES = {"op": "S1", "prefab": "Tiles Surface 01", "nodes": SQUARE}


class City:
    def __init__(self, paused: bool = False) -> None:
        self.entities: dict[int, dict] = {}
        self.next = 100
        self.speed = 0.0 if paused else 1.0
        self.capabilities = ["decorBatchV1"]
        self.posts: list[tuple[str, object]] = []
        self.bad: dict[str, list] = {}      # op → 预演里的错误
        self.rejected: set[str] = set()     # op → 静态检查回 400
        self.collide: tuple = ()            # 两件互相挡
        self.demolish = 0
        self.unattributed: list = []
        self.lose: str | None = None        # 这条路由没有回音
        self.applies = True                 # 没回音时游戏到底做没做
        self.guid = "g"                     # 打开的城市
        self.hide: dict[str, str] = {}      # op → 预演里“现有对象会被隐藏”的条目类型
        self.will_hide = 0
        self.cap: int | None = None         # 一个框里超过这么多件就截断
        self.reads: list[dict] = []         # /city/decor 的查询

    def add(self, kind: str, **row) -> dict:
        self.next += 1
        entity = {"entity": {"index": self.next, "version": 1}, "kind": kind, **row}
        if kind == "surface":
            entity["x"] = sum(p[0] for p in row["nodes"]) / len(row["nodes"])
            entity["z"] = sum(p[1] for p in row["nodes"]) / len(row["nodes"])
        self.entities[self.next] = entity
        return entity

    def sent(self, route: str) -> int:
        return sum(path == route for path, _ in self.posts)

    def __call__(self, *, method, url, body=None, **_):
        parts = urlsplit(url)
        path, query = parts.path, dict(parse_qsl(parts.query))
        data = json.loads(body) if body else None
        if method == "POST":
            self.posts.append((path, data))
        status, answer = self.route(path, query, data)
        if path == self.lose:
            self.lose = None
            raise bridge_guard.BridgeTransportError("BRIDGE_TIMEOUT", "断线")
        return {"status": status, "body": json.dumps(answer)}

    def route(self, path, query, data):
        if path == "/ping":
            return 200, {"capabilities": self.capabilities}
        if path == "/state":
            return 200, {"cityName": "c", "session": {"sessionGuid": self.guid},
                         "simulation": {"paused": self.speed == 0, "selectedSpeed": self.speed, "frameIndex": 7}}
        if path == "/sim/control":
            self.speed = float(query.get("speed", 0))
            return 200, {"paused": self.speed == 0}
        if path == "/sim/run":
            self.speed = float(query["speed"])
            return 200, {"targetFrame": 999}
        if path == "/build/tools/status":
            return 200, {"tools": [{"stage": "Idle"}]}
        if path == "/city/decor":
            self.reads.append(query)
            x0, z0, x1, z1 = (float(query[k]) for k in ("x0", "z0", "x1", "z1"))
            rows = {kind: [{k: v for k, v in e.items() if k != "kind"} for e in self.entities.values()
                           if e["kind"] == kind and (kind == "surface" or x0 <= e["x"] <= x1 and z0 <= e["z"] <= z1)]
                    for kind in ("prop", "surface", "tree")}
            cut = self.cap is not None and any(len(found) > self.cap for found in rows.values())
            answer = {"scene": "a", "frame": 7, "complete": not cut, "truncated": cut,
                      "props": rows["prop"], "surfaces": rows["surface"]}
            if query.get("trees") == "true":
                answer["trees"] = rows["tree"]
            return 200, answer
        if path in (PREVIEW, APPLY):
            return self.place(path, data)
        if path in (REMOVE, REMOVE_PREVIEW):
            return self.remove(path, data)
        raise AssertionError(path)

    def place(self, path, data):
        items = [("prop", i) for i in data.get("props", [])] + [("surface", i) for i in data.get("surfaces", [])]
        ops = {i["op"] for _, i in items}
        if ops & self.rejected:
            return 400, {"code": "DECOR_INVALID", "rejected": [{"op": o, "reason": "unknown_prefab"} for o in ops & self.rejected]}
        errors = {o: list(self.bad.get(o, [])) for o in ops}
        if self.collide and set(self.collide) <= ops:
            a, b = self.collide
            errors[a].append({"type": "OverlapExisting", "withOp": b})
            errors[b].append({"type": "OverlapExisting", "withOp": a})
        if path == PREVIEW:
            loose = self.unattributed + [{"type": t, "op": o} for o, t in self.hide.items() if o in ops]
            ok = not any(errors.values()) and not self.demolish and not loose and not self.will_hide
            return 200, {"applied": False, "verdict": "pass" if ok else "fail", "unchanged": {"status": "PASS"},
                         "willDemolish": {"count": self.demolish, "items": []}, "unattributed": loose,
                         "willHide": self.will_hide + sum(o in ops for o in self.hide),
                         "ops": [{"op": i["op"], "ok": not errors[i["op"]], "errors": errors[i["op"]]} for _, i in items]}
        if self.applies:
            for kind, item in items:
                self.add(kind, **{k: v for k, v in item.items() if k != "op"})
        return 200, {"placed": True, "ops": [{"op": i["op"], "present": True} for _, i in items]}

    def remove(self, path, data):
        if path == REMOVE_PREVIEW:
            return 200, {"applied": False, "verdict": "pass", "unchanged": {"status": "PASS"},
                         "willDemolish": {"count": self.demolish, "items": []}}
        if self.applies:
            for item in data["items"]:
                assert self.entities[item["index"]]["prefab"] == item["prefab"]
                del self.entities[item["index"]]
        return 200, {"removed": True, "ops": [{"op": i["op"], "gone": True} for i in data["items"]]}


class DecorTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        for target, name in ((decor, "RETRY_S"), (decor, "IDLE_S"), (decor.sim_hold, "SETTLE_S")):
            patcher = patch.object(target, name, 0)
            patcher.start()
            self.addCleanup(patcher.stop)
        lock = WorkOrderLock(owner="builder-ops", save_id="s", run_id="r", wo_id="w", synthetic=False, revision=2,
                             lock_path=self.home / "lock")
        self.token = lock.acquire()["token"]
        self.addCleanup(lock.release)
        self.city = City()
        self.saves = 0

    def file(self, props=(BENCH, LAMP), surfaces=(TILES,), approval="市长：铺吧") -> Path:
        path = self.home / "f.json"
        path.write_text(json.dumps({"schema": 1, "id": "isle-green", "approval": approval,
                                    "props": list(props), "surfaces": list(surfaces)}, ensure_ascii=False), encoding="utf-8")
        return path

    def baseline(self, token: str) -> dict:
        self.saves += 1
        return {"code": "SAVED", "slot": "pre_wo_slot_1"}

    def decor(self) -> decor.Decor:
        return decor.Decor(self.token, lock_path=self.home / "lock", log_dir=self.home / "logs",
                           transport=self.city, save_baseline=self.baseline)

    def rows(self) -> dict:
        return json.loads((self.home / "logs" / "isle-green.json").read_text(encoding="utf-8"))["saves"]["s"]["ops"]

    def states(self) -> dict:
        return {key: row["state"] for key, row in self.rows().items()}

    def test_place_saves_once_records_each_item_and_resumes(self):
        with patch.object(decor, "BATCH", 2):
            receipt = self.decor().place(self.file())
        self.assertEqual((receipt["ok"], receipt["placed"], receipt["dropped"], receipt["unknown"]), (True, 3, 0, 0))
        self.assertEqual((self.saves, self.city.sent(PREVIEW), self.city.sent(APPLY)), (1, 2, 2))
        self.assertEqual(self.states(), {"S1": "placed", "B1": "placed", "L1": "placed"})
        self.assertEqual(self.city.posts[-1][0], "/sim/run")  # 本来在跑，交还时放开
        self.assertEqual(self.rows()["B1"]["item"]["rotation"], 90)

    def test_paused_game_is_not_resumed(self):
        self.city = City(paused=True)
        receipt = self.decor().place(self.file())
        self.assertTrue(receipt["game"]["paused"])
        self.assertEqual((self.city.sent("/sim/run"), self.city.sent("/sim/control")), (0, 0))

    def test_placed_items_are_not_replayed(self):
        self.decor().place(self.file())
        before = (self.city.sent(APPLY), self.city.sent(PREVIEW), self.saves)
        receipt = self.decor().place(self.file())
        self.assertEqual((receipt["ok"], receipt["placed"], receipt["existing"]), (True, 0, 3))
        self.assertEqual((self.city.sent(APPLY), self.city.sent(PREVIEW), self.saves), before)
        self.assertEqual(len(self.city.entities), 3)

    def test_unfit_items_are_dropped_and_the_rest_placed(self):
        self.city.rejected = {"L1"}
        self.city.collide = ("B1", "B2")
        second = {**BENCH, "op": "B2", "x": 1.5}
        receipt = self.decor().place(self.file(props=(BENCH, second, LAMP)))
        self.assertEqual((receipt["ok"], receipt["placed"], receipt["dropped"]), (True, 2, 2))
        self.assertEqual(self.states(), {"S1": "placed", "B1": "dropped", "B2": "placed", "L1": "dropped"})
        dropped = json.loads(Path(receipt["dropped_file"]).read_text(encoding="utf-8"))["dropped"]
        self.assertEqual({row["op"] for row in dropped}, {"B1", "L1"})

    def test_preview_stops_after_six_rounds_without_sending(self):
        # 每轮只剔一件：后面每件都只和前一件相碰
        props = [{**LAMP, "op": f"p{i}", "x": float(i)} for i in range(8)]

        def place(path, data):
            items = data["props"]
            return 200, {"applied": False, "verdict": "fail", "unchanged": {"status": "PASS"},
                         "ops": [{"op": i["op"], "ok": n > 0, "errors": [] if n else [{"type": "x"}]} for n, i in enumerate(items)]}
        self.city.place = place
        receipt = self.decor().place(self.file(props=props, surfaces=()))
        self.assertEqual(receipt["halted"], ["PREVIEW_NOT_CLEAN"])
        self.assertEqual((self.city.sent(PREVIEW), self.city.sent(APPLY), receipt["dropped"]), (6, 0, 6))

    def test_demolition_or_unattributed_error_stops_without_sending(self):
        for field, value, code in (("demolish", 1, "PREVIEW_DEMOLITION"),
                                   ("unattributed", [{"type": "x"}], "PREVIEW_UNATTRIBUTED")):
            self.city = City()
            setattr(self.city, field, value)
            receipt = self.decor().place(self.file())
            self.assertEqual((receipt["ok"], receipt["halted"]), (False, [code]))
            self.assertEqual((self.city.sent(APPLY), self.city.entities), (0, {}))
            self.assertEqual(self.city.speed, 1.0)  # 现场没动，照常放开

    def test_no_reply_is_unknown_and_the_next_run_only_reads_back(self):
        self.city.lose = APPLY
        receipt = self.decor().place(self.file())
        self.assertEqual((receipt["ok"], receipt["code"], receipt["unknown"]), (False, "RESULT_UNKNOWN", 3))
        self.assertEqual(self.city.speed, 0.0)  # 结果未定保持暂停
        writes = len(self.city.posts)
        receipt = self.decor().place(self.file())
        self.assertEqual((receipt["code"], receipt["placed"], receipt["unknown"]), ("RECONCILED", 3, 0))
        self.assertEqual(len(self.city.posts), writes)
        self.assertEqual(len(self.city.entities), 3)

    def test_no_reply_and_nothing_built_waits_for_another_run(self):
        self.city.lose, self.city.applies = APPLY, False
        self.decor().place(self.file())
        writes = len(self.city.posts)
        receipt = self.decor().place(self.file())
        self.assertEqual((receipt["code"], receipt["dropped"], len(self.city.posts)), ("RECONCILED", 3, writes))
        self.city.applies = True
        self.assertEqual(self.decor().place(self.file())["placed"], 3)

    def test_an_item_that_shows_up_late_is_still_ours_to_remove(self):
        self.city.lose, self.city.applies = APPLY, False
        self.decor().place(self.file(props=(BENCH,), surfaces=()))
        self.decor().place(self.file(props=(BENCH,), surfaces=()))  # 读回没有
        self.city.add("prop", prefab="GardenBench01", x=1.0, z=2.0, rotation=90.0)
        self.decor().place(self.file(props=(BENCH,), surfaces=()))
        self.assertFalse(self.rows()["B1"]["adopted"])

    def test_refused_apply_places_nothing_and_is_not_unknown(self):
        def place(path, data, original=self.city.place):
            if path == APPLY:
                return 409, {"code": "DECOR_BLOCKED", "error": "operation blocked by game validation (x); nothing was changed",
                             "ops": [{"op": "B1", "ok": False, "errors": [{"type": "x"}]}]}
            return original(path, data)
        self.city.place = place
        receipt = self.decor().place(self.file())
        self.assertEqual((receipt["halted"], receipt["unknown"], receipt["dropped"]), (["PLACE_REFUSED"], 0, 1))
        self.assertEqual(self.states(), {"B1": "dropped"})

    def test_one_existing_object_satisfies_only_one_item(self):
        self.city.add("prop", prefab="gardenbench01", x=1.2, z=2.0, rotation=91.0)
        twin = {**BENCH, "op": "B2"}
        receipt = self.decor().place(self.file(props=(BENCH, twin), surfaces=()))
        self.assertEqual((receipt["existing"], receipt["placed"]), (1, 1))
        self.assertEqual([row["adopted"] for row in self.rows().values()], [True, False])

    def test_surface_matches_any_start_and_winding_and_tree_has_no_rotation(self):
        self.city.add("surface", prefab="Tiles Surface 01", nodes=[SQUARE[2], SQUARE[1], SQUARE[0], SQUARE[3]])
        self.city.add("tree", prefab="OakTree01", x=5.0, z=2.0, radius=1.0)
        receipt = self.decor().place(self.file(props=({**LAMP, "prefab": "OakTree01", "rotation": 45},)))
        self.assertEqual((receipt["existing"], self.city.sent(APPLY)), (2, 0))

    def test_remove_takes_back_only_what_this_file_placed(self):
        bystander = self.city.add("prop", prefab="GardenBench01", x=30.0, z=30.0, rotation=0.0)
        already = self.city.add("prop", prefab="GardenLight01", x=5.0, z=2.0, rotation=0.0)
        self.decor().place(self.file())
        receipt = self.decor().remove(self.file())
        self.assertEqual((receipt["ok"], receipt["removed"], receipt["kept_existing"]), (True, 2, 1))
        left = {entity["entity"]["index"] for entity in self.city.entities.values()}
        self.assertEqual(left, {bystander["entity"]["index"], already["entity"]["index"]})
        self.assertEqual(self.states(), {"S1": "removed", "B1": "removed", "L1": "placed"})
        self.assertEqual(self.decor().remove(self.file(), ["L1"])["removed"], 1)  # 点名才撤认账的件

    def test_remove_covers_an_item_whose_file_entry_was_moved(self):
        self.decor().place(self.file(props=(BENCH,), surfaces=()))
        moved = self.file(props=({**BENCH, "x": 20.0},), surfaces=())
        self.decor().place(moved)
        self.assertEqual(len(self.city.entities), 2)
        self.assertEqual(self.decor().remove(moved)["removed"], 2)
        self.assertEqual(self.city.entities, {})

    def test_remove_without_reply_is_read_back_not_resent(self):
        self.decor().place(self.file())
        self.city.lose = REMOVE
        self.assertEqual(self.decor().remove(self.file())["unknown"], 3)
        receipt = self.decor().remove(self.file())
        self.assertEqual((receipt["code"], receipt["removed"], self.city.sent(REMOVE)), ("RECONCILED", 3, 1))

    def test_remove_stops_on_extra_demolition(self):
        self.decor().place(self.file())
        self.city.demolish = 1
        receipt = self.decor().remove(self.file())
        self.assertEqual((receipt["halted"], self.city.sent(REMOVE), len(self.city.entities)),
                         (["REMOVE_PREVIEW_REFUSED"], 0, 3))

    def test_preview_command_sends_nothing_and_writes_the_drop_list(self):
        self.city.bad = {"L1": [{"type": "InWater"}]}
        receipt = self.decor().preview(self.file(approval=""))
        self.assertEqual((receipt["ok"], receipt["passed"], receipt["dropped"]), (True, 2, 1))
        self.assertEqual((self.city.sent(APPLY), self.saves), (0, 0))
        self.assertFalse((self.home / "logs" / "isle-green.json").exists())

    def test_status_and_scan_only_read(self):
        self.decor().place(self.file())
        writes = len(self.city.posts)
        receipt = self.decor().status(self.file())
        self.assertEqual((receipt["present"], receipt["missing"], receipt["ledger"]), (3, 0, {"placed": 3}))
        area = self.home / "a.json"
        area.write_text(json.dumps({"id": "isle-green", "polygon": SQUARE}), encoding="utf-8")
        reader = decor.Decor(None, log_dir=self.home / "logs", transport=self.city)
        receipt = reader.scan(area, self.home / "o.json")
        self.assertEqual((receipt["props"], receipt["surfaces"], receipt["trees"]), (2, 1, 0))
        self.assertEqual(len(self.city.posts), writes)

    def test_empty_approval_is_refused_before_any_request(self):
        for command in ("place", "remove"):
            with self.assertRaises(decor.Stop) as caught:
                getattr(self.decor(), command)(self.file(approval="  "))
            self.assertEqual(caught.exception.code, "APPROVAL_MISSING")
        self.assertEqual(self.city.posts, [])

    def test_bridge_without_the_capability_gets_no_write(self):
        self.city.capabilities = ["zoneBatch"]
        for command in ("place", "preview", "remove"):
            with self.assertRaises(decor.Stop) as caught:
                getattr(self.decor(), command)(self.file())
            self.assertEqual(caught.exception.code, "BRIDGE_NO_DECOR")
        self.assertEqual(self.city.posts, [])

    def test_layout_command_writes_a_decor_file_from_the_generator(self):
        stub = types.SimpleNamespace(layout=lambda area, obstacles: {"props": [LAMP], "surfaces": [], "notes": ["n"]})
        area = self.home / "a.json"
        area.write_text(json.dumps({"id": "isle-green", "style": "garden", "polygon": SQUARE}), encoding="utf-8")
        with patch.dict(sys.modules, {"decor_layout": stub}), patch("builtins.print"):
            self.assertEqual(decor.main(["layout", "--area", str(area), "--out", str(self.home / "out.json")]), 0)
        doc, items, _ = decor.load_doc(self.home / "out.json")
        self.assertEqual((doc["schema"], doc["approval"], [item["op"] for item in items]), (1, "", ["L1"]))

    # ------------------------------------------------------------ 复核意见的回归
    def book(self) -> Path:
        return self.home / "logs" / "isle-green.json"

    def test_damaged_ledger_falls_back_to_the_backup_and_keeps_ownership(self):
        self.decor().place(self.file())
        self.book().write_text('{"saves":', encoding="utf-8")
        receipt = self.decor().remove(self.file())
        self.assertIn("备份", receipt["ledger_note"])
        self.assertEqual((receipt["removed"], self.city.entities), (3, {}))

    def test_ledger_write_that_dies_leaves_the_old_file_whole(self):
        self.decor().place(self.file(props=(BENCH,), surfaces=()))
        backup = self.home / "logs" / "isle-green.json.bak"
        before = (self.book().read_bytes(), backup.read_bytes())
        with patch.object(decor.os, "fsync", side_effect=OSError("disk full")):
            receipt = self.decor().place(self.file())
        self.assertEqual((receipt["code"], self.city.sent(APPLY)), ("FILE_ERROR", 1))
        self.assertEqual((self.book().read_bytes(), backup.read_bytes()), before)

    def test_ledger_missing_a_key_has_an_error_code(self):
        self.book().parent.mkdir(parents=True)
        self.book().write_text(json.dumps({"id": "isle-green", "saves": {"s": {}}}), encoding="utf-8")
        with self.assertRaises(decor.Stop) as caught:
            self.decor().place(self.file())
        self.assertEqual(caught.exception.code, "LEDGER_BROKEN")

    def test_another_city_is_refused_before_anything_moves(self):
        self.city.lose, self.city.applies = APPLY, False
        self.decor().place(self.file())  # 留下未定件：读回也要先核对城市
        before, writes = self.book().read_bytes(), len(self.city.posts)
        self.city.guid = "other"
        for command in ("place", "remove"):
            with self.assertRaises(decor.Stop) as caught:
                getattr(self.decor(), command)(self.file())
            self.assertEqual(caught.exception.code, "CITY_MISMATCH")
        self.assertEqual((self.book().read_bytes(), len(self.city.posts)), (before, writes))

    def test_city_bound_in_the_rollback_ledger_is_checked_on_first_run(self):
        slots = {"cities": {"s|false": {"session_guid": "other", "city_name": "甲"}}}
        with patch.object(decor.work_order_lock, "read_ledger", return_value=slots), self.assertRaises(decor.Stop) as caught:
            self.decor().place(self.file())
        self.assertEqual((caught.exception.code, self.city.posts), ("CITY_MISMATCH", []))

    def test_empty_ops_is_an_error_not_everything(self):
        self.decor().place(self.file())
        for value in ("", ","):
            with patch.object(decor, "Decor", return_value=self.decor()), patch("builtins.print") as printed:
                code = decor.main(["remove", "--file", str(self.file()), "--token", "t", "--ops", value])
            self.assertEqual((code, json.loads(printed.call_args[0][0])["code"]), (2, "OPS_EMPTY"))
        self.assertEqual(len(self.city.entities), 3)

    def test_a_neighbour_of_the_same_kind_is_never_taken_for_ours(self):
        self.decor().place(self.file(props=(BENCH,), surfaces=()))
        self.city.entities.clear()
        other = self.city.add("prop", prefab="GardenBench01", x=1.4, z=2.0, rotation=90.0)
        self.assertEqual(self.decor().remove(self.file(props=(BENCH,), surfaces=()))["already_gone"], 1)
        self.decor().place(self.file(props=(BENCH,), surfaces=()))
        self.assertTrue(self.rows()["B1"]["adopted"])
        self.decor().remove(self.file(props=(BENCH,), surfaces=()))
        self.assertIn(other["entity"]["index"], self.city.entities)

    def test_trees_are_read_only_for_files_with_trees_and_truncation_splits_the_box(self):
        for i in range(8):
            self.city.add("prop", prefab="Rock", x=i * 100.0, z=2.0, rotation=0.0)
        self.city.cap = 3
        far = {**LAMP, "x": 700.0}
        self.assertTrue(self.decor().place(self.file(props=(BENCH, far), surfaces=()))["ok"])
        self.assertFalse(any("trees" in query for query in self.city.reads))
        self.assertGreater(len(self.city.reads), 3)
        self.city.reads.clear()
        self.decor().status(self.file(props=({**BENCH, "prefab": "OakTree01"},), surfaces=()))
        self.assertTrue(all(query.get("trees") == "true" for query in self.city.reads))

    def test_truncation_at_the_smallest_box_stops(self):
        for _ in range(2):
            self.city.add("prop", prefab="Rock", x=1.0, z=2.0, rotation=0.0)
        self.city.cap = 1
        receipt = self.decor().place(self.file())
        self.assertEqual((receipt["code"], self.city.sent(APPLY)), ("FIELD_INCOMPLETE", 0))

    def test_a_tree_with_an_unfamiliar_name_is_still_recognised(self):
        def place(path, data, original=self.city.place):
            if path != APPLY:
                return original(path, data)
            self.city.add("tree", prefab="Willow01", x=5.0, z=2.0, radius=1.0)
            return 200, {"placed": True, "ops": [{"op": "L1", "present": True}]}
        self.city.place = place
        file = self.file(props=({**LAMP, "prefab": "Willow01"},), surfaces=())
        self.assertEqual(self.decor().place(file)["code"], "PLACED")
        self.assertEqual((self.decor().place(file)["existing"], len(self.city.entities)), (1, 1))

    def test_no_new_baseline_when_nothing_can_be_placed_and_that_is_not_success(self):
        self.city.bad = {"L1": [{"type": "InWater"}]}
        for _ in range(2):
            receipt = self.decor().place(self.file(props=(LAMP,), surfaces=()))
        self.assertEqual((receipt["ok"], receipt["code"], receipt["placed"], self.saves), (False, "NOTHING_PLACED", 0, 0))

    def test_error_midway_still_reports_what_was_placed(self):
        def place(path, data, original=self.city.place):
            if path == PREVIEW and "surfaces" not in data and self.city.sent(APPLY):
                return 200, {"applied": False, "unchanged": {"status": "FAIL"}}
            return original(path, data)
        self.city.place = place
        with patch.object(decor, "BATCH", 2):
            receipt = self.decor().place(self.file())
        self.assertEqual((receipt["ok"], receipt["code"], receipt["placed"]), (False, "PREVIEW_RESIDUE", 2))
        last = json.loads(Path(receipt["last"]).read_text(encoding="utf-8"))
        self.assertEqual((last["code"], last["placed"]), ("PREVIEW_RESIDUE", 2))

    def test_partly_confirmed_batch_counts_the_confirmed_items(self):
        def place(path, data, original=self.city.place):
            status, answer = original(path, data)
            if path == APPLY:
                answer["ops"][0]["present"] = False
            return status, answer
        self.city.place = place
        receipt = self.decor().place(self.file())
        self.assertEqual((receipt["placed"], receipt["unknown"]), (2, 1))

    def test_unanswered_preview_says_the_next_run_is_not_a_read_back(self):
        self.city.lose = PREVIEW
        receipt = self.decor().place(self.file())
        self.assertEqual(receipt["unknown"], 0)
        self.assertIn("不是只读回", receipt["next"])

    def test_game_left_paused_by_an_unknown_result_is_pointed_out(self):
        self.city.lose = APPLY
        self.decor().place(self.file())
        self.assertEqual(self.decor().place(self.file())["game"]["note"], decor.LEFT_PAUSED)
        self.assertEqual(self.decor().place(self.file())["game"]["note"], decor.LEFT_PAUSED)
        self.assertEqual(self.city.speed, 0.0)

    def test_plain_nothing_was_changed_refusals_are_not_unknown(self):
        for error in ("another build operation is in progress, retry shortly",
                      "another tool became active before the batch was applied; nothing was changed"):
            def place(path, data, original=City.place, error=error):
                return (409, {"error": error}) if path == APPLY else original(self.city, path, data)
            self.city.place = place
            receipt = self.decor().place(self.file())
            self.assertEqual((receipt["halted"], receipt["unknown"]), (["PLACE_REFUSED"], 0))
            self.assertEqual(self.city.speed, 1.0)

    def test_interrupt_while_sending_keeps_the_game_paused(self):
        def place(path, data, original=self.city.place):
            if path == APPLY:
                raise KeyboardInterrupt
            return original(path, data)
        self.city.place = place
        with self.assertRaises(KeyboardInterrupt):
            self.decor().place(self.file())
        self.assertEqual((self.city.speed, set(self.states().values())), (0.0, {"sent"}))

    def test_unconfirmed_pause_is_reported(self):
        tool = self.decor()
        error = decor.sim_hold.HoldError("PAUSE_NOT_CONFIRMED", "x")
        with patch.object(decor.sim_hold.Hold, "pause", side_effect=error):
            receipt = tool.place(self.file())
        self.assertIsNone(receipt["game"]["paused"])

    def test_old_copy_of_a_moved_item_is_reported(self):
        self.decor().place(self.file(props=(BENCH,), surfaces=()))
        receipt = self.decor().place(self.file(props=({**BENCH, "x": 3000.0},), surfaces=()))
        self.assertEqual((receipt["placed"], receipt["old_left"]), (1, 1))

    def test_items_back_after_loading_an_old_save_are_removed_again(self):
        self.decor().place(self.file())
        old = dict(self.city.entities)
        self.decor().remove(self.file())
        self.city.entities.update(old)
        receipt = self.decor().remove(self.file())
        self.assertEqual((receipt["removed"], self.city.entities), (3, {}))

    def test_pairing_only_compares_the_same_prefab(self):
        for i in range(20):
            self.city.add("prop", prefab="Rock", x=1.0, z=2.0, rotation=0.0)
        with patch.object(decor, "_gap", wraps=decor._gap) as gap:
            self.decor().status(self.file())
        self.assertEqual(gap.call_count, 0)

    def test_not_enough_money_stops_the_batch_without_dropping(self):
        self.city.unattributed = [{"type": "NotEnoughMoney"}]
        self.city.bad = {"L1": [{"type": "x"}]}
        receipt = self.decor().place(self.file())
        self.assertEqual((receipt["halted"], receipt["dropped"], self.city.sent(APPLY)), (["NOT_ENOUGH_MONEY"], 0, 0))

    def test_hidden_objects_drop_the_named_item_or_stop_the_batch(self):
        self.city.hide = {"L1": "WouldHide"}
        receipt = self.decor().place(self.file())
        self.assertEqual((receipt["placed"], receipt["dropped"]), (2, 1))
        dropped = json.loads(Path(receipt["dropped_file"]).read_text(encoding="utf-8"))["dropped"]
        self.assertEqual((dropped[0]["op"], dropped[0]["errors"][0]["type"]), ("L1", "WouldHide"))
        # 桥把指得出来的隐藏记在逐件错误里，同时带 willHide 总数
        self.city = City()

        def place(path, data, original=self.city.place):
            status, answer = original(path, data)
            if path == PREVIEW and any(row["op"] == "L1" for row in answer["ops"]):
                answer.update(verdict="fail", willHide=1)
                next(row for row in answer["ops"] if row["op"] == "L1").update(ok=False, errors=[{"type": "WouldHide"}])
            return status, answer
        self.city.place = place
        receipt = self.decor().place(self.file(props=({**LAMP, "x": 50.0}, {**BENCH, "x": 60.0}), surfaces=()))
        self.assertEqual((receipt["dropped"], receipt["halted"]), (1, []))
        self.city = City()
        self.city.will_hide = 1
        receipt = self.decor().place(self.file(props=({**BENCH, "op": "B9"},), surfaces=()))
        self.assertEqual((receipt["halted"], self.city.sent(APPLY)), (["PREVIEW_HIDES"], 0))


if __name__ == "__main__":
    unittest.main()
