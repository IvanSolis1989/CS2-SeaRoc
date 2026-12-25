"""预制件资料由程序从桥取来存盘：方案缺什么取什么，查不到的说出来。"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import play_session  # noqa: E402
import prefab_info  # noqa: E402


class PrefabInfoTests(unittest.TestCase):
    def run_cli(self, *args):
        asked, out = [], io.StringIO()

        def fetch(path, params):
            asked.append(params["name"])
            return {"error": "no prefab"} if params["name"] == "Nope" else {"name": params["name"]}
        with contextlib.redirect_stdout(out):
            code = prefab_info.main([str(a) for a in args], fetch)
        return code, json.loads(out.getvalue()), asked

    def test_only_what_the_plan_lacks_is_read_and_merged(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan, out, none = (Path(tmp) / name for name in ("p.json", "x.json", "none.json"))
            plan.write_text(json.dumps({"links": [{"prefab": "Small Road", "to": "N2"}], "prefabs": {"Small Road": {"name": "Small Road"}},
                                        "facilities": [{"prefab": "CargoHarbor01"}, {"prefab": "Nope"}],
                                        "extractions": [{"variant": "Ore Lot"}]}), encoding="utf-8")
            out.write_text(json.dumps({"Old": {"name": "Old"}}), encoding="utf-8")
            code, said, asked = self.run_cli("--plan", plan, "--out", out)
            self.assertEqual(asked, ["CargoHarbor01", "Nope", "Ore Lot"])
            self.assertEqual((code, said["saved"], said["not_found"]), (2, ["CargoHarbor01", "Ore Lot"], ["Nope"]))
            self.assertEqual(sorted(json.loads(out.read_text(encoding="utf-8"))), ["CargoHarbor01", "Old", "Ore Lot"])
            self.assertIsNone(self.run_cli("--names", "Nope", "--out", none)[1]["out"])
            self.assertFalse(none.exists())

    def test_it_counts_as_touching_the_game(self):
        self.assertTrue(play_session.runs_live_script("python scripts/prefab_info.py --names A --out logs/x.json"))
        self.assertFalse(play_session.runs_live_script("python scripts/prefab_info.py --help"))


if __name__ == "__main__":
    unittest.main()
