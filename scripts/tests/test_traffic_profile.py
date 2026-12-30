import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import traffic_profile


CITY = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb"
FORMAL = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa"
TEST = "cccccccc-cccc-4ccc-cccc-cccccccccccc"
RECOVERY = "dddddddd-dddd-4ddd-dddd-dddddddddddd"
ROOT = r"D:\TestLab\GameData\Colossal Order\Cities Skylines II"


def save(name, checkpoint, *, local=True, valid=True, city="特拉普", session=CITY):
    return {
        "name": name, "id": f"fixture-db/{checkpoint}", "cityName": city,
        "checkpointGuid": checkpoint, "sessionGuid": session, "local": local, "valid": valid,
        "autoSave": False,
    }


def inventory():
    rows = [
        save("特拉普-交通测试", TEST.upper().replace("-", "")),
        save("无关档", "eeeeeeee-eeee-4eee-eeee-eeeeeeeeeeee", city="另一座城"),
        save("特拉普-备用恢复", RECOVERY),
        save("特拉普-正式保留", FORMAL),
        save("无关云档", "ffffffff-ffff-4fff-ffff-ffffffffffff", local=False),
    ]
    return {"count": len(rows), "saves": rows, "userDataPath": ROOT, "userDataPathVerified": True}


class TrafficProfileTests(unittest.TestCase):
    def test_one_native_inventory_picks_exact_roles_and_normalizes_guids(self):
        self.assertEqual(traffic_profile.make_profile(inventory()), {
            "schema": 2, "mode": "same_root_three_saves_v1", "userDataPath": ROOT,
            "citySessionGuid": CITY, "formalSaveGuid": FORMAL,
            "testSaveGuid": TEST, "recoverySaveGuid": RECOVERY,
        })

    def test_missing_role_and_unproven_root(self):
        missing = inventory()
        missing["saves"].pop(2)
        missing["count"] -= 1
        with self.assertRaisesRegex(ValueError, "SAVE_ROLE_MISSING"):
            traffic_profile.make_profile(missing)
        for edits in ({"userDataPathVerified": False}, {"userDataPathVerified": 1},
                      {"userDataPath": r"C:relative"}, {"userDataPath": r"C:\a\..\b"}):
            with self.subTest(edits=edits), self.assertRaisesRegex(ValueError, "NATIVE_ROOT_UNVERIFIED"):
                traffic_profile.make_profile(inventory() | edits)

    def test_filtered_or_inconsistent_inventory_is_rejected(self):
        for edits in ({"hiddenCount": 1}, {"slotsOnly": True}, {"count": 2}, {"count": True},
                      {"saves": ["no native row"]}):
            with self.subTest(edits=edits), self.assertRaisesRegex(ValueError, "SAVE_INVENTORY_UNVERIFIED"):
                traffic_profile.make_profile(inventory() | edits)

    def test_duplicate_display_name_rejected_even_if_copy_is_cloud_or_invalid(self):
        for local, valid in ((True, True), (False, True), (True, False)):
            source = inventory()
            source["saves"].append(save("特拉普-交通测试", "12121212-1212-4212-8212-121212121212",
                                        local=local, valid=valid))
            source["count"] += 1
            with self.subTest(local=local, valid=valid), self.assertRaisesRegex(ValueError, "SAVE_ROLE_AMBIGUOUS"):
                traffic_profile.make_profile(source)

    def test_alias_or_another_role_with_same_guid_is_rejected(self):
        alias = inventory()
        alias["saves"].append(save("另存副本", TEST, local=False))
        alias["count"] += 1
        duplicated_role = inventory()
        duplicated_role["saves"][2]["checkpointGuid"] = TEST
        for source in (alias, duplicated_role):
            with self.assertRaisesRegex(ValueError, "SAVE_GUID_AMBIGUOUS"):
                traffic_profile.make_profile(source)

    def test_chosen_save_must_be_local_and_valid(self):
        for edits in ({"local": False}, {"local": 1}, {"valid": None}, {"valid": False}):
            source = inventory()
            source["saves"][0].update(edits)
            with self.subTest(edits=edits), self.assertRaisesRegex(ValueError, "SAVE_ROLE_NOT_LOCAL_VALID"):
                traffic_profile.make_profile(source)

    def test_refuses_missing_native_guid_even_if_id_suffix_looks_valid(self):
        for checkpoint in (None, "00000000-0000-0000-0000-000000000000", "not-a-guid"):
            source = inventory()
            source["saves"][0]["checkpointGuid"] = checkpoint
            with self.subTest(checkpoint=checkpoint):
                with self.assertRaisesRegex(ValueError, "NATIVE_CHECKPOINT_GUID_UNVERIFIED"):
                    traffic_profile.make_profile(source)

    def test_unrelated_older_save_without_native_guid_does_not_block(self):
        source = inventory()
        del source["saves"][1]["checkpointGuid"]
        del source["saves"][1]["autoSave"]
        self.assertEqual(traffic_profile.make_profile(source)["testSaveGuid"], TEST)

    def test_chosen_save_must_explicitly_be_a_manual_save(self):
        for value in (True, None, 0):
            source = inventory()
            source["saves"][0]["autoSave"] = value
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "SAVE_ROLE_MANUAL_SAVE_UNVERIFIED"):
                traffic_profile.make_profile(source)
        del source["saves"][0]["autoSave"]
        with self.assertRaisesRegex(ValueError, "SAVE_ROLE_MANUAL_SAVE_UNVERIFIED"):
            traffic_profile.make_profile(source)

    def test_requires_same_nonempty_city_session_and_expected_city(self):
        for edits in ({"sessionGuid": FORMAL}, {"sessionGuid": None},
                      {"sessionGuid": "00000000-0000-0000-0000-000000000000"}, {"cityName": "另一座城"}):
            source = inventory()
            source["saves"][0].update(edits)
            with self.subTest(edits=edits), self.assertRaisesRegex(ValueError, "SAVE_CITY_UNVERIFIED"):
                traffic_profile.make_profile(source)

    def test_cli_creates_no_file_and_invalid_input_produces_no_candidate_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "native-saves.json"
            source = inventory()
            for exit_code in (0, 2):
                with self.subTest(exit_code=exit_code):
                    path.write_text(json.dumps(source), encoding="utf-8")
                    original = path.read_bytes()
                    out, err = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        self.assertEqual(traffic_profile.main(["--saves", str(path)]), exit_code)
                    self.assertEqual(path.read_bytes(), original)
                    self.assertEqual(list(path.parent.iterdir()), [path])
                    if exit_code == 0:
                        self.assertEqual(json.loads(out.getvalue())["testSaveGuid"], TEST)
                        self.assertEqual(err.getvalue(), "")
                    else:
                        self.assertEqual(out.getvalue(), "")
                        self.assertIn("NATIVE_ROOT_UNVERIFIED", json.loads(err.getvalue())["detail"])
                    source["userDataPathVerified"] = False


if __name__ == "__main__":
    unittest.main()
