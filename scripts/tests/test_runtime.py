#!/usr/bin/env python3
import json, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]; S=ROOT/"scripts"; F=ROOT/"scripts"/"tests"/"fixtures"
sys.path.insert(0,str(S))
import sync_agents, forecast_trends, validate_snapshot_schema, find_buildable_zone
def run(script,*args):
    return subprocess.run([sys.executable,str(S/script),*args],capture_output=True,text=True,encoding="utf-8",cwd=str(ROOT))
class RuntimeTests(unittest.TestCase):
    def test_agent_registry_permissions_and_static_prefix(self):
        res=sync_agents.build(write=False)
        self.assertTrue(res["ok"],res["errors"]); self.assertEqual(res["agents"],20); self.assertEqual(res["writers"],["builder-ops"])
        for name in sync_agents.ALL_NAMES:
            a=sync_agents.parse_agent(ROOT/"docs"/"agents"/f"{name}.md")
            self.assertNotIn("{{",a["prompt"])
            if name!="builder-ops": self.assertNotIn("mcp__cs2__*",a.get("tools",[]))
        self.assertTrue((ROOT/".claude"/"agents"/"builder-ops.md").is_file())
        self.assertTrue((ROOT/".opencode"/"agents"/"builder-ops.md").is_file())
        st=json.loads((ROOT/".claude"/"settings.json").read_text(encoding="utf-8"))
        self.assertIn("Edit(/logs/manual-audit-report.md)",st["permissions"]["allow"])
        matchers=[h["matcher"] for h in st["hooks"]["PreToolUse"]]
        self.assertIn("mcp__cs2__.*",matchers)
        self.assertIn("Write|Edit|MultiEdit|NotebookEdit",matchers)
        oc=json.loads((ROOT/"opencode.jsonc").read_text(encoding="utf-8"))
        self.assertTrue(any(r["action"]=="cs2_*" and r["effect"]=="deny" for r in oc["permissions"]))
        main_rules=oc["agents"]["build"]["permissions"]
        self.assertTrue(any(r["action"]=="cs2_*" and r["effect"]=="deny" for r in main_rules))
        b=oc["agents"]["builder-ops"]["permissions"]
        deny=[i for i,r in enumerate(b) if r["effect"]=="deny"]
        allow=[i for i,r in enumerate(b) if r["action"]=="cs2_*" and r["effect"]=="allow"]
        self.assertTrue(allow and max(deny)<min(allow), (deny,allow))
    def test_spatial_registry_blocks_buildable_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            reg=Path(td)/"reg.json"
            cp=run("spatial_registry.py","--file",str(reg),"init"); self.assertEqual(cp.returncode,0)
            ident=["--save-id","rt-save","--synthetic","true"]
            self.assertEqual(run("spatial_registry.py","--file",str(reg),"add-anchor","CBD","800","800","--z-layer","0m",*ident).returncode,0)
            self.assertEqual(run("spatial_registry.py","--file",str(reg),"add-corridor","ring_reserve","0","0","576","576","--z-layer","0m",*ident).returncode,0)
            cp=run("spatial_registry.py","--file",str(reg),"check","300","300"); out=json.loads(cp.stdout); self.assertTrue(out["blocked"]); self.assertIn("ring_reserve",out["hit_corridors"])
            data=json.loads((F/"find_buildable.json").read_text(encoding="utf-8")); data["reserved_corridors"]=json.loads(reg.read_text(encoding="utf-8"))["reserved_corridors"]
            res=find_buildable_zone.find_buildable(data,min_side=8,top_k=3)
            for c in res["candidates"]:
                self.assertTrue(c["x0_m"]>=576 or c["z0_m"]>=576 or c["x1_m"]<=0 or c["z1_m"]<=0, c)
    def test_forecast_breach(self):
        series=[{"t":f"t{i}","metrics":{"elementary_saturation_pct":85+i*5,"power_reserve_pct":30-i*6,"cash":100000-i*20000,"garbage_load_pct":70+i*2}} for i in range(4)]
        r=forecast_trends.forecast(series)
        m={x["metric"]:x for x in r["forecasts"]}
        self.assertEqual(m["elementary_saturation_pct"]["severity"],"breached")
        self.assertEqual(m["power_reserve_pct"]["severity"],"breached")
        self.assertAlmostEqual(m["cash"]["time_to_breach_steps"],2.0,places=1)
        self.assertEqual(m["garbage_load_pct"]["severity"],"watch")
    def test_snapshot_schema(self):
        self.assertTrue(validate_snapshot_schema.validate({"city":{"name":"a"},"roads":[]})["ok"])
        self.assertFalse(validate_snapshot_schema.validate({"foo":1})["ok"])
        cp=subprocess.run([sys.executable,str(S/"validate_snapshot_schema.py")],input="{\"city\":{\"name\":\"x\"},\"roads\":[]}",capture_output=True,text=True,encoding="utf-8"); self.assertEqual(cp.returncode,0)
if __name__=="__main__": unittest.main(verbosity=2)
