#!/usr/bin/env python3
"""Offline end-to-end & unit tests for capability truth matrix, cooldown, ledgers, dashboard, run_audit."""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO = TESTS_DIR.parents[1]
SCRIPTS = REPO / "scripts"
FIXTURES = TESTS_DIR / "fixtures"
SRC_FIXTURE = FIXTURES / "source_aligned_sample.json"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(TESTS_DIR))

import audit_city_systems  # noqa: E402
import audit_multimodal_transit  # noqa: E402
import audit_road_hierarchy  # noqa: E402
import check_service_coverage  # noqa: E402
import city_growth_check  # noqa: E402
import detect_game_mode  # noqa: E402
import find_buildable_zone  # noqa: E402
import forecast_trends  # noqa: E402
import healthy_fixture  # noqa: E402
import render_dashboard  # noqa: E402
import run_audit  # noqa: E402
import session_ledger  # noqa: E402
import source_contract as sc  # noqa: E402
import spatial_registry  # noqa: E402
import sync_agents  # noqa: E402
import validate_snapshot_schema  # noqa: E402


def read_fixture() -> dict:
    return json.loads(SRC_FIXTURE.read_text(encoding="utf-8"))


def run_cli(script: str, *args: str, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args], capture_output=True, text=True,
                          encoding="utf-8", cwd=str(REPO), timeout=timeout)


class ContractAndPermissionTests(unittest.TestCase):
    def test_source_contract_matrix_and_vendor_tools(self):
        self.assertEqual(len(sc.READ_ONLY_TOOLS), 45)
        self.assertEqual(len(sc.WRITE_TOOLS), 38)
        self.assertEqual(len(set(sc.READ_ONLY_TOOLS + sc.WRITE_TOOLS)), 83)
        self.assertFalse(set(sc.READ_ONLY_TOOLS) & set(sc.WRITE_TOOLS))
        ts = (REPO / "vendor/cities-skylines-2-mcp/mcp-server/src/index.ts").read_text(encoding="utf-8")
        for name in sc.READ_ONLY_TOOLS + sc.WRITE_TOOLS:
            self.assertIn(f'"{name}"', ts, f"{name} not declared in vendor index.ts")
        summary = sc.matrix_summary()
        self.assertEqual(summary, {"total": 81, "source_direct": 36, "derived": 21, "blind": 24})
        blind = sc.observability_for(sc.all_blind_ids())
        self.assertTrue(blind)
        for item in blind:
            self.assertEqual(item["status"], sc.UNOBSERVABLE)
            self.assertIn("游戏内", item["manual_check_hint"])
        doc = (REPO / "docs/capability-truth-matrix.md").read_text(encoding="utf-8")
        for token in ("[源码直读]", "[间接推算]", "[当前盲区/人工盯面板]", "UNOBSERVABLE_MANUAL_CHECK", "cs2_road_graph", "cs2_traffic"):
            self.assertIn(token, doc)

    def test_sync_agents_permission_fix_and_skills(self):
        res = sync_agents.build(write=False)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["agents"], 20)
        self.assertEqual(res["writers"], ["builder-ops"])
        self.assertEqual(res["cs2_non_writer_users"], ["carto-visual-inspector", "snapshot-analyst"])
        self.assertEqual(res["skills"], sorted(["cs2-live-probe", "cs2-city-checkup", "cs2-fix-traffic", "cs2-plan-district"]))
        snap = sync_agents.parse_agent(REPO / "docs/agents/snapshot-analyst.md")
        cs2_tools = [t for t in snap["tools"] if t.startswith("mcp__cs2__")]
        self.assertEqual(len(cs2_tools), 45)
        self.assertFalse(snap["write"])
        for tool in cs2_tools:
            raw = "cs2_" + tool[len("mcp__cs2__"):]
            self.assertIn(raw, sc.READ_ONLY_TOOLS)
            self.assertNotIn(raw, sc.WRITE_TOOLS)
        for skill in res["skills"]:
            self.assertTrue((REPO / ".claude/skills" / skill / "SKILL.md").is_file())
            self.assertTrue((REPO / ".opencode/skills" / skill / "SKILL.md").is_file())

    def test_docs_limits_and_no_claude_md(self):
        self.assertFalse((REPO / "CLAUDE.md").exists())
        self.assertLessEqual(len((REPO / "AGENTS.md").read_text(encoding="utf-8").splitlines()), 240)
        manuals = sorted((REPO / "docs/manual").glob("[0-9][0-9]-*.md"))
        self.assertEqual(len(manuals), 15, "必须保留 15 本按 CS2 模拟系统划分的规划分册")
        for p in manuals:
            text = p.read_text(encoding="utf-8")
            n = len(text.splitlines())
            # 行限已松绑为建议 200–500 行软区间（advisory，越界只告警不硬失败）；
            # 120 行仅保留为防空/严重残缺的安全地板，严禁为凑行数截断句子或砍关键阈值。
            self.assertGreaterEqual(n, 120, p.name)
            self.assertTrue(text.strip(), p.name)
            if not 200 <= n <= 500:
                warnings.warn(f"{p.name}: {n} 行不在建议区间 200–500（advisory，不阻断）",
                              stacklevel=2)
        lessons = (REPO / "logs/lessons-learned.md").read_text(encoding="utf-8").splitlines()
        entries = [l for l in lessons if l.startswith("- [")]
        self.assertGreaterEqual(len(entries), 1)
        for line in entries:
            self.assertIn("|", line)
        self.assertEqual(len(list((REPO / "docs/skills").glob("*/SKILL.md"))), 4)
        agents_md = (REPO / "AGENTS.md").read_text(encoding="utf-8")
        for token in ("System 1", "System 2", "lessons-learned.md", "IN_COOLDOWN", "禁止要求人类在提示词里手写 `.py` 脚本名"):
            self.assertIn(token, agents_md)


class SchemaAndSourceAlignedTests(unittest.TestCase):
    def test_validate_source_aligned_and_legacy(self):
        data = read_fixture()
        res = validate_snapshot_schema.validate(data)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["schema_kind"], "source_aligned")
        self.assertIn("state", res["source_blocks"])
        # 显式 full coverage + revision + vendor 数组 + notifications 计数自洽
        self.assertEqual(res["coverage_scope"], "full")
        self.assertTrue(res["coverage_complete"])
        self.assertEqual(res["coverage_status"], sc.COVERAGE_OK)
        self.assertEqual(res["coverage"]["issues"], [])
        self.assertEqual(data["coverage"], {"scope": "full", "complete": True})
        self.assertEqual(data["revision"], 1)
        notif = data["notifications"]
        self.assertEqual(notif["total"], notif["returned"])
        self.assertEqual(notif["returned"], len(notif["notifications"]))
        self.assertIsInstance(data["service_budgets"]["services"], list)
        broken = dict(data)
        broken.pop("state")
        self.assertFalse(validate_snapshot_schema.validate(broken)["ok"])
        bad_terrain = json.loads(json.dumps(data))
        bad_terrain["terrain"]["heights"] = bad_terrain["terrain"]["heights"][:-1]
        self.assertFalse(validate_snapshot_schema.validate(bad_terrain)["ok"])
        for layer in ("heights", "waterDepths"):
            for value in (None, float("nan"), "12", True):
                bad_terrain = json.loads(json.dumps(data))
                bad_terrain["terrain"][layer][7] = value
                res = validate_snapshot_schema.validate(bad_terrain)
                self.assertFalse(res["ok"], (layer, value))
                self.assertTrue(any(f"terrain.{layer}[7]" in e for e in res["errors"]), res["errors"])
        # legacy 兼容执行，但永远是 LEGACY_UNVERIFIED（非 source 绿灯）
        legacy = validate_snapshot_schema.validate({"city": {"name": "a"}, "roads": []})
        self.assertTrue(legacy["ok"])
        self.assertEqual(legacy["status"], sc.LEGACY_UNVERIFIED)
        self.assertEqual(legacy["coverage_status"], sc.LEGACY_UNVERIFIED)
        self.assertFalse(legacy["coverage_complete"])
        self.assertFalse(legacy["full_city_coverage"])
        self.assertFalse(validate_snapshot_schema.validate({"foo": 1})["ok"])

    def test_detect_mode_blind_and_profile_fields(self):
        data = read_fixture()
        with tempfile.TemporaryDirectory() as td:
            prof = Path(td) / "save-profile.json"
            r = detect_game_mode.detect(data, city="新港", profile_path=prof, save_id="D-1", synthetic=True)
            self.assertTrue(r["needs_user_confirmation"])
            self.assertEqual(r["status"], sc.UNOBSERVABLE)
            self.assertIsNone(r["economy_mode"])
            self.assertIn("游戏内", r["manual_check_hint"])
            self.assertFalse(prof.exists())
            saved = detect_game_mode.detect(data, city="新港", confirm="finite", unlock_all=False,
                                            profile_path=prof, save=True, active_region_packs=["Base Game"],
                                            gameplay_mods=["TrafficTool"], city_archetype="VERTICAL_CYBER",
                                            save_id="D-1", run_id="D-run", synthetic=True)
            self.assertTrue(saved["profile_saved"])
            self.assertEqual(saved["status"], "MANUAL_CONFIRMED")
            raw = json.loads(prof.read_text(encoding="utf-8"))
            # 画像按 save_id 落盘，城市名只是显示标签
            entry = raw["profiles"]["D-1"]
            self.assertEqual(entry["city"], "新港")
            self.assertEqual(entry["save_id"], "D-1")
            self.assertIs(entry["synthetic"], True)
            self.assertEqual(entry["active_region_packs"], ["Base Game"])
            self.assertEqual(entry["gameplay_mods"], ["TrafficTool"])
            self.assertEqual(entry["city_archetype"], "VERTICAL_CYBER")
            reuse = detect_game_mode.detect(data, city="新港", profile_path=prof, save_id="D-1",
                                            synthetic=True)
            self.assertEqual(reuse["economy_mode"], "finite")
            self.assertEqual(reuse["status"], "PROFILE_CONFIRMED")
            # 同名不同 save 不得继承
            other = detect_game_mode.detect(data, city="新港", profile_path=prof, save_id="D-2",
                                            synthetic=True)
            self.assertTrue(other["needs_user_confirmation"])
            self.assertIsNone(other["economy_mode"])
            # synthetic 不一致硬阻断
            mixed = detect_game_mode.detect(data, city="新港", profile_path=prof, save_id="D-1",
                                            synthetic=False)
            self.assertEqual(mixed["status"], "IDENTITY_MISMATCH")
            with self.assertRaises(ValueError):
                detect_game_mode.detect(data, city="新港", confirm="finite", profile_path=prof,
                                        city_archetype="UNKNOWN", save_id="D-1", synthetic=True)

    def test_buildable_terrain_grades_and_spatial_z_layers(self):
        res = find_buildable_zone.find_buildable(read_fixture())
        self.assertTrue(res["ok"])
        self.assertEqual(res["summary"]["candidates_found"], 1)
        self.assertGreaterEqual(res["summary"]["terrace_candidates_found"], 1)
        self.assertIn("core_flat", res["summary"]["terrain_grades"])
        self.assertIn("terrace_low_density", res["summary"]["terrain_grades"])
        self.assertGreater(res["summary"]["terrain_grades"]["ecological_no_build"], 0)
        self.assertEqual(res["candidates"][0]["terrain_grade"], "core_flat")
        self.assertLessEqual(res["candidates"][0]["max_slope_pct"], 6.0)
        self.assertEqual(res["terrace_candidates"][0]["terrain_grade"], "terrace_low_density")
        self.assertEqual(res["terrace_candidates"][0]["density_cap"], "low_density_only")
        self.assertTrue(all(o["status"] == sc.UNOBSERVABLE for o in res["observability"]))
        with tempfile.TemporaryDirectory() as td:
            reg = str(Path(td) / "reg.json")
            ident = ["--save-id", "oa-save", "--synthetic", "true"]
            self.assertEqual(spatial_registry.main(["--file", reg, "init"]), 0)
            self.assertEqual(spatial_registry.main(["--file", reg, "add-anchor", "CBD", "0", "0",
                                                    "--z-layer", "+20m", *ident]), 0)
            data = json.loads(Path(reg).read_text(encoding="utf-8"))
            self.assertEqual(data["anchors"]["CBD"]["z_layer"], "+20m")
            self.assertIn("-30m", data["z_layer_redlines"])
            self.assertEqual(spatial_registry.main(["--file", reg, "check", "0", "0", "--z-layer", "-20m"]), 0)
            self.assertEqual(spatial_registry.main(["--file", reg, "add-anchor", "Bad", "0", "0",
                                                    "--z-layer", "+99m", *ident]), 2)
            # 漏填高度层不得按 0m 入册；旧文件里没有高度层的走廊按任意层相交处理。
            for command in (["add-anchor", "Metro", "0", "0"], ["add-corridor", "Metro", "0", "0", "80", "80"],
                            ["add-district", "D1", "0", "0", "80", "80"]):
                self.assertEqual(spatial_registry.main(["--file", reg, *command, *ident]), 2, command[0])
            data = json.loads(Path(reg).read_text(encoding="utf-8"))
            self.assertEqual((list(data["anchors"]), data["districts"], data["reserved_corridors"]), (["CBD"], [], []))
            data["reserved_corridors"].append({"name": "old", "rect": [0, 0, 80, 80]})
            Path(reg).write_text(json.dumps(data), encoding="utf-8")
            out = Path(td) / "check.json"
            spatial_registry.main(["--file", reg, "--out", str(out), "check", "8", "8", "--z-layer", "-20m"])
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["hit_corridors"], ["old"])

    def test_audits_emit_manual_check_not_green(self):
        data = read_fixture()
        results = [
            audit_road_hierarchy.audit(data),
            audit_multimodal_transit.audit(data),
            check_service_coverage.check(data),
            city_growth_check.check(data, mode="finite", mode_source="test"),
            audit_city_systems.audit(data, mode="finite", mode_source="test", city_log=REPO / "logs/city-log.md"),
        ]
        for res in results:
            obs = res.get("observability")
            self.assertIsInstance(obs, list)
            self.assertTrue(obs)
            for item in obs:
                self.assertEqual(item["status"], sc.UNOBSERVABLE)
                self.assertTrue(item["manual_check_hint"])
        sys_res = results[-1]
        self.assertEqual(sys_res["summary"]["diagnosis"]["root_cause"], sc.UNOBSERVABLE)
        self.assertIsNone(sys_res["summary"]["pollution_violations"])
        self.assertIsNone(sys_res["summary"]["garbage_overflow"])
        growth = results[3]
        self.assertTrue(growth["summary"]["infrastructure_unknown"])
        head = audit_road_hierarchy.audit(data)["observability"]
        self.assertIn("traffic_v_c_queue_lanes_speed", [o["metric"] for o in head])

    def test_forecast_cooldown_and_t1_override(self):
        series = [
            {"t": "2027-01", "metrics": {"power_reserve_pct": 25, "cash": 24000, "high_rent_pct": 30}, "interventions": []},
            {"t": "2027-02", "metrics": {"power_reserve_pct": 15, "cash": 21000, "high_rent_pct": 33},
             "interventions": [{"type": "tax_fare", "name": "住宅税", "t": "2027-02"}]},
            {"t": "2027-03", "metrics": {"power_reserve_pct": 5, "cash": 18000, "high_rent_pct": 36},
             "interventions": [{"type": "school", "name": "新建小学"}]},
        ]
        res = forecast_trends.forecast(series)
        m = {x["metric"]: x for x in res["forecasts"]}
        self.assertEqual(m["power_reserve_pct"]["status"], "T1_REDLINE_OVERRIDE")
        self.assertFalse(m["power_reserve_pct"]["rollback_blocked"])
        self.assertEqual(m["high_rent_pct"]["status"], "IN_COOLDOWN")
        self.assertTrue(m["high_rent_pct"]["rollback_blocked"])
        cats = {c["category"]: c for c in res["cooldowns"]}
        self.assertEqual(cats["tax_fare"]["cooldown_months"], 2)
        self.assertEqual(cats["tax_fare"]["elapsed_steps"], 1)
        self.assertEqual(cats["tax_fare"]["remaining_steps"], 1)
        self.assertEqual(cats["school"]["cooldown_months"], 6)
        self.assertEqual(cats["school"]["status"], "IN_COOLDOWN")
        plain = forecast_trends.forecast([{"t": "a", "metrics": {"cash": 100}}, {"t": "b", "metrics": {"cash": 50}}])
        self.assertEqual(plain["forecasts"][0]["status"], "OK")
        self.assertEqual(plain["cooldowns"], [])

    def test_session_ledger_statuses(self):
        with tempfile.TemporaryDirectory() as td:
            fp = str(Path(td) / "session.json")
            ident = ["--save-id", "sl-save", "--synthetic", "true"]
            self.assertEqual(session_ledger.main(["--file", fp, "init"]), 0)
            data = json.loads(Path(fp).read_text(encoding="utf-8"))
            self.assertEqual(len(data["agents"]), 20)
            # 写操作必须带身份
            self.assertEqual(session_ledger.main(["--file", fp, "record", "--agent", "road-network-agent",
                                                  "--session-id", "ses_a", "--turn-count", "11"]), 2)
            self.assertEqual(session_ledger.main(["--file", fp, "record", "--agent", "road-network-agent",
                                                  "--session-id", "ses_a", "--turn-count", "11", *ident]), 0)
            data = json.loads(Path(fp).read_text(encoding="utf-8"))
            self.assertEqual(data["agents"]["road-network-agent"]["status"], "ACTIVE")
            self.assertEqual(data["identity"]["save_id"], "sl-save")
            session_ledger.main(["--file", fp, "record", "--agent", "road-network-agent", "--increment",
                                *ident])
            data = json.loads(Path(fp).read_text(encoding="utf-8"))
            self.assertEqual(data["agents"]["road-network-agent"]["status"], "RETIRE_RECOMMENDED")
            self.assertEqual(session_ledger.main(["--file", fp, "record", "--agent", "builder-ops",
                                                  "--session-id", "ses_b", "--turn-count", "15",
                                                  *ident]), 0)
            data = json.loads(Path(fp).read_text(encoding="utf-8"))
            self.assertEqual(data["agents"]["builder-ops"]["status"], "MUST_RETIRE")
            self.assertEqual(session_ledger.main(["--file", fp, "record", "--agent", "not-real",
                                                  "--turn-count", "1", *ident]), 2)
            cp = run_cli("session_ledger.py", "--file", fp, "check")
            self.assertEqual(cp.returncode, 0)
            summary = json.loads(cp.stdout)
            self.assertIn("road-network-agent", summary["retire_recommended"])
            self.assertIn("builder-ops", summary["must_retire"])
            with self.assertRaises(ValueError):
                session_ledger.record(data, "not-real", turn_count=1)
            # 身份不一致 fail-closed，必须显式 --reset 才能切换身份
            self.assertEqual(session_ledger.main(["--file", fp, "record", "--agent", "builder-ops",
                                                  "--session-id", "ses_c", "--turn-count", "1",
                                                  "--save-id", "other-save", "--synthetic", "true"]), 2)
            unchanged = json.loads(Path(fp).read_text(encoding="utf-8"))
            self.assertEqual(unchanged["identity"]["save_id"], "sl-save")
            self.assertEqual(session_ledger.main(["--file", fp, "record", "--agent", "builder-ops",
                                                  "--session-id", "ses_c", "--turn-count", "1",
                                                  "--save-id", "other-save", "--synthetic", "true",
                                                  "--reset"]), 0)
            switched = json.loads(Path(fp).read_text(encoding="utf-8"))
            self.assertEqual(switched["identity"]["save_id"], "other-save")
            self.assertEqual(switched["agents"]["road-network-agent"]["turn_count"], 0)


class AuditPipelineAndDashboardTests(unittest.TestCase):
    def test_run_audit_full_and_probe_cli(self):
        with tempfile.TemporaryDirectory() as td:
            prof = Path(td) / "save-profile.json"
            detect_game_mode.detect(read_fixture(), city="新港", confirm="finite", unlock_all=False,
                                    profile_path=prof, save=True, city_archetype="PORT_INDUSTRIAL",
                                    active_region_packs=["Base Game"], save_id="S-1", run_id="R-1",
                                    synthetic=True)
            ts = Path(td) / "ts.jsonl"
            rows = []
            for i in (1, 2, 3):
                rows.append({"t": f"2027-0{i}", "save_id": "S-1", "run_id": "R-1", "synthetic": True, "revision": "1",
                             "metrics": {"cash": 100000 - i * 10000, "power_reserve_pct": 40 - i,
                                         "water_reserve_pct": 40, "garbage_load_pct": 30,
                                         "elementary_saturation_pct": 60 + i * 2,
                                         "high_rent_pct": 20, "land_value_index": 100},
                             "interventions": ([{"type": "tax_fare", "name": "税率", "t": "2027-02"}]
                                               if i == 2 else [])})
            ts.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            out = Path(td) / "summary.json"
            outdir = Path(td) / "snap"
            ident = ["--save-id", "S-1", "--run-id", "R-1", "--synthetic", "true", "--revision", "1"]
            cp = run_cli("run_audit.py", "--input", str(SRC_FIXTURE), "--profile", "full",
                         "--state-profile", str(prof), *ident,
                         "--timeseries", str(ts), "--out", str(out), "--out-dir", str(outdir))
            # 负例样本：管线跑完，但 3 个专项 critical 未清，绝不放行
            self.assertEqual(cp.returncode, 1, cp.stderr[:400])
            summary = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(summary["pipeline_ok"])
            self.assertEqual(summary["coverage_scope"], "full")
            self.assertTrue(summary["coverage_complete"])
            self.assertEqual(summary["coverage_status"], sc.COVERAGE_OK)
            self.assertFalse(summary["city_health_ok"], "原样本 critical 必须保持红灯")
            self.assertGreaterEqual(summary["non_forecast_critical"], 3)
            self.assertIn("NON_FORECAST_CRITICAL", summary["build_blockers"])
            self.assertFalse(summary["build_allowed"])
            self.assertFalse(summary["ok"])
            self.assertEqual(summary["status"], "CRITICAL")
            self.assertEqual(summary["mode"], "finite")
            self.assertEqual(list(summary["steps"].keys()), run_audit.SUITES["full"])
            self.assertTrue(all(st["ok"] for st in summary["steps"].values()))
            # 原样本带 2 处瓶颈：只有交通项按快照读数判异常，其余仍是盲区。
            self.assertEqual({o["metric"]: o["status"] for o in summary["observability"]
                              if o["status"] != sc.UNOBSERVABLE}, {run_audit.TRAFFIC_METRIC: "MANUAL_ABNORMAL"})
            self.assertGreater(summary["summary"]["unobservable_metrics"], 10)
            self.assertGreater(summary["steps"]["forecast"]["forecasts"], 0)
            self.assertGreater(summary["steps"]["forecast"]["in_cooldown"], 0)
            self.assertTrue(summary["steps"]["forecast"]["health_ok"])
            for step in run_audit.SUITES["full"]:
                self.assertTrue((outdir / run_audit.STEP_FILES[step]).is_file(), step)
            # 健康样本 + 逐项人工确认盲区 -> 合法放行（同一 CLI 的绿路径）
            healthy = healthy_fixture.build_healthy_snapshot()
            healthy_json = Path(td) / "healthy.json"
            healthy_json.write_text(json.dumps(healthy, ensure_ascii=False), encoding="utf-8")
            pre = run_audit.run(data=healthy, suite="full", mode_arg="finite", state_profile=prof,
                                city="新港", timeseries=ts, out_dir=Path(td) / "healthy-pre",
                                save_id="S-1", run_id="R-1", synthetic=True, revision="1")
            blind = sorted({o["metric"] for o in pre["observability"]
                            if o.get("status") == sc.UNOBSERVABLE})
            self.assertIn("road_centerline_geometry", blind)
            confirm: list[str] = []
            for metric in blind:
                confirm += ["--manual-check-confirm", metric]
            cp_green = run_cli("run_audit.py", "--input", str(healthy_json), "--profile", "full",
                               "--mode", "finite", "--state-profile", str(prof), *ident,
                               "--timeseries", str(ts),
                               "--out", str(Path(td) / "healthy-summary.json"),
                               "--out-dir", str(Path(td) / "healthy-snap"), *confirm)
            self.assertEqual(cp_green.returncode, 0, cp_green.stderr[:400])
            green = json.loads((Path(td) / "healthy-summary.json").read_text(encoding="utf-8"))
            self.assertEqual(green["status"], "OK")
            self.assertEqual(green["non_forecast_critical"], 0)
            self.assertTrue(green["city_health_ok"], green["health_blockers"])
            self.assertTrue(green["build_allowed"], green["build_blockers"])
            self.assertTrue(green["ok"])
            # probe only runs schema+mode and tolerates unresolved mode
            out2 = Path(td) / "probe.json"
            cp2 = run_cli("run_audit.py", "--input", str(SRC_FIXTURE), "--profile", "probe", "--state-profile", str(Path(td) / "missing.json"),
                          *ident,
                          "--out", str(out2), "--out-dir", str(Path(td) / "snap2"))
            self.assertEqual(cp2.returncode, 0, cp2.stderr[:300])
            probe = json.loads(out2.read_text(encoding="utf-8"))
            self.assertEqual(list(probe["steps"].keys()), ["schema", "mode"])
            self.assertTrue(probe["needs_user_confirmation"])
            self.assertFalse(probe["build_allowed"])
            self.assertTrue(any(o["metric"] == "game_economy_mode_unlock_all" for o in probe["observability"]))
            # 套餐预设全部可跑完，但非 full 永远拿不到放行（AUDIT_SCOPE_NOT_FULL）
            for suite in ("probe", "traffic", "economy", "utility"):
                r = run_audit.run(data=read_fixture(), suite=suite, mode_arg="finite", state_profile=prof,
                                  timeseries=ts, out_dir=Path(td) / f"snap_{suite}",
                                  save_id="S-1", run_id="R-1", synthetic=True, revision="1")
                self.assertTrue(r["pipeline_ok"], (suite, r["steps"]))
                self.assertTrue(all(st["ok"] for st in r["steps"].values()), (suite, r["steps"]))
                self.assertFalse(r["build_allowed"])
                self.assertFalse(r["ok"])
                self.assertNotEqual(r["status"], "OK", suite)
                self.assertIn("AUDIT_SCOPE_NOT_FULL", r["build_blockers"], suite)
                self.assertEqual(r["sample_or_full"], "sample", suite)
                self.assertEqual(list(r["steps"].keys()), run_audit.SUITES[suite])

    def test_render_map_and_dashboard_offline(self):
        with tempfile.TemporaryDirectory() as td:
            maps = Path(td) / "maps"
            ident = ["--save-id", "S-1", "--run-id", "R-1", "--synthetic", "true"]
            snapshot = Path(td) / "snapshot.json"
            snapshot.write_text(json.dumps({**read_fixture(), "save_id": "S-1", "run_id": "R-1",
                                            "synthetic": True, "revision": 1}), encoding="utf-8")
            cp = run_cli("render_planning_map.py", "--input", str(snapshot), "--out-dir", str(maps),
                         "--name", "offline_source", "--dpi", "80", *ident,
                         "--out", str(Path(td) / "map_receipt.json"))
            self.assertEqual(cp.returncode, 0, cp.stderr[:400])
            receipt = json.loads((Path(td) / "map_receipt.json").read_text(encoding="utf-8"))
            self.assertTrue(receipt["ok"])
            self.assertEqual(receipt["renderer"], "lightweight_matplotlib_fallback")
            self.assertEqual(receipt["counts"]["roads"], 9)
            self.assertTrue(Path(receipt["map_path"]).is_file())
            # 地图回执必须携带完整身份三元组
            self.assertEqual(receipt["save_id"], "S-1")
            self.assertEqual(receipt["run_id"], "R-1")
            self.assertIs(receipt["synthetic"], True)
            self.assertTrue(receipt["identity_complete"])
            self.assertEqual(receipt["geometry_fidelity"], sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY)
            # build minimal summary/profile/decisions for dashboard
            prof = Path(td) / "profile.json"
            detect_game_mode.detect(read_fixture(), city="新港", confirm="finite", unlock_all=False,
                                    profile_path=prof, save=True, active_region_packs=["Base Game"],
                                    gameplay_mods=["M"], city_archetype="TOD_UTOPIC",
                                    save_id="S-1", run_id="R-1", synthetic=True)
            triple = {"city": "新港", "save_id": "S-1", "run_id": "R-1", "synthetic": True,
                      "revision": "1"}
            summary = Path(td) / "summary.json"
            summary.write_text(json.dumps({"profile": "full", "mode": "finite", "generated_at": "2026-12-19T10:00:00+08:00",
                                           "save_id": "S-1", "run_id": "R-1", "synthetic": True,
                                           "revision": "1",
                                           "identity": {"city": "新港", "save_id": "S-1", "run_id": "R-1",
                                                        "synthetic": True, "revision": "1"},
                                           "steps": {"schema": {"ok": True, "status": "OK"}, "mode": {"ok": True, "status": "MANUAL_CONFIRMED"}}}),
                               encoding="utf-8")
            ts = Path(td) / "ts.jsonl"
            ts.write_text("\n".join([
                json.dumps({"t": "2027-01", "save_id": "S-1", "run_id": "R-1", "synthetic": True,
                            "revision": "1",
                            "metrics": {"power_reserve_pct": 30, "high_rent_pct": 30}}),
                json.dumps({"t": "2027-02", "save_id": "S-1", "run_id": "R-1", "synthetic": True,
                            "revision": "1",
                            "metrics": {"power_reserve_pct": 15, "high_rent_pct": 33},
                            "interventions": [{"type": "tax_fare", "name": "税率", "t": "2027-02"}]}),
                json.dumps({"t": "2027-03", "save_id": "S-1", "run_id": "R-1", "synthetic": True,
                            "revision": "1",
                            "metrics": {"power_reserve_pct": 8, "high_rent_pct": 36}}),
            ]) + "\n", encoding="utf-8")
            decisions = Path(td) / "decisions.json"
            decisions.write_text(json.dumps({"save_id": "S-1", "run_id": "R-1", "synthetic": True,
                                             "identity": triple,
                                             "cards": [{"title": "测试待拍板", "status": "待拍板",
                                                        "options": [{"name": "A", "pros": "快", "cons": "弱", "impact": "小"}],
                                                        "recommendation": "选 A"}]}, ensure_ascii=False), encoding="utf-8")
            dash = Path(td) / "dashboard.html"
            cp2 = run_cli("render_dashboard.py", "--profile", str(prof), "--audit-summary", str(summary),
                          "--timeseries", str(ts), "--maps-dir", str(maps),
                          "--map-receipt", str(Path(td) / "map_receipt.json"),
                          "--decisions", str(decisions), *ident,
                          "--out", str(dash))
            self.assertEqual(cp2.returncode, 0, cp2.stderr[:400])
            text = dash.read_text(encoding="utf-8")
            for token in ("#0b0f14", "data:image/png;base64,", "IN_COOLDOWN", "T1_REDLINE_OVERRIDE",
                          "TOD_UTOPIC", "Base Game", "测试待拍板", "UNOBSERVABLE_MANUAL_CHECK", "offline_source"):
                self.assertIn(token, text)
            self.assertNotIn("http://", text)
            self.assertNotIn("https://", text)
            receipt2 = json.loads(cp2.stdout)
            self.assertTrue(receipt2["ok"])
            self.assertTrue(receipt2["identity_ok"])
            self.assertTrue(receipt2["has_map"])
            self.assertGreater(receipt2["bytes"], 1000)
            self.assertEqual(receipt2["identity"]["save_id"], "S-1")

    def test_dashboard_default_collect_returns_contract(self):
        ctx = render_dashboard.collect(profile_path=REPO / "logs/save-profile.json",
                                       summary_path=REPO / "logs/snapshot/audit_summary.json",
                                       timeseries_path=REPO / "logs/metrics/timeseries.jsonl",
                                       maps_dir=REPO / "logs/maps",
                                       decisions_path=REPO / "logs/pending-decisions.json")
        for key in ("profile", "summary", "forecasts", "map", "decisions", "matrix"):
            self.assertIn(key, ctx)


if __name__ == "__main__":
    unittest.main(verbosity=2)
