#!/usr/bin/env python3
"""红队对抗审计（logs/manual-audit-report.md）P0×6 + 关键 P1 的永久回归测试。

每个 P0 使用独立 test 方法（不打包成单个大用例），避免互相掩蔽：
  P0-01 forecast breached/T1 顶层门禁与人工盲区放行
  P0-02 save_id/run_id/synthetic 身份隔离（画像/时序/驾驶舱/正式 logs 模板）
  P0-03 同步权限负向注入、OpenCode/Claude 权限序、原子工单锁
  P0-04 未知顶层字段 -> UNKNOWN_TOP_LEVEL_FIELD，normalize 不透传
  P0-05 限流截断 -> COVERAGE_INCOMPLETE
  P0-06 冷却期按指标域生效，垃圾 T1 不被冷却压住
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO = TESTS_DIR.parents[1]
SCRIPTS = REPO / "scripts"
FIXTURES = TESTS_DIR / "fixtures"
SRC_FIXTURE = FIXTURES / "source_aligned_sample.json"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(TESTS_DIR))

import audit_city_systems as acs  # noqa: E402
import audit_road_hierarchy as arh  # noqa: E402
import check_service_coverage as csc  # noqa: E402
import detect_game_mode as dgm  # noqa: E402
import find_buildable_zone as fbz  # noqa: E402
import forecast_trends as ft  # noqa: E402
import healthy_fixture  # noqa: E402
import render_dashboard as rdb  # noqa: E402
import run_audit  # noqa: E402
import session_ledger  # noqa: E402
import source_contract as sc  # noqa: E402
import spatial_registry  # noqa: E402
import sync_agents  # noqa: E402
import validate_snapshot_schema as vss  # noqa: E402
import work_order_lock as wol  # noqa: E402

SID = "reg-save-1"
RID = "reg-run-1"


def read_fixture() -> dict:
    return json.loads(SRC_FIXTURE.read_text(encoding="utf-8"))


def run_cli(script: str, *args: str, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args], capture_output=True,
                          text=True, encoding="utf-8", cwd=str(REPO), timeout=timeout)


def healthy_rows() -> list[dict]:
    out = []
    for i in range(3):
        out.append({
            "t": f"2027-0{i + 1}", "save_id": SID, "run_id": RID, "synthetic": True, "revision": "1",
            "metrics": {"cash": 100000 - i * 10000, "power_reserve_pct": 40 - i,
                        "water_reserve_pct": 40, "garbage_load_pct": 30,
                        "elementary_saturation_pct": 60 + i * 2, "high_rent_pct": 20,
                        "land_value_index": 100},
            "interventions": ([{"type": "tax_fare", "name": "税率", "t": "2027-02"}] if i == 1 else []),
        })
    return out


def breached_rows() -> list[dict]:
    rows = healthy_rows()
    for i, r in enumerate(rows):
        r["metrics"] = dict(r["metrics"])
        r["metrics"]["garbage_load_pct"] = 96 + i * 2
        r["metrics"]["cash"] = -5000
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


# --------------------------------------------------------------------------------------
# P0-01：T1/breached 不得被包装成绿灯；健康时序 + 逐项人工确认才可放行
# --------------------------------------------------------------------------------------
class P001ForecastHealthGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls._tmp.name)
        # 负例：原始 source_aligned 样本（schema/coverage 合法，但保留 3 个 critical）
        cls.negative = read_fixture()
        # 原样本带瓶颈，体检会拒收交通项的确认；本组只验专项 critical 和时序红灯。
        cls.negative["traffic"]["bottlenecks"] = {"count": 0, "lanes": 0, "items": []}
        # 合法放行用：域内修正后的健康样本（budget OPEX + 支路直连快速路接口）
        cls.healthy = healthy_fixture.build_healthy_snapshot()
        cls.healthy_ts = write_jsonl(cls.td / "healthy.jsonl", healthy_rows())
        cls.breached_ts = write_jsonl(cls.td / "breached.jsonl", breached_rows())

        def run(data: dict, ts: Path, manual: list[str], label: str) -> dict:
            return run_audit.run(
                data=data, suite="full", mode_arg="finite",
                state_profile=cls.td / "no-profile.json", city="测试城",
                timeseries=ts, out_dir=cls.td / f"snap-{label}",
                input_label="fixture", save_id=SID, run_id=RID, synthetic=True,
                revision="1", manual_confirmed_metrics=manual)

        cls.res_healthy_bare = run(cls.healthy, cls.healthy_ts, [], "healthy-bare")
        cls.blind = sorted({o["metric"] for o in cls.res_healthy_bare["observability"]
                            if o.get("status") == sc.UNOBSERVABLE})
        cls.res_healthy_cleared = run(cls.healthy, cls.healthy_ts, cls.blind, "healthy-cleared")
        # 全清盲区也不得把负例洗绿
        cls.res_negative_cleared = run(cls.negative, cls.healthy_ts, cls.blind, "negative-cleared")
        cls.res_breached_cleared = run(cls.negative, cls.breached_ts, cls.blind, "breached-cleared")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_p0_01_original_sample_critical_keeps_health_red(self) -> None:
        """合法放行不得来自“删 issues/改断言”：原样本 3 个 critical 必须仍然红灯。"""
        res = self.res_negative_cleared
        self.assertTrue(res["manual_clearance_ok"], res["manual_clearance_errors"])
        self.assertFalse(any(o.get("status") == sc.UNOBSERVABLE for o in res["observability"]),
                         "前提：全部盲区已逐项人工确认")
        self.assertTrue(res["pipeline_ok"], res["steps"])
        self.assertGreaterEqual(res["non_forecast_critical"], 3)
        self.assertFalse(res["non_forecast_health_ok"])
        self.assertEqual(sorted(res["critical_steps"]),
                         ["city_growth", "city_systems", "road_hierarchy"])
        self.assertFalse(res["city_health_ok"])
        self.assertFalse(res["build_allowed"])
        self.assertIn("NON_FORECAST_CRITICAL", res["health_blockers"])
        self.assertIn("NON_FORECAST_CRITICAL", res["build_blockers"])
        self.assertIn("CITY_HEALTH_NOT_OK", res["build_blockers"])
        self.assertEqual(res["status"], "CRITICAL")
        details = {}
        for step in ("city_growth", "city_systems", "road_hierarchy"):
            payload = json.loads(Path(res["steps"][step]["output"]).read_text(encoding="utf-8"))
            details[step] = {(i.get("code") or i.get("id")) for i in payload.get("issues", [])} | \
                           {(i.get("code") or i.get("id")) for i in payload.get("priorities", [])}
        self.assertIn("LOCAL_DIRECTLY_CONNECTS_EXPRESSWAY", details["road_hierarchy"])
        self.assertIn("OPEX_EXCEEDS_INCOME", details["city_growth"])
        self.assertIn("FINITE_OPEX_RATIO_HIGH", details["city_systems"])

    def test_p0_01_breached_and_t1_block_top_gate(self) -> None:
        res = self.res_breached_cleared
        self.assertTrue(res["manual_clearance_ok"], res["manual_clearance_errors"])
        self.assertFalse(res["ok"])
        self.assertFalse(res["build_allowed"])
        self.assertFalse(res["city_health_ok"])
        self.assertTrue(res["pipeline_ok"], res["steps"])
        self.assertEqual(res["status"], "T1_REDLINE_OVERRIDE")
        self.assertIn("T1_REDLINE_OVERRIDE", res["health_blockers"])
        self.assertIn("FORECAST_BREACHED", res["health_blockers"])
        self.assertIn("T1_REDLINE_OVERRIDE", res["build_blockers"])

    def test_p0_01_forecast_step_is_never_green_on_red(self) -> None:
        fc = self.res_breached_cleared["steps"]["forecast"]
        self.assertFalse(fc["ok"])
        self.assertFalse(fc["health_ok"])
        self.assertNotEqual(fc["status"], "OK")
        self.assertEqual(fc["status"], "T1_REDLINE_OVERRIDE")
        self.assertGreaterEqual(fc["t1_redline_override"], 1)
        self.assertGreaterEqual(fc["breached"], 1)
        # 禁止再补 issues_total=0 之类的假健康计数
        self.assertNotEqual(fc.get("issues_total"), 0)
        self.assertNotIn("issues_total", fc)
        fh = self.res_breached_cleared["forecast_health"]
        self.assertFalse(fh["health_ok"])
        self.assertEqual(fh["t1_redline_override"], fc["t1_redline_override"])
        summ = self.res_breached_cleared["summary"]
        self.assertFalse(summ["city_health_ok"])
        self.assertFalse(summ["build_allowed"])

    def test_p0_01_healthy_series_with_full_manual_clearance_passes(self) -> None:
        res = self.res_healthy_cleared
        self.assertTrue(res["pipeline_ok"], res["steps"])
        self.assertTrue(res["city_health_ok"], res["health_blockers"])
        self.assertTrue(res["manual_clearance_ok"])
        self.assertTrue(res["build_allowed"], res["build_blockers"])
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "OK")
        self.assertEqual(sorted(res["manual_confirmed_metrics"]), self.blind)
        self.assertTrue(all(st.get("ok") for st in res["steps"].values()),
                        {k: v.get("status") for k, v in res["steps"].items()})
        self.assertFalse(res["unobservable_blocking"])

    def test_p0_01_synthetic_is_not_an_automatic_waiver(self) -> None:
        res = self.res_healthy_bare
        self.assertIs(res["synthetic"], True)
        self.assertTrue(res["pipeline_ok"])
        self.assertTrue(res["city_health_ok"])
        self.assertFalse(res["build_allowed"], "synthetic 数据不得豁免人工盲区门禁")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "UNOBSERVABLE_MANUAL_CHECK")
        self.assertIn("UNOBSERVABLE_MANUAL_CHECK", res["build_blockers"])
        self.assertGreater(len(self.blind), 0)

    def test_p0_01_summary_merges_base_and_rich_gate_keys(self) -> None:
        """回归：_base_result 的 summary 必须同时保留基础键与富键，且门禁与顶层一致。

        富键来自 extra["summary"] 合并（run_audit._base_result）；若回归成整体覆盖，
        by_status/steps_total/matrix 等基础键会丢，或 forecast_health_ok/breached/
        t1_redline_override 等富键被抹掉，导致门禁在 summary 里看不见。
        """
        base_keys = {"steps_total", "steps_ok", "by_status", "unobservable_metrics",
                     "matrix", "pipeline_ok", "city_health_ok", "build_allowed",
                     "identity_ok"}
        rich_keys = {"forecast_health_ok", "manual_clearance_ok", "bootstrap_steps",
                     "unobservable_blocking", "breached", "critical", "warning",
                     "t1_redline_override"}
        samples = {"healthy_bare": self.res_healthy_bare,
                   "healthy_cleared": self.res_healthy_cleared,
                   "breached_cleared": self.res_breached_cleared}
        for label, res in samples.items():
            summ = res["summary"]
            missing = sorted((base_keys | rich_keys) - set(summ))
            self.assertEqual(missing, [], f"{label}: summary 缺键 {missing}")
            # 基础键形态
            self.assertGreater(summ["steps_total"], 0, label)
            self.assertEqual(summ["steps_total"], len(res["steps"]), label)
            self.assertGreater(summ["steps_ok"], 0, label)
            self.assertIsInstance(summ["by_status"], dict, label)
            self.assertGreater(len(summ["by_status"]), 0, label)
            self.assertIsInstance(summ["matrix"], dict, label)
            self.assertGreater(len(summ["matrix"]), 0, label)
            # 富键形态
            self.assertIsInstance(summ["bootstrap_steps"], list, label)
            for n in ("breached", "critical", "warning"):
                self.assertIsInstance(summ[n], int, label)
            # 门禁与顶层一致
            for gate in ("pipeline_ok", "city_health_ok", "build_allowed", "identity_ok",
                         "manual_clearance_ok", "unobservable_blocking"):
                self.assertIs(summ[gate], res[gate], f"{label}: {gate} 门禁不一致")
            self.assertEqual(summ["bootstrap_steps"], res["bootstrap_steps"], label)
            self.assertIs(summ["forecast_health_ok"],
                          res["forecast_health"]["health_ok"], label)
            self.assertIs(summ["forecast_health_ok"],
                          res["steps"]["forecast"]["health_ok"], label)
            for n in ("breached", "critical", "t1_redline_override"):
                self.assertEqual(summ[n], res["steps"]["forecast"][n], f"{label}: {n}")
            self.assertEqual(summ["unobservable_metrics"],
                             len([o for o in res["observability"]
                                  if o.get("status") == sc.UNOBSERVABLE]), label)

        # 红灯：富键不得被基础键合并覆盖回 0/绿灯
        s = self.res_breached_cleared["summary"]
        self.assertGreaterEqual(s["breached"], 1)
        self.assertGreaterEqual(s["t1_redline_override"], 1)
        self.assertFalse(s["forecast_health_ok"])
        self.assertFalse(s["city_health_ok"])
        self.assertFalse(s["build_allowed"])
        self.assertTrue(s["manual_clearance_ok"])
        # 绿灯：富键同样不得丢
        g = self.res_healthy_cleared["summary"]
        self.assertTrue(g["forecast_health_ok"])
        self.assertTrue(g["build_allowed"])
        self.assertTrue(g["unobservable_blocking"] is False)
        # 盲区未清：summary 必须如实反映阻断
        b = self.res_healthy_bare["summary"]
        self.assertTrue(b["unobservable_blocking"])
        self.assertFalse(b["build_allowed"])


# --------------------------------------------------------------------------------------
# P0-02：身份隔离（缺 save_id / 同名不同 save / synthetic 不一致 / 无身份时序 / 驾驶舱冲突）
# --------------------------------------------------------------------------------------
class P002IdentityIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls._tmp.name)
        cls.prof = cls.td / "profile.json"
        dgm.detect(read_fixture(), city="新港", confirm="finite", unlock_all=False, save=True,
                   profile_path=cls.prof, save_id=SID, run_id=RID, synthetic=True,
                   revision="1",
                   active_region_packs=["Base Game"], city_archetype="PORT_INDUSTRIAL")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_p0_02_missing_save_id_hard_blocks(self) -> None:
        res = run_audit.run(data=read_fixture(), suite="probe", state_profile=self.td / "np.json",
                            timeseries=self.td / "none.jsonl", out_dir=self.td / "snap-noid",
                            save_id=None, synthetic=True)
        self.assertFalse(res["ok"])
        self.assertFalse(res["pipeline_ok"])
        self.assertFalse(res["identity_ok"])
        self.assertEqual(res["status"], "IDENTITY_REQUIRED")
        self.assertEqual(res["identity_errors"], ["MISSING_SAVE_ID"])
        self.assertIn("IDENTITY_REQUIRED", res["build_blockers"])

    def test_p0_02_same_city_other_save_does_not_inherit_profile(self) -> None:
        other = dgm.detect(read_fixture(), city="新港", profile_path=self.prof, save_id="other-save",
                           synthetic=True)
        self.assertTrue(other["needs_user_confirmation"])
        self.assertIsNone(other["economy_mode"])
        self.assertNotEqual(other["status"], "PROFILE_CONFIRMED")
        # 同 save + 同 synthetic 才可复用
        same = dgm.detect(read_fixture(), city="新港", profile_path=self.prof, save_id=SID, synthetic=True)
        self.assertEqual(same["economy_mode"], "finite")
        self.assertEqual(same["status"], "PROFILE_CONFIRMED")

    def test_p0_02_synthetic_mismatch_blocks(self) -> None:
        live = dgm.detect(read_fixture(), city="新港", profile_path=self.prof, save_id=SID, synthetic=False)
        self.assertFalse(live["ok"])
        self.assertEqual(live["status"], "IDENTITY_MISMATCH")
        self.assertIn("SYNTHETIC_MISMATCH", live["identity_errors"])
        # run_audit 侧同样硬阻断
        res = run_audit.run(data=read_fixture(), suite="probe", mode_arg="finite",
                            state_profile=self.prof, timeseries=self.td / "none.jsonl",
                            out_dir=self.td / "snap-syn", save_id=SID, run_id=RID, synthetic=False)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "IDENTITY_MISMATCH")
        self.assertFalse(res["build_allowed"])

    def test_p0_02_timeseries_without_identity_blocks_pipeline(self) -> None:
        ts = write_jsonl(self.td / "anon.jsonl", [{"t": "2027-01", "metrics": {"cash": 100}}])
        res = run_audit.run(data=read_fixture(), suite="full", mode_arg="finite",
                            state_profile=self.td / "np.json", timeseries=ts,
                            out_dir=self.td / "snap-anon", save_id=SID, run_id=RID, synthetic=True)
        self.assertFalse(res["ok"])
        self.assertFalse(res["pipeline_ok"])
        self.assertFalse(res["build_allowed"])
        self.assertEqual(res["status"], "IDENTITY_BLOCKED")
        self.assertTrue(any("TIMESERIES_IDENTITY_UNKNOWN" in e for e in res["identity_errors"]),
                        res["identity_errors"])
        self.assertIn("IDENTITY_BLOCKED", res["build_blockers"])

    def test_p0_02_timeseries_run_id_filter_and_cross_run_slope(self) -> None:
        rows = [
            {"t": "2027-01", "save_id": SID, "run_id": "R1", "synthetic": True, "metrics": {"cash": 100}},
            {"t": "2027-02", "save_id": SID, "run_id": "R2", "synthetic": True, "metrics": {"cash": 50}},
            {"t": "2027-03", "save_id": "other", "run_id": "R1", "synthetic": True, "metrics": {"cash": 10}},
        ]
        cross = ft.forecast(rows, save_id=SID)
        self.assertEqual(cross["samples"], 2)
        cash = [x for x in cross["forecasts"] if x["metric"] == "cash"][0]
        self.assertEqual(cash["current"], 50.0)
        self.assertEqual(cash["slope_per_step"], -50.0)
        only = ft.forecast(rows, save_id=SID, run_id="R1")
        self.assertEqual(only["samples"], 1)
        self.assertEqual([x for x in only["forecasts"] if x["metric"] == "cash"][0]["slope_per_step"], 0.0)
        self.assertEqual(ft.forecast(rows, save_id=SID, synthetic=False)["samples"], 0)
        self.assertEqual(ft.forecast(rows, save_id=SID, synthetic=False)["status"], "NO_DATA")

    def test_p0_02_dashboard_identity_conflicts_block(self) -> None:
        td = self.td
        # 一致基线
        snapshot = td / "dashboard-snapshot.json"
        snapshot.write_text(json.dumps({**read_fixture(), "save_id": SID, "run_id": RID,
                                        "synthetic": True, "revision": 1}, ensure_ascii=False), encoding="utf-8")
        cp = run_cli("render_planning_map.py", "--input", str(snapshot), "--out-dir", str(td / "maps"),
                     "--name", "reg", "--dpi", "60", "--save-id", SID, "--run-id", RID,
                     "--synthetic", "true", "--revision", "1", "--out", str(td / "receipt.json"))
        self.assertEqual(cp.returncode, 0, cp.stderr[:300])
        summary = {"schema_version": 3, "save_id": SID, "run_id": RID, "synthetic": True, "city": "新港",
                   "profile": "full", "mode": "finite", "generated_at": "2026-12-19T10:00:00+08:00",
                   "revision": "1",
                   "identity": {"city": "新港", "save_id": SID, "run_id": RID, "synthetic": True,
                                "revision": "1"},
                   "status": "OK",
                   "steps": {"schema": {"ok": True, "status": "OK"},
                             "mode": {"ok": True, "status": "MANUAL_CONFIRMED"}}}
        (td / "summary.json").write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
        write_jsonl(td / "ts.jsonl", healthy_rows())
        decisions = {"schema_version": 2, "city": "新港", "save_id": SID, "run_id": RID, "synthetic": True,
                     "revision": "1",
                     "identity": {"city": "新港", "save_id": SID, "run_id": RID, "synthetic": True,
                                  "revision": "1"},
                     "cards": [{"title": "待拍板卡", "status": "待拍板",
                                "options": [{"name": "A", "pros": "快", "cons": "慢", "impact": "小"}],
                                "recommendation": "A"}]}
        (td / "decisions.json").write_text(json.dumps(decisions, ensure_ascii=False), encoding="utf-8")

        def render_dashboard(label: str, *, profile: Path | None = None, summary_path: Path | None = None,
                             ts_path: Path | None = None, receipt: Path | None = None,
                             decisions_path: Path | None = None) -> tuple[int, str]:
            out = td / f"dash-{label}.html"
            cp = run_cli("render_dashboard.py",
                         "--profile", str(profile or td / "profile.json"),
                         "--audit-summary", str(summary_path or td / "summary.json"),
                         "--timeseries", str(ts_path or td / "ts.jsonl"),
                         "--maps-dir", str(td / "maps"),
                         "--map-receipt", str(receipt or td / "receipt.json"),
                         "--decisions", str(decisions_path or td / "decisions.json"),
                         "--out", str(out))
            return cp.returncode, out.read_text(encoding="utf-8") if out.exists() else ""

        rc, text = render_dashboard("ok")
        self.assertEqual(rc, 0, "身份一致的驾驶舱应放行")
        self.assertNotIn("IDENTITY_MISMATCH", text)

        # summary 身份冲突
        bad_sum = json.loads(json.dumps(summary))
        bad_sum["save_id"] = "another-save"
        p = td / "summary-bad.json"
        p.write_text(json.dumps(bad_sum, ensure_ascii=False), encoding="utf-8")
        rc, text = render_dashboard("bad-summary", summary_path=p)
        self.assertEqual(rc, 1, "summary 身份冲突必须硬阻断")
        self.assertIn("IDENTITY", text)

        # 时序身份冲突
        bad_rows = healthy_rows()
        bad_rows[0] = {"t": "2027-01", "save_id": "another-save", "run_id": RID, "synthetic": True,
                       "metrics": {"cash": 1}}
        p = td / "ts-bad.jsonl"
        write_jsonl(p, bad_rows)
        rc, text = render_dashboard("bad-ts", ts_path=p)
        self.assertEqual(rc, 1, "时序身份冲突必须硬阻断")

        # 待拍板卡身份冲突
        bad_dec = json.loads(json.dumps(decisions))
        bad_dec["save_id"] = "another-save"
        p = td / "dec-bad.json"
        p.write_text(json.dumps(bad_dec, ensure_ascii=False), encoding="utf-8")
        rc, text = render_dashboard("bad-dec", decisions_path=p)
        self.assertEqual(rc, 1, "待拍板卡身份冲突必须硬阻断")

        # 地图回执身份冲突
        bad_rec = json.loads((td / "receipt.json").read_text(encoding="utf-8"))
        bad_rec["save_id"] = "another-save"
        bad_rec["identity"] = dict(bad_rec.get("identity") or {}, save_id="another-save")
        p = td / "receipt-bad.json"
        p.write_text(json.dumps(bad_rec, ensure_ascii=False), encoding="utf-8")
        rc, text = render_dashboard("bad-map", receipt=p)
        self.assertEqual(rc, 1, "地图回执身份冲突必须硬阻断")

        # 画像身份冲突（另一个 save 的画像）
        other_prof = td / "profile-other.json"
        dgm.detect(read_fixture(), city="新港", confirm="finite", unlock_all=False, save=True,
                   profile_path=other_prof, save_id="another-save", synthetic=True)
        rc, text = render_dashboard("bad-profile", profile=other_prof)
        self.assertEqual(rc, 1, "画像身份冲突必须硬阻断")

    @staticmethod
    def _committed_text(rel: str) -> str:
        """仓库里已提交的内容：实机验收时工作区的 logs 本来就会写入城市数据。没有 git 时读文件。"""
        try:
            return subprocess.run(["git", "-C", str(REPO), "show", f"HEAD:{rel}"], capture_output=True,
                                  check=True).stdout.decode("utf-8", errors="replace")
        except (OSError, subprocess.CalledProcessError):
            return (REPO / rel).read_text(encoding="utf-8", errors="replace")

    def test_p0_02_formal_logs_templates_have_no_legacy_city_residue(self) -> None:
        # 正式 logs 模板必须无“新港”业务残留；证据类文件（红队报告/教训本）单独豁免
        formal = ["logs/save-profile.json", "logs/pending-decisions.json",
                  "logs/metrics/timeseries.jsonl", "logs/agent-sessions.json",
                  "logs/spatial-registry.json", "logs/work-order-state.json", "logs/city-log.md"]
        for rel in formal:
            self.assertTrue((REPO / rel).is_file(), rel)
            self.assertNotIn("新港", self._committed_text(rel), f"{rel} 残留离线业务数据")
        profile = json.loads(self._committed_text("logs/save-profile.json"))
        self.assertEqual(profile.get("profiles"), {}, "正式画像模板必须为空模板")
        ts_lines = [l for l in self._committed_text("logs/metrics/timeseries.jsonl").splitlines() if l.strip()]
        self.assertEqual(ts_lines, [], "正式时序模板必须没有历史行")
        decisions = json.loads(self._committed_text("logs/pending-decisions.json"))
        self.assertEqual(decisions.get("cards"), [])
        # 证据类文件可以（且必须）保留历史叙述，不参与上述断言
        evidence = (REPO / "logs/manual-audit-report.md").read_text(encoding="utf-8", errors="replace")
        self.assertIn("P0", evidence)
        self.assertTrue((REPO / "logs/lessons-learned.md").is_file())


# --------------------------------------------------------------------------------------
# P0-03：权限负向注入 + 配置权限序 + 原子工单锁
# --------------------------------------------------------------------------------------
class P003PermissionAndLockTests(unittest.TestCase):
    def test_p0_03_sync_catches_injected_write_tools(self) -> None:
        real = sync_agents.parse_agent

        def inject(name: str, mutate):
            def wrapper(path: Path):
                a = real(path)
                if a.get("name") == name:
                    mutate(a)
                return a
            sync_agents.parse_agent = wrapper
            try:
                return sync_agents.build(write=False)
            finally:
                sync_agents.parse_agent = real

        # 规划局能写自己的方案分块，但偷加游戏工具必须被抓住
        res = inject("road-network-agent", lambda a: a.update(tools=list(a["tools"]) + ["mcp__cs2__build_road"]))
        self.assertFalse(res["ok"])
        self.assertTrue(any("road-network-agent" in e and "forbidden" in e for e in res["errors"]),
                        res["errors"])
        self.assertTrue(any("planner holds forbidden tools" in e for e in res["errors"]), res["errors"])

        # 只读 shell 专员偷加 Edit -> 同样抓住
        res = inject("snapshot-analyst", lambda a: a.update(tools=list(a["tools"]) + ["Edit"]))
        self.assertFalse(res["ok"])
        self.assertTrue(any("snapshot-analyst" in e for e in res["errors"]), res["errors"])

        # builder 输出上限回退到 20 -> 抓住
        res = inject("builder-ops", lambda a: a.update(output_limit_lines=20))
        self.assertFalse(res["ok"])
        self.assertTrue(any("output_limit_lines=20 expected=15" in e for e in res["errors"]),
                        res["errors"])

        # 基线必须仍然干净
        base = sync_agents.build(write=False)
        self.assertTrue(base["ok"], base["errors"][:5])
        self.assertEqual(base["writers"], ["builder-ops"])

    def test_p0_03_opencode_permissions_order_and_reachability(self) -> None:
        cfg = json.loads((REPO / "opencode.jsonc").read_text(encoding="utf-8"))
        # 顶层：Main/build 永远 deny cs2_*
        self.assertTrue(any(r["action"] == "cs2_*" and r["effect"] == "deny"
                            for r in cfg["permissions"]), cfg["permissions"])
        main_rules = cfg["agents"]["build"]["permissions"]
        self.assertTrue(any(r["action"] == "cs2_*" and r["effect"] == "deny" for r in main_rules))
        # builder 的 allow 必须排在 deny 之后（否则会被自身 deny 挡住）
        b = cfg["agents"]["builder-ops"]["permissions"]
        self.assertEqual(b[0], {"action": "*", "resource": "*", "effect": "deny"})
        deny_idx = [i for i, r in enumerate(b) if r["effect"] == "deny"]
        allow_idx = [i for i, r in enumerate(b)
                     if r["action"] == "cs2_*" and r["effect"] == "allow"]
        self.assertTrue(allow_idx, "builder-ops 必须有 cs2_* allow")
        self.assertTrue(all(i < min(allow_idx) for i in deny_idx),
                        f"deny 规则必须排在 cs2_* allow 之前: deny={deny_idx} allow={allow_idx}")
        # 非 builder 的 CS2 读角色只允许精确只读工具，且没有通配写
        for name in ("snapshot-analyst", "carto-visual-inspector", "road-network-agent"):
            rules = cfg["agents"][name]["permissions"]
            self.assertFalse(any(r["action"] == "cs2_*" and r["effect"] == "allow" for r in rules),
                             name)
        # redteam 仅报告路径
        rt = cfg["agents"]["redteam-auditor"]["permissions"]
        self.assertIn({"action": "edit", "resource": "*", "effect": "deny"}, rt)
        self.assertIn({"action": "edit", "resource": "logs/manual-audit-report.md",
                       "effect": "allow"}, rt)

    def test_p0_03_claude_hook_report_only_and_bridge_guard(self) -> None:
        def dec(payload: dict) -> str | None:
            r = sync_agents.evaluate_claude_hook(payload)
            return None if r is None else r["hookSpecificOutput"]["permissionDecision"]

        root = str(REPO)
        self.assertIn("CS2-SeaRoc", root)
        self.assertEqual(dec({"tool_name": "mcp__cs2__build_road", "agent_type": "",
                             "tool_input": {}}), "deny")
        with tempfile.TemporaryDirectory() as tmp:
            decision = sync_agents.evaluate_claude_hook(
                {"tool_name": "mcp__cs2__cs2_build_road", "agent_type": "builder-ops", "tool_input": {}},
                lock_path=Path(tmp) / "work-order.lock",
            )
            self.assertEqual(decision["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(dec({"tool_name": "mcp__cs2__build_road", "agent_type": "snapshot-analyst",
                             "tool_input": {}}), "deny")
        self.assertEqual(dec({"tool_name": "mcp__cs2__list_roads", "agent_type": "snapshot-analyst",
                             "tool_input": {}}), "allow")
        self.assertEqual(dec({"tool_name": "mcp__cs2__build_road", "agent_type": "carto-visual-inspector",
                             "tool_input": {}}), "deny")
        self.assertEqual(dec({"tool_name": "Write",
                             "tool_input": {"file_path": str(REPO / "logs/manual-audit-report.md")},
                             "agent_type": "redteam-auditor"}), "allow")
        self.assertEqual(dec({"tool_name": "Write",
                             "tool_input": {"file_path": str(REPO / "scripts/x.py")},
                             "agent_type": "redteam-auditor"}), "deny")
        self.assertEqual(dec({"tool_name": "Write",
                             "tool_input": {"file_path": str(REPO / "a.md")},
                             "agent_type": "road-network-agent"}), "deny")
        # 非 builder 经 Shell/HTTP 直连桥必须被拒
        for agent in ("snapshot-analyst", "carto-visual-inspector", "builder-ops", "", "general"):
            got = dec({"tool_name": "Bash", "agent_type": agent,
                       "tool_input": {"command": "curl http://127.0.0.1:8642/sim/control"}})
            self.assertEqual(got, "deny", agent)
        self.assertEqual(dec({"tool_name": "WebFetch", "agent_type": "",
                             "tool_input": {"url": "http://localhost:8642/"}}), "deny")
        self.assertEqual(dec({"tool_name": "Bash", "agent_type": "redteam-auditor",
                             "tool_input": {"command": "ls"}}), "deny")
        # 本地脚本放行（不返回 deny）
        self.assertIsNone(dec({"tool_name": "Bash", "agent_type": "carto-visual-inspector",
                               "tool_input": {"command": "python scripts/render_planning_map.py"}}))

        settings = json.loads((REPO / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertIn("Edit(/logs/manual-audit-report.md)", settings["permissions"]["allow"])
        matchers = [h["matcher"] for h in settings["hooks"]["PreToolUse"]]
        self.assertIn("mcp__cs2__.*", matchers)
        self.assertIn("Write|Edit|MultiEdit|NotebookEdit", matchers)
        self.assertIn("Bash|PowerShell|WebFetch", matchers)

    def test_shell_guard_tells_octal_loopback_from_readings(self) -> None:
        """八进制环回写法以 0 开头；读数“发电 177.3 MW”不是地址（2026-12-25 实机误拦）。"""
        def blocked(text: str) -> bool:
            got = sync_agents.evaluate_claude_hook({"tool_name": "Bash", "agent_type": "", "tool_input": {"command": text}})
            return got is not None

        for lead in ("0", "00"):
            for tail in (".1", ".0.1", ".0.0.1"):
                self.assertTrue(blocked(f"wget http://{lead}{177}{tail}/ping"), lead + tail)
        for reading in ("夜间发电 177.3 MW", "177.3", "用电 177.25，余量 12"):
            self.assertFalse(blocked(f"python fill.py '{reading}'"), reading)
        # 127 点几：尺寸和坐标放行（2026-12-25 实机误拦预制件资料），像地址的照拦。
        for size in ('{"size":{"x":80.0,"z":127.6}}', "x=127.25, z=-40", "长 127.6 m", "[127.6, 300]"):
            self.assertFalse(blocked(f"cat > a.json <<'E'\n{size}\nE"), size)
        port = 8000 + 643  # 不是桥的端口，单看地址写法
        for text in (f"open 127.1:{port}/ping", "open http://127.1/ping", "open user@127.1", "curl -s 127.1", "HOST=127.1; go $HOST", "nc 127.1 $P",
                     "python -c \"c=HTTPConnection('127.1', p)\"", "echo 127.0.1", "echo 127.0.0.1", "open 127.1/ping"):
            self.assertTrue(blocked(text), text)

    def test_p0_03_atomic_work_order_lock_failures(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lock = str(Path(td) / "work-order.lock")
            # 缺 run_id / 缺 synthetic / 缺或非法 revision 全部失败
            with self.assertRaises(ValueError):
                wol.acquire(save_id="S", wo_id="W", run_id="", synthetic=True, revision=1, lock_path=lock)
            with self.assertRaises(ValueError):
                wol.acquire(save_id="S", wo_id="W", run_id="R", synthetic=None, revision=1, lock_path=lock)
            with self.assertRaises(ValueError):
                wol.acquire(save_id="S", wo_id="W", run_id="R", synthetic=True, lock_path=lock)
            for bad_rev in (0, -1, True, "1", 1.5):
                with self.assertRaises(ValueError, msg=f"revision={bad_rev!r}"):
                    wol.acquire(save_id="S", wo_id="W", run_id="R", synthetic=True,
                                revision=bad_rev, lock_path=lock)
            with self.assertRaises(ValueError):
                wol.acquire(owner="main-session", save_id="S", wo_id="W", run_id="R",
                            synthetic=True, revision=1, lock_path=lock)
            self.assertFalse(wol.is_locked(lock))

            rec = wol.acquire(save_id="S", wo_id="W", run_id="R", synthetic=True,
                              revision=1, lock_path=lock)
            self.assertTrue(wol.is_locked(lock))
            self.assertEqual(rec["revision"], 1)
            # 重复获取必须失败（Single-Writer）
            with self.assertRaises(wol.LockBusyError):
                wol.acquire(save_id="S", wo_id="W2", run_id="R", synthetic=True,
                            revision=1, lock_path=lock)
            # 错误 token 不能释放
            with self.assertRaises(wol.LockOwnershipError):
                wol.release("wrong-token", lock_path=lock)
            self.assertTrue(wol.is_locked(lock))
            # 正确 token 可释放
            wol.release(rec["token"], lock_path=lock)
            self.assertFalse(wol.is_locked(lock))

            # 异常退出也必须释放（try/finally 语义）
            try:
                with wol.WorkOrderLock(save_id="S", wo_id="W3", run_id="R", synthetic=True,
                                       revision=1, lock_path=lock):
                    self.assertTrue(wol.is_locked(lock))
                    raise RuntimeError("boom")
            except RuntimeError:
                pass
            self.assertFalse(wol.is_locked(lock), "异常路径必须释放工单锁")
            # 未持锁释放
            with self.assertRaises(wol.LockNotHeldError):
                wol.release("anything", lock_path=lock)


# --------------------------------------------------------------------------------------
# P0-04：未知顶层字段
# --------------------------------------------------------------------------------------
class P004UnknownFieldTests(unittest.TestCase):
    def test_p0_04_unknown_top_level_field_is_rejected_and_dropped(self) -> None:
        data = read_fixture()
        bad = json.loads(json.dumps(data))
        bad["education"] = {"elementary": {"capacity": 100, "students": 0}}
        res = vss.validate(bad)
        self.assertFalse(res["ok"])
        self.assertIn("UNKNOWN_TOP_LEVEL_FIELD", res["error_codes"])
        self.assertTrue(any(e.startswith("UNKNOWN_TOP_LEVEL_FIELD: education") for e in res["errors"]),
                        res["errors"])
        # normalize 不得透传
        norm = sc.normalize_snapshot(bad)
        self.assertNotIn("education", norm)
        self.assertNotIn("education", sc.normalize_snapshot(data))
        # 不能出现教育饱和度绿灯
        with tempfile.TemporaryDirectory() as td:
            r = acs.audit(bad, mode="finite", mode_source="test", city_log=Path(td) / "cl.md")
        edu = r["summary"].get("education")
        self.assertTrue(edu in (None, {}, {"status": sc.UNOBSERVABLE}) or not any(
            isinstance(v, dict) and "saturation_pct" in v for v in (edu or {}).values()),
            f"不得输出饱和度绿灯: {edu}")
        self.assertFalse(any("EDUCATION" in i["code"] for i in r["issues"]), r["issues"])
        obs = [o for o in r["observability"] if o["metric"] == "education_capacity_enrollment"]
        self.assertTrue(obs and obs[0]["status"] == sc.UNOBSERVABLE, obs)
        # 对照：合法夹具本身必须通过
        self.assertTrue(vss.validate(data)["ok"], vss.validate(data)["errors"])


# --------------------------------------------------------------------------------------
# P0-05：限流截断
# --------------------------------------------------------------------------------------
class P005CoverageTruncationTests(unittest.TestCase):
    def test_p0_05_fixture_has_complete_coverage(self) -> None:
        res = vss.validate(read_fixture())
        self.assertTrue(res["ok"], res["errors"])
        self.assertTrue(res["coverage_complete"])
        self.assertEqual(res["coverage_status"], "OK")
        self.assertEqual(res["coverage"]["issues"], [])

    def test_p0_05_every_truncated_block_is_coverage_incomplete(self) -> None:
        cases = [
            ("roads", "totalMatches", 9999),
            ("roads", "returned", 1),
            ("buildings", "totalMatches", 9999),
            ("buildings", "returned", 1),
            ("map_tiles", "totalMatches", 9),
            ("map_tiles", "returned", 3),
            ("objects", "totalMatches", 6),
            ("objects", "returned", 2),
        ]
        for block, field, value in cases:
            with self.subTest(block=block, field=field):
                data = json.loads(json.dumps(read_fixture()))
                data[block][field] = value
                res = vss.validate(data)
                self.assertFalse(res["ok"], f"{block}.{field}={value} 不得通过")
                self.assertFalse(res["coverage_complete"])
                self.assertEqual(res["coverage_status"], "COVERAGE_INCOMPLETE")
                self.assertIn("COVERAGE_INCOMPLETE", res["error_codes"])
                self.assertTrue(any("COVERAGE_INCOMPLETE" in e for e in res["errors"]), res["errors"])
        # road_graph 独立截断
        data = json.loads(json.dumps(read_fixture()))
        data["road_graph"]["roadsMatched"] = 9999
        res = vss.validate(data)
        self.assertFalse(res["ok"])
        self.assertEqual(res["coverage_status"], "COVERAGE_INCOMPLETE")
        self.assertTrue(any("road_graph" in e for e in res["errors"]), res["errors"])
        # 声明与数组不一致（tm != ret）
        data = json.loads(json.dumps(read_fixture()))
        data["roads"]["totalMatches"] = 12
        res = vss.validate(data)
        self.assertFalse(res["ok"])
        self.assertTrue(any("COVERAGE_INCOMPLETE" in e and "roads" in e for e in res["errors"]),
                        res["errors"])


# --------------------------------------------------------------------------------------
# P0-06：冷却期按指标域生效
# --------------------------------------------------------------------------------------
class P006CooldownAndT1Tests(unittest.TestCase):
    def test_p0_06_garbage_t1_overrides_tax_cooldown(self) -> None:
        series = [
            {"t": "2027-01", "metrics": {"garbage_load_pct": 70, "cash": 50000,
                                         "elementary_saturation_pct": 60}, "interventions": []},
            {"t": "2027-02", "metrics": {"garbage_load_pct": 96, "cash": 40000,
                                         "elementary_saturation_pct": 65},
             "interventions": [{"type": "tax_fare", "name": "税率+2%", "t": "2027-02"}]},
            {"t": "2027-03", "metrics": {"garbage_load_pct": 100, "cash": 30000,
                                         "elementary_saturation_pct": 70}, "interventions": []},
        ]
        res = ft.forecast(series)
        m = {x["metric"]: x for x in res["forecasts"]}
        g = m["garbage_load_pct"]
        self.assertEqual(g["severity"], "breached")
        self.assertEqual(g["status"], "T1_REDLINE_OVERRIDE")
        self.assertFalse(g["rollback_blocked"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "T1_REDLINE_OVERRIDE")
        self.assertGreaterEqual(res["summary"]["t1_redline_override"], 1)

    def test_p0_06_tax_cooldown_does_not_freeze_garbage_or_school(self) -> None:
        series = [
            {"t": "2027-01", "metrics": {"garbage_load_pct": 40, "cash": 50000,
                                         "elementary_saturation_pct": 60}, "interventions": []},
            {"t": "2027-02", "metrics": {"garbage_load_pct": 45, "cash": 45000,
                                         "elementary_saturation_pct": 62},
             "interventions": [{"type": "tax_fare", "name": "税率", "t": "2027-02"}]},
            {"t": "2027-03", "metrics": {"garbage_load_pct": 50, "cash": 40000,
                                         "elementary_saturation_pct": 64}, "interventions": []},
        ]
        res = ft.forecast(series)
        m = {x["metric"]: x for x in res["forecasts"]}
        self.assertEqual(m["garbage_load_pct"]["status"], "OK")
        self.assertFalse(m["garbage_load_pct"]["rollback_blocked"])
        self.assertEqual(m["elementary_saturation_pct"]["status"], "OK")
        self.assertFalse(m["elementary_saturation_pct"]["rollback_blocked"])
        self.assertEqual(m["cash"]["status"], "IN_COOLDOWN")
        self.assertTrue(m["cash"]["rollback_blocked"])
        cats = {c["category"]: c for c in res["cooldowns"]}
        self.assertEqual(cats["tax_fare"]["affected_metrics"],
                         sorted(["cash", "land_value_index", "high_rent_pct"]))

    def test_p0_06_school_only_freezes_education(self) -> None:
        series = [
            {"t": "2027-01", "metrics": {"elementary_saturation_pct": 50, "cash": 100000},
             "interventions": [{"type": "school", "name": "新建小学", "t": "2027-01"}]},
            {"t": "2027-02", "metrics": {"elementary_saturation_pct": 55, "cash": 90000},
             "interventions": []},
        ]
        res = ft.forecast(series)
        m = {x["metric"]: x for x in res["forecasts"]}
        self.assertEqual(m["elementary_saturation_pct"]["status"], "IN_COOLDOWN")
        self.assertTrue(m["elementary_saturation_pct"]["rollback_blocked"])
        self.assertEqual(m["cash"]["status"], "OK")
        self.assertFalse(m["cash"]["rollback_blocked"])
        self.assertEqual(res["cooldowns"][0]["affected_metrics"], ["elementary_saturation_pct"])

    def test_p0_06_explicit_metrics_scope_and_unmapped_not_global(self) -> None:
        explicit = [
            {"t": "2027-01", "metrics": {"cash": 100, "high_rent_pct": 30},
             "interventions": [{"type": "custom", "name": "y", "metrics": ["cash"]}]},
            {"t": "2027-02", "metrics": {"cash": 90, "high_rent_pct": 31}, "interventions": []},
        ]
        res = ft.forecast(explicit)
        m = {x["metric"]: x for x in res["forecasts"]}
        self.assertEqual(m["cash"]["status"], "IN_COOLDOWN")
        self.assertEqual(m["high_rent_pct"]["status"], "OK")
        self.assertEqual(res["cooldowns"][0]["affected_metrics"], ["cash"])

        unmapped = [
            {"t": "2027-01", "metrics": {"cash": 100},
             "interventions": [{"type": "mystery_widget", "name": "x"}]},
            {"t": "2027-02", "metrics": {"cash": 90}, "interventions": []},
        ]
        res2 = ft.forecast(unmapped)
        self.assertEqual(res2["cooldowns"][0]["scope"], "unmapped")
        self.assertIn("UNMAPPED_INTERVENTION_SCOPE", res2["cooldowns"][0]["warning"])
        self.assertEqual(res2["cooldowns"][0]["affected_metrics"], [])
        self.assertTrue(all(x["status"] == "OK" for x in res2["forecasts"]),
                        res2["forecasts"])


# --------------------------------------------------------------------------------------
# P1 回归
# --------------------------------------------------------------------------------------
class P1RegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls._tmp.name)
        cls.fx = read_fixture()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    # --- P1-01 冬季峰值与缺数据计数 ---
    def test_p1_winter_peak_is_null_with_estimated_counterpart(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            r = acs.audit(self.fx, mode="finite", mode_source="test", city_log=Path(td) / "cl.md")
        elec = r["summary"]["electricity"]
        self.assertIsNone(elec["winter_peak_demand_mw"], "实测冬季峰值必须为 null")
        self.assertIsNone(elec["winter_reserve_pct"])
        self.assertIsNone(elec["generation_reserve_pct"])
        self.assertTrue(elec["winter_peak_estimated"])
        self.assertEqual(elec["winter_peak_status"], sc.UNOBSERVABLE)
        self.assertIn("estimated_winter_peak_demand_mw", elec)
        self.assertIn("estimated_winter_reserve_pct", elec)
        self.assertIsInstance(elec["estimated_winter_peak_demand_mw"], (int, float))
        codes = {i["code"] for i in r["issues"]}
        adv = {a["code"] for a in r.get("advisories", [])}
        self.assertIn("ELECTRICITY_WINTER_PEAK_UNOBSERVABLE", codes | adv)

    def test_p1_missing_company_import_leisure_counts_are_null(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            r = acs.audit(self.fx, mode="finite", mode_source="test", city_log=Path(td) / "cl.md")
        s = r["summary"]
        self.assertIsNone(s["bad_company_clusters"], "缺企业数据不得报 0")
        self.assertIsNone(s["imports_high"], "缺进口数据不得报 0")
        self.assertIsNone(s["leisure_overcrowded"])
        self.assertIsNone(s["leisure_underused"])
        self.assertIsNone(s["garbage_overflow"])
        obs = {o["metric"]: o for o in r["observability"]}
        for metric in ("company_rent_profit_complaints", "import_dependence_exact_share",
                       "leisure_venue_capacity_visitors", "garbage_processing_backlog"):
            self.assertEqual(obs[metric]["status"], sc.UNOBSERVABLE, metric)

    # --- P1-02 service_budgets 数组 ---
    def test_p1_service_budgets_is_vendor_array(self) -> None:
        row = [m for m in sc.matrix_rows() if m["id"] == "service_budgets_state"][0]
        self.assertIn("services[{name,budgetPercent,efficiencyPercent,estimatedUpkeep,buildings}]",
                      row["source"])
        data = json.loads(json.dumps(self.fx))
        data["service_budgets"] = {"services": [{"name": "Garbage", "budgetPercent": 100,
                                                 "efficiencyPercent": 100, "estimatedUpkeep": 100,
                                                 "buildings": 3}]}
        res = vss.validate(data)
        self.assertTrue(res["ok"], res["errors"])
        bad = json.loads(json.dumps(self.fx))
        bad["service_budgets"] = {"services": "oops"}
        res2 = vss.validate(bad)
        self.assertFalse(res2["ok"])
        self.assertTrue(any("service_budgets" in e for e in res2["errors"]), res2["errors"])

    # --- P1-03 z_layer ---
    def test_p1_z_layer_relative_datum_and_tolerance(self) -> None:
        terrain = {"elevation": [[5.0]], "cell_m": 8.0, "x0": 0.0, "z0": 0.0}
        ok = sc.z_layer_from_road_y(15.0, terrain, x=0, z=0)
        self.assertEqual(ok["datum"], "relative_to_terrain_m")
        self.assertEqual(ok["z_offset_m"], 10.0)
        self.assertEqual(ok["z_layer"], "+10m")
        self.assertEqual(ok["status"], "OK")
        oot = sc.z_layer_from_road_y(12.5, terrain, x=0, z=0)
        self.assertEqual(oot["z_offset_m"], 7.5)
        self.assertIsNone(oot["z_layer"], "超差不得硬贴 z_layer 标签")
        self.assertFalse(oot["within_tolerance"])
        self.assertEqual(oot["status"], "OUT_OF_TOLERANCE")
        self.assertEqual(oot["nearest_z_layer"], "+10m")
        unknown = sc.z_layer_from_road_y(None, terrain, x=0, z=0)
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertTrue(unknown["unknown"])
        self.assertIsNone(unknown["z_layer"])
        self.assertIn("+10m", sc.Z_LAYER_OFFSETS_M)
        # 真值表必须写明 datum 与超差/缺数据口径
        zrow = [m for m in sc.matrix_rows() if m["id"] == "z_layer_from_road_y"][0]
        self.assertIn("relative_to_terrain_m", zrow["source"])
        self.assertIn("UNKNOWN", zrow["source"])

    # --- P1-04/05/06 生成物与权限 ---
    def test_p1_skills_identical_across_four_roots(self) -> None:
        roots = [REPO / "docs/skills", REPO / ".claude/skills", REPO / ".opencode/skills",
                 REPO / ".agents/skills"]
        skills = sorted(p.name for p in (REPO / "docs/skills").iterdir() if p.is_dir())
        self.assertEqual(len(skills), 4)
        for skill in skills:
            digests = []
            for root in roots:
                f = root / skill / "SKILL.md"
                self.assertTrue(f.is_file(), str(f))
                digests.append(hashlib.sha256(f.read_bytes()).hexdigest())
            self.assertEqual(len(set(digests)), 1, f"{skill} 四端字节不一致")
        # Codex 0.164.0 只扫描 .agents/skills
        self.assertTrue((REPO / ".agents/skills").is_dir())

    def test_p1_redteam_report_write_permission(self) -> None:
        reg = json.loads((REPO / "docs/agents/REGISTRY.json").read_text(encoding="utf-8"))
        rt = reg["agents"]["redteam-auditor"]
        self.assertEqual(rt["write_scope"], "logs/manual-audit-report.md")
        self.assertFalse(rt["write"])
        self.assertTrue(rt["has_write_tools"])
        self.assertEqual(reg["permission_check"]["report_writers"], ["redteam-auditor"])
        self.assertEqual(reg["permission_check"]["writers"], ["builder-ops"])
        doc = (REPO / "docs/agents/redteam-auditor.md").read_text(encoding="utf-8")
        self.assertIn("logs/manual-audit-report.md", doc)
        settings = json.loads((REPO / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertIn("Edit(/logs/manual-audit-report.md)", settings["permissions"]["allow"])

    def test_p1_builder_output_limit_is_15(self) -> None:
        a = sync_agents.parse_agent(REPO / "docs/agents/builder-ops.md")
        self.assertEqual(a["output_limit_lines"], 15)
        reg = json.loads((REPO / "docs/agents/REGISTRY.json").read_text(encoding="utf-8"))
        self.assertEqual(reg["agents"]["builder-ops"]["output_limit_lines"], 15)
        for name, meta in reg["agents"].items():
            self.assertEqual(meta["output_limit_lines"], 15 if name == "builder-ops" else 20, name)

    # --- P1-09 风向未知 1000 m ---
    def test_p1_wind_unknown_1000m_conservative_buffer(self) -> None:
        base_text = (FIXTURES / "find_buildable.json").read_text(encoding="utf-8")
        data = json.loads(base_text)
        data["wind"] = {}
        res = fbz.find_buildable(data)
        th = res["thresholds"]
        self.assertFalse(th["wind_known"])
        self.assertEqual(th["wind_unknown_conservative_buffer_m"], 1000.0)
        self.assertEqual(res["summary"]["pollution_buffer_mode"], "wind_unknown_conservative_1000m")
        self.assertTrue(res["summary"]["wind_unknown_conservative_buffer_applied"])
        # 已知风向走基础半径
        res2 = fbz.find_buildable(json.loads(base_text))
        self.assertTrue(res2["thresholds"]["wind_known"])
        self.assertEqual(res2["summary"]["pollution_buffer_mode"], "downwind_known")
        self.assertFalse(res2["summary"]["wind_unknown_conservative_buffer_applied"])
        # audit_city_systems 同口径
        with tempfile.TemporaryDirectory() as td:
            r = acs.audit(self.fx, mode="finite", mode_source="test", city_log=Path(td) / "cl.md")
        self.assertEqual(r["summary"].get("wind_status"), sc.UNOBSERVABLE)

    # --- P1-10 TIA 准入边界 ---
    def test_p1_tia_admission_boundaries(self) -> None:
        def tia(**over):
            base = {"blocks": 2, "population": 5000, "population_increment": 500,
                    "vc_ratio": 0.8, "vc_confirmed": True}
            base.update(over)
            return acs.evaluate_tia_admission({"tia": base})

        ok = tia()
        self.assertTrue(ok["admitted"])
        self.assertEqual(ok["population_limit_10pct"], 500.0)
        self.assertEqual(ok["population_limit_15pct"], 750.0)
        codes = lambda r: {v["code"] for v in r["violations"]}  # noqa: E731
        self.assertIn("TIA_BLOCKS_EXCEEDED", codes(tia(blocks=3)))
        self.assertIn("TIA_POPULATION_INCREMENT_EXCEEDED", codes(tia(population_increment=751)))
        self.assertTrue(tia(population_increment=750)["admitted"])
        self.assertIn("TIA_POPULATION_INCREMENT_ABOVE_10PCT",
                      {w["code"] for w in tia(population_increment=600)["warnings"]})
        self.assertTrue(tia(population_increment=600)["admitted"])
        self.assertIn("TIA_VC_EXCEEDED", codes(tia(vc_ratio=0.86)))
        self.assertIn("TIA_VC_UNCONFIRMED", codes(tia(vc_confirmed=False)))
        self.assertIn("TIA_VC_MISSING", codes(tia(vc_ratio=None)))
        # 0 人口白纸开荒：固定 bootstrap 上限，不套 10%–15%
        boot = tia(population=0, population_increment=1200, blocks=1, vc_ratio=0.5)
        self.assertTrue(boot["bootstrap"])
        self.assertTrue(boot["admitted"])
        self.assertIn("TIA_BOOTSTRAP_INCREMENT_EXCEEDED",
                      codes(tia(population=0, population_increment=1201, blocks=1, vc_ratio=0.5)))
        self.assertIn("TIA_INCREMENT_NONPOSITIVE", codes(tia(population=0, population_increment=0)))

    # --- P1-11 无需求点：26000 人口必须 DATA_MISSING；0 人口白纸开荒才 BOOTSTRAP ---
    def test_p1_bootstrap_full_suite_is_not_error(self) -> None:
        # 人口 26000 且无需求点/建筑：数据缺失，绝不按 BOOTSTRAP 健康放行
        missing = json.loads(json.dumps(self.fx))
        missing["buildings"] = {"totalMatches": 0, "returned": 0, "buildings": []}
        self.assertTrue(vss.validate(missing)["ok"], vss.validate(missing)["errors"])
        cov_missing = csc.check(missing)
        self.assertEqual(cov_missing["status"], "DATA_MISSING")
        self.assertFalse(cov_missing["health_ok"])
        self.assertFalse(cov_missing["city_health_ok"])
        self.assertEqual(cov_missing["reason"], "DEMAND_DATA_MISSING")
        res_missing = run_audit.run(data=missing, suite="full", mode_arg="finite",
                                    state_profile=self.td / "np.json", city="数据缺失城",
                                    timeseries=self.td / "empty.jsonl",
                                    out_dir=self.td / "snap-missing",
                                    save_id=SID, run_id=RID, synthetic=True)
        self.assertTrue(res_missing["pipeline_ok"], res_missing["steps"])
        self.assertFalse(res_missing["city_health_ok"])
        self.assertFalse(res_missing["build_allowed"])
        cov_step = res_missing["steps"]["service_coverage"]
        self.assertEqual(cov_step["status"], "DATA_MISSING")
        self.assertFalse(cov_step["health_ok"])
        self.assertNotIn("service_coverage", res_missing["bootstrap_steps"])
        detail = json.loads(Path(cov_step["output"]).read_text(encoding="utf-8"))
        self.assertEqual(detail["summary"]["critical_services"], [])

        # 0 人口白纸开荒：才允许 BOOTSTRAP，full 体检不是 ERROR
        data = json.loads(json.dumps(self.fx))
        data["buildings"] = {"totalMatches": 0, "returned": 0, "buildings": []}
        data["city_overview"]["population"] = 0
        data["city_overview"]["populationWithMoveIn"] = 0
        self.assertTrue(vss.validate(data)["ok"], vss.validate(data)["errors"])
        res = run_audit.run(data=data, suite="full", mode_arg="finite",
                            state_profile=self.td / "np.json", city="白纸城",
                            timeseries=self.td / "empty.jsonl", out_dir=self.td / "snap-boot",
                            save_id=SID, run_id=RID, synthetic=True)
        self.assertTrue(res["pipeline_ok"], res["steps"])
        cov = res["steps"]["service_coverage"]
        self.assertEqual(cov["status"], "BOOTSTRAP")
        self.assertTrue(cov["ok"])
        self.assertNotEqual(cov["status"], "ERROR")
        self.assertIn("service_coverage", res["bootstrap_steps"])
        detail = json.loads(Path(cov["output"]).read_text(encoding="utf-8"))
        self.assertEqual(detail["reason"], "NOT_APPLICABLE")
        self.assertFalse(detail["applicable"])
        self.assertIn("不得视为 100% 覆盖", detail["summary"]["note"])
        self.assertEqual(detail["summary"]["demand_points"], 0)

    # --- P1-15 水深 0.2 m 被排除 ---
    def test_p1_water_depth_02m_is_excluded(self) -> None:
        raw = json.loads((FIXTURES / "find_buildable.json").read_text(encoding="utf-8"))
        rows = len(raw["grid"]["elevation"])
        cols = len(raw["grid"]["elevation"][0])
        dry = None
        for j in range(rows):
            for i in range(cols):
                if not raw["grid"]["water"][j][i]:
                    dry = (j, i)
                    break
            if dry:
                break
        self.assertIsNotNone(dry, "夹具必须有非水域格")

        def with_depth(value: float) -> dict:
            data = json.loads(json.dumps(raw))
            data["grid"]["water_depth"] = [[0.0] * cols for _ in range(rows)]
            data["grid"]["water_depth"][dry[0]][dry[1]] = value
            return data

        res = fbz.find_buildable(with_depth(0.2))
        self.assertEqual(res["thresholds"]["water_depth_m"], 0.05)
        self.assertGreaterEqual(res["summary"]["rejected"]["water"], 1)
        # 0.05 m 以上即判水：0.2 m 被排除，0.04 m 不会被同一格计入水域
        res2 = fbz.find_buildable(with_depth(0.04))
        self.assertEqual(res["summary"]["rejected"]["water"],
                         res2["summary"]["rejected"]["water"] + 1)

    # --- P1-12 ENDPOINTS_ONLY 地图与噪声人工复核 ---
    def test_p1_endpoints_only_map_receipt_and_noise_manual_review(self) -> None:
        cp = run_cli("render_planning_map.py", "--input", str(SRC_FIXTURE),
                     "--out-dir", str(self.td / "maps"), "--name", "ep", "--dpi", "60",
                     "--save-id", SID, "--run-id", RID, "--synthetic", "true",
                     "--out", str(self.td / "receipt-ep.json"))
        self.assertEqual(cp.returncode, 0, cp.stderr[:400])
        rec = json.loads((self.td / "receipt-ep.json").read_text(encoding="utf-8"))
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["geometry_fidelity"], sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY)
        self.assertEqual(rec["road_centerline_geometry"], sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY)
        self.assertIn("endpoint chords", rec["geometry_note"])
        self.assertTrue(Path(rec["map_path"]).is_file())
        # 绘图必须用虚线弦线而不是直线
        src = (SCRIPTS / "render_planning_map.py").read_text(encoding="utf-8")
        self.assertIn('linestyle=(0, (4, 2)) if endpoints_only else "-"', src)
        self.assertIn("道路中心线为端点弦线 (ENDPOINTS_ONLY)", src)
        # 路网体检同样标注
        import audit_road_hierarchy as arh
        rh = arh.audit(self.fx)
        self.assertEqual(rh["geometry_fidelity"], sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY)
        # 噪声必须人工复核
        with tempfile.TemporaryDirectory() as td:
            r = acs.audit(self.fx, mode="finite", mode_source="test", city_log=Path(td) / "cl.md")
        codes = {a["code"] for a in r.get("advisories", [])}
        self.assertIn("NOISE_GEOMETRY_ENDPOINTS_ONLY", codes)
        self.assertTrue(r["summary"]["noise_manual_review_required"])
        self.assertEqual(r["summary"]["noise_geometry_fidelity"], "ENDPOINTS_ONLY")
        self.assertEqual(r["summary"]["noise_violations_status"], sc.UNOBSERVABLE)

    # --- P1-13 BRIDGE_OFFLINE 禁止旧数据 ---
    def test_p1_bridge_offline_blocks_stale_data(self) -> None:
        res = run_audit.run(data={}, suite="full", bridge_offline=True,
                            state_profile=REPO / "logs/save-profile.json",
                            timeseries=REPO / "logs/metrics/timeseries.jsonl",
                            out_dir=self.td / "snap-bridge", save_id=SID, run_id=RID, synthetic=True)
        self.assertFalse(res["ok"])
        self.assertFalse(res["pipeline_ok"])
        self.assertFalse(res["build_allowed"])
        self.assertEqual(res["status"], "BRIDGE_OFFLINE")
        self.assertTrue(res["bridge_offline"])
        self.assertTrue(res["stale_data_rejected"])
        self.assertFalse(res["reused_old_data"])
        self.assertEqual(list(res["steps"].keys()), ["bridge"])
        self.assertEqual(res["forbidden_actions"],
                         ["build", "write_timeseries", "reuse_old_snapshot", "reuse_old_profile",
                          "reuse_old_map_receipt", "reuse_old_decisions"])
        self.assertEqual(res["allowed_actions"], ["human_screenshot_consult_only"])
        self.assertIn("BRIDGE_OFFLINE", res["build_blockers"])
        # 画像层同样拒绝
        det = dgm.detect({}, bridge_offline=True, profile_path=REPO / "logs/save-profile.json",
                         save_id=SID, synthetic=True)
        self.assertEqual(det["status"], "BRIDGE_OFFLINE")
        self.assertFalse(det["build_allowed"])
        self.assertTrue(det["stale_data_rejected"])
        # CLI 也必须非零退出
        cp = run_cli("run_audit.py", "--bridge-offline", "--profile", "full", "--save-id", SID,
                     "--run-id", RID, "--synthetic", "true", "--out", str(self.td / "bo.json"),
                     "--out-dir", str(self.td / "bo-snap"))
        self.assertEqual(cp.returncode, 1)
        bo = json.loads((self.td / "bo.json").read_text(encoding="utf-8"))
        self.assertEqual(bo["status"], "BRIDGE_OFFLINE")

    # --- P1-14 分册（行限已松绑为建议 200–500 行软区间，仅 advisory 告警，不作硬失败） ---
    def test_p1_manuals_line_range_no_truncation_no_duplicates(self) -> None:
        import re
        import warnings
        manuals = sorted((REPO / "docs/manual").glob("[0-9][0-9]-*.md"))
        self.assertEqual(len(manuals), 15)
        for p in manuals:
            text = p.read_text(encoding="utf-8")
            lines = text.splitlines()
            with self.subTest(manual=p.name):
                # 软区间：建议 200–500 行（越界只 warnings.warn，绝不硬失败）；
                # 120 行仅为防空/严重残缺的安全地板（非 220 行硬上限），不得为凑行数截断句子/砍阈值。
                self.assertGreaterEqual(len(lines), 120, p.name)
                if not 200 <= len(lines) <= 500:
                    warnings.warn(f"{p.name}: {len(lines)} 行不在建议区间 200–500（advisory，不阻断）",
                                  stacklevel=2)
                self.assertEqual(sum(1 for l in lines if l.strip().startswith("```")) % 2, 0)
                # 无截断阈值（如 v/c ≤0）
                self.assertFalse([l for l in lines if re.search(r"[≤<]\s*0(?![.\d])\s*$", l)],
                                 f"{p.name} 存在被截断的阈值")
                # 无重复段落（引用行除外）
                body = [l for l in lines if len(l.strip()) > 18
                        and "国标:" not in l and "论文:" not in l and "机制:" not in l
                        and not set(l.strip()) <= set("|-: ")]
                dup = {l for l in body if body.count(l) > 1}
                self.assertFalse(dup, f"{p.name} 重复段: {list(dup)[:2]}")
        # 已修截断的具体回归
        t02 = (REPO / "docs/manual/02-rail-and-transit.md").read_text(encoding="utf-8")
        self.assertFalse([l for l in t02.splitlines() if l.rstrip().endswith("换乘")])
        self.assertRegex(t02, r"同枢纽跨模式换乘[^\n]*150 m")
        self.assertIn("平面直线，不能证明通道步行长度", t02)
        t05 = (REPO / "docs/manual/05-zoning-and-housing.md").read_text(encoding="utf-8")
        self.assertIn("1200", t05)
        self.assertFalse(re.search(r"(?<!\d)120(?!\d)", t05))
        self.assertIn("TIA_DEFAULT_MAX_VC=0.85", t05)
        t10 = (REPO / "docs/manual/10-aesthetics-policy-perf.md").read_text(encoding="utf-8")
        self.assertRegex(t10, r"(?m)^> 状态：.*DRAFT")
        self.assertIn("2026-12-20", t10)
        self.assertIn("2026-12-20 封板", t10)

    def test_index_distinguishes_current_candidate_and_historical_approval(self) -> None:
        idx = (REPO / "docs/manual/INDEX.md").read_text(encoding="utf-8")
        status_line = idx.splitlines()[2]
        self.assertIn("DRAFT", status_line)
        self.assertNotIn("AUDITED", status_line)
        self.assertNotIn("PENDING_REAUDIT", status_line)
        historical = next(l for l in idx.splitlines() if l.startswith("> 历史审核状态"))
        self.assertIn("AUDITED", historical)
        self.assertIn("2026-12-20", historical)

    # --- P1 身份切换 fail-closed + reset ---
    def test_p1_identity_switch_fail_closed_with_reset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            reg = str(Path(td) / "reg.json")
            self.assertEqual(spatial_registry.main(["--file", reg, "init"]), 0)
            self.assertEqual(spatial_registry.main(["--file", reg, "add-anchor", "A", "0", "0",
                                                    "--save-id", SID, "--synthetic", "true",
                                                    "--z-layer", "+10m"]), 0)
            # 无身份写入必须失败
            self.assertEqual(spatial_registry.main(["--file", reg, "add-anchor", "X", "8", "8", "--z-layer", "0m"]), 2)
            # 不同 save 必须 fail-closed（不 reset 不得写入）
            self.assertEqual(spatial_registry.main(["--file", reg, "add-anchor", "B", "8", "8", "--z-layer", "0m",
                                                    "--save-id", "other-save", "--synthetic",
                                                    "true"]), 2)
            data = json.loads(Path(reg).read_text(encoding="utf-8"))
            self.assertEqual(list(data["anchors"]), ["A"])
            self.assertEqual(data["identity"]["save_id"], SID)
            # synthetic 不一致同样 fail-closed
            self.assertEqual(spatial_registry.main(["--file", reg, "add-anchor", "B", "8", "8", "--z-layer", "0m",
                                                    "--save-id", SID, "--confirm-live", "true"]), 2)
            # 显式 --reset 才可切换身份
            self.assertEqual(spatial_registry.main(["--file", reg, "add-anchor", "B", "8", "8", "--z-layer", "0m",
                                                    "--save-id", "other-save", "--synthetic",
                                                    "true", "--reset"]), 0)
            data = json.loads(Path(reg).read_text(encoding="utf-8"))
            self.assertEqual(list(data["anchors"]), ["B"])
            self.assertEqual(data["identity"]["save_id"], "other-save")

            led = str(Path(td) / "led.json")
            self.assertEqual(session_ledger.main(["--file", led, "init"]), 0)
            self.assertEqual(session_ledger.main(["--file", led, "record", "--agent",
                                                  "road-network-agent", "--session-id", "s1",
                                                  "--turn-count", "5", "--save-id", SID,
                                                  "--synthetic", "true"]), 0)
            self.assertEqual(session_ledger.main(["--file", led, "record", "--agent",
                                                  "road-network-agent", "--session-id", "s1",
                                                  "--turn-count", "6"]), 2)
            self.assertEqual(session_ledger.main(["--file", led, "record", "--agent",
                                                  "road-network-agent", "--session-id", "s1",
                                                  "--turn-count", "6", "--save-id", "other-save",
                                                  "--synthetic", "true"]), 2)
            led_data = json.loads(Path(led).read_text(encoding="utf-8"))
            self.assertEqual(led_data["identity"]["save_id"], SID)
            self.assertEqual(session_ledger.main(["--file", led, "record", "--agent",
                                                  "road-network-agent", "--session-id", "s1",
                                                  "--turn-count", "6", "--save-id", "other-save",
                                                  "--synthetic", "true", "--reset"]), 0)
            led_data = json.loads(Path(led).read_text(encoding="utf-8"))
            self.assertEqual(led_data["identity"]["save_id"], "other-save")

    # --- 地图回执三元组 ---
    def test_p1_map_receipt_identity_triple(self) -> None:
        cp = run_cli("render_planning_map.py", "--input", str(SRC_FIXTURE),
                     "--out-dir", str(self.td / "maps-triple"), "--name", "triple", "--dpi", "60",
                     "--save-id", SID, "--run-id", RID, "--synthetic", "true",
                     "--out", str(self.td / "receipt-triple.json"))
        self.assertEqual(cp.returncode, 0, cp.stderr[:300])
        rec = json.loads((self.td / "receipt-triple.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["save_id"], SID)
        self.assertEqual(rec["run_id"], RID)
        self.assertIs(rec["synthetic"], True)
        self.assertEqual(rec["revision"], 1)
        self.assertEqual(rec["identity"], {"city": rec["city"], "save_id": SID, "run_id": RID,
                                           "synthetic": True, "revision": 1})
        self.assertTrue(rec["identity_complete"])
        # 缺身份必须拒绝生成
        cp2 = run_cli("render_planning_map.py", "--input", str(SRC_FIXTURE),
                      "--out-dir", str(self.td / "maps-triple"), "--name", "noid", "--dpi", "60",
                      "--out", str(self.td / "receipt-noid.json"))
        self.assertEqual(cp2.returncode, 2)
        rec2 = json.loads((self.td / "receipt-noid.json").read_text(encoding="utf-8"))
        self.assertFalse(rec2["ok"])
        self.assertEqual(rec2["code"], "MISSING_SAVE_ID")
        self.assertEqual(rec2["status"], sc.UNOBSERVABLE)
        # demo 缺 run_id 同样拒绝（不得自动生成 run_id 后放行）
        cp3 = run_cli("render_planning_map.py", "--input", str(SRC_FIXTURE),
                      "--out-dir", str(self.td / "maps-triple"), "--name", "norun", "--dpi", "60",
                      "--out", str(self.td / "receipt-norun.json"),
                      "--save-id", SID, "--synthetic", "true")
        self.assertEqual(cp3.returncode, 2, cp3.stderr[:300])
        rec3 = json.loads((self.td / "receipt-norun.json").read_text(encoding="utf-8"))
        self.assertFalse(rec3["ok"])
        self.assertEqual(rec3["code"], "MISSING_RUN_ID")

    # --- 独立 CLI 身份 ---
    def test_p1_standalone_audit_cli_identity(self) -> None:
        acs_out = self.td / "acs.json"
        cp = run_cli("audit_city_systems.py", "--input", str(SRC_FIXTURE), "--mode", "finite",
                     "--save-id", SID, "--run-id", RID, "--synthetic", "true",
                     "--city-log", str(self.td / "cl.md"), "--out", str(acs_out))
        self.assertEqual(cp.returncode, 0, cp.stderr[:300])
        a = json.loads(acs_out.read_text(encoding="utf-8"))
        self.assertEqual(a["save_id"], SID)
        self.assertEqual(a["run_id"], RID)
        self.assertIs(a["synthetic"], True)
        self.assertEqual(a["identity"]["save_id"], SID)

        # 未提供 save_id 时不得默认成 live/城市名：必须 fail-closed（rc2）
        cp2 = run_cli("audit_city_systems.py", "--input", str(SRC_FIXTURE), "--mode", "finite",
                      "--city-log", str(self.td / "cl.md"), "--out", str(self.td / "acs-nosave.json"))
        self.assertEqual(cp2.returncode, 2, cp2.stdout[:300])
        a2 = json.loads((self.td / "acs-nosave.json").read_text(encoding="utf-8"))
        self.assertEqual(a2.get("status"), "IDENTITY_REQUIRED")
        self.assertIsNone(a2.get("save_id"))
        # 缺 synthetic 同样 rc2
        cp2b = run_cli("audit_city_systems.py", "--input", str(SRC_FIXTURE), "--mode", "finite",
                       "--save-id", SID, "--run-id", RID, "--city-log", str(self.td / "cl.md"),
                       "--out", str(self.td / "acs-nosyn.json"))
        self.assertEqual(cp2b.returncode, 2, cp2b.stdout[:300])

        cg_out = self.td / "cg.json"
        cp3 = run_cli("city_growth_check.py", "--input",
                      str(FIXTURES / "city_growth_finite.json"), "--mode", "finite",
                      "--save-id", SID, "--run-id", RID, "--synthetic", "true", "--out", str(cg_out))
        self.assertEqual(cp3.returncode, 0, cp3.stderr[:300])
        g = json.loads(cg_out.read_text(encoding="utf-8"))
        self.assertEqual(g["save_id"], SID)
        self.assertEqual(g["run_id"], RID)
        self.assertIs(g["synthetic"], True)

        # 无 --mode 且画像按 save_id 找不到 -> fail-closed 退出码 2
        cp4 = run_cli("city_growth_check.py", "--input",
                      str(FIXTURES / "city_growth_finite.json"),
                      "--profile", str(self.td / "empty-profile.json"))
        self.assertEqual(cp4.returncode, 2)
        self.assertTrue(json.loads(cp4.stdout)["needs_user_confirmation"])


# --------------------------------------------------------------------------------------
# 第二轮 reviewer 新反例（生产已按反馈修复；本类只固化“绕路必须被堵死”的契约）
# --------------------------------------------------------------------------------------
class Round2ReviewerBypassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls._tmp.name)
        cls.negative = read_fixture()
        cls.healthy = healthy_fixture.build_healthy_snapshot()
        cls.snap = cls.td / "healthy.json"
        cls.snap.write_text(json.dumps(cls.healthy, ensure_ascii=False), encoding="utf-8")
        cls.prof = cls.td / "profile.json"
        dgm.detect(cls.healthy, city="新港", confirm="finite", unlock_all=False, save=True,
                   profile_path=cls.prof, save_id=SID, run_id=RID, synthetic=True, revision="1")
        cls.ts = write_jsonl(cls.td / "ts.jsonl", healthy_rows())
        bare = cls.run_full(cls.healthy, [], "bare")
        cls.blind = sorted({o["metric"] for o in bare["observability"]
                            if o.get("status") == sc.UNOBSERVABLE})
        cls._prepare_dashboard()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    @classmethod
    def run_full(cls, data: dict, manual: list[str], label: str, *, suite: str = "full",
                 synthetic: bool | str = True, revision: str | None = "1",
                 timeseries: Path | None = None, run_id: str | None = RID) -> dict:
        return run_audit.run(
            data=data, suite=suite, mode_arg="finite", state_profile=cls.prof, city="新港",
            timeseries=timeseries or cls.ts, out_dir=cls.td / f"r2-{label}",
            save_id=SID, run_id=run_id, synthetic=synthetic, revision=revision,
            manual_confirmed_metrics=manual)

    # --- 1) 只有 full 套餐可能放行 -------------------------------------------------
    def test_r2_only_full_suite_can_reach_build_allowed(self) -> None:
        for suite in ("probe", "traffic", "economy", "utility"):
            with self.subTest(suite=suite):
                res = self.run_full(self.healthy, self.blind, f"suite-{suite}", suite=suite)
                self.assertFalse(res["build_allowed"], suite)
                self.assertFalse(res["ok"], suite)
                self.assertNotEqual(res["status"], "OK", suite)
                self.assertIn("AUDIT_SCOPE_NOT_FULL", res["build_blockers"], suite)
                self.assertEqual(res["sample_or_full"], "sample", suite)
                self.assertTrue(res["pipeline_ok"], (suite, res["steps"]))
        # CLI 同口径：probe 显式 --mode finite 也绝不是 0/放行
        cp = run_cli("run_audit.py", "--input", str(self.snap), "--profile", "probe",
                     "--mode", "finite", "--state-profile", str(self.td / "np.json"),
                     "--save-id", SID, "--run-id", RID, "--synthetic", "true", "--revision", "1",
                     "--timeseries", str(self.ts), "--out", str(self.td / "probe.json"),
                     "--out-dir", str(self.td / "probe-snap"))
        probe = json.loads((self.td / "probe.json").read_text(encoding="utf-8"))
        self.assertNotEqual(cp.returncode, 0, "probe --mode finite 不得返回成功退出码")
        self.assertFalse(probe["build_allowed"])
        self.assertFalse(probe["ok"])
        self.assertIn("AUDIT_SCOPE_NOT_FULL", probe["build_blockers"])
        # 反向对照：只有 full + 逐项清完盲区才可能放行
        green = self.run_full(self.healthy, self.blind, "suite-full")
        self.assertTrue(green["build_allowed"], green["build_blockers"])
        self.assertEqual(green["status"], "OK")
        self.assertEqual(green["sample_or_full"], "full")

    # --- 2) coverage 元数据契约 ----------------------------------------------------
    def test_r2_coverage_metadata_missing_counts_block_and_full_declares_pass(self) -> None:
        cases = [
            ("roads.totalMatches", ("roads", "totalMatches")),
            ("roads.returned", ("roads", "returned")),
            ("road_graph.roadsMatched", ("road_graph", "roadsMatched")),
            ("notifications.total", ("notifications", "total")),
        ]
        for label, (block, field) in cases:
            with self.subTest(case=label):
                data = json.loads(json.dumps(self.healthy))
                data[block].pop(field, None)
                res = vss.validate(data, scope="full")
                self.assertFalse(res["ok"], f"{label} 缺失必须阻断")
                self.assertFalse(res["coverage_complete"])
                self.assertEqual(res["coverage_status"], sc.COVERAGE_INCOMPLETE)
                self.assertIn(sc.COVERAGE_INCOMPLETE, res["error_codes"])
        # 缺 coverage 元数据（整体 / 只有 scope / 只有 complete）都必须阻断
        for label, payload in (
            ("no_coverage", None),
            ("scope_only", {"scope": "full"}),
            ("complete_only", {"complete": True}),
        ):
            with self.subTest(case=label):
                data = json.loads(json.dumps(self.healthy))
                if payload is None:
                    data.pop("coverage", None)
                else:
                    data["coverage"] = payload
                res = vss.validate(data, scope="full")
                self.assertFalse(res["ok"], f"{label} 必须阻断")
                self.assertIn(sc.COVERAGE_INCOMPLETE, res["error_codes"], res["errors"])
                run = self.run_full(data, self.blind, f"cov-{label}")
                self.assertFalse(run["build_allowed"], label)
                self.assertFalse(run["coverage_complete"], label)
        # 显式 full 声明必须通过
        ok = vss.validate(self.healthy, scope="full")
        self.assertTrue(ok["ok"], ok["errors"])
        self.assertEqual(ok["coverage_scope"], "full")
        self.assertTrue(ok["coverage_complete"])
        self.assertEqual(ok["coverage_status"], sc.COVERAGE_OK)
        self.assertEqual(ok["coverage"]["issues"], [])
        # legacy 永远拿不到 full-city 背书
        legacy = vss.validate({"city": {"name": "legacy"}, "roads": []})
        self.assertTrue(legacy["ok"], legacy["errors"])
        self.assertEqual(legacy["status"], sc.LEGACY_UNVERIFIED)
        self.assertEqual(legacy["coverage_status"], sc.LEGACY_UNVERIFIED)
        self.assertFalse(legacy["coverage_complete"])
        self.assertTrue(legacy["legacy_unverified"])

    def test_r2_area_scope_one_record_sample_is_diagnostic_only(self) -> None:
        """1 条自洽（totalMatches==returned==数组长度）的 area 样本也不得继承 full 放行。"""
        area = json.loads(json.dumps(self.healthy))
        list_blocks = {"roads": "roads", "buildings": "buildings", "transit_stops": "stops",
                       "transit_lines": "lines", "map_tiles": "tiles", "objects": "objects",
                       "notifications": "notifications"}
        trimmed = 0
        for block, key in list_blocks.items():
            if block not in area:
                continue
            arr = area[block].get(key)
            if not isinstance(arr, list) or not arr:
                continue
            area[block][key] = arr[:1]
            if block == "notifications":
                area[block]["total"] = 1
            else:
                area[block]["totalMatches"] = 1
            area[block]["returned"] = 1
            trimmed += 1
        area["road_graph"]["roads"] = area["road_graph"]["roads"][:1]
        area["road_graph"]["roadsMatched"] = 1
        area["coverage"] = {"scope": "area", "complete": True}
        # 自洽性：声明 == 返回 == 数组长度
        for block, key in list_blocks.items():
            if block not in area:
                continue
            blk = area[block]
            total = blk.get("totalMatches", blk.get("total"))
            self.assertEqual(total, blk["returned"], block)
            self.assertEqual(blk["returned"], len(blk[key]), block)
        self.assertGreaterEqual(trimmed, 5)
        res = vss.validate(area, scope="full")
        self.assertFalse(res["ok"], res["errors"])
        self.assertFalse(res["coverage_complete"])
        self.assertEqual(res["coverage_status"], sc.COVERAGE_INCOMPLETE)
        self.assertTrue(any("area" in e for e in res["errors"]), res["errors"])
        run = self.run_full(area, self.blind, "area")
        self.assertFalse(run["build_allowed"])
        self.assertFalse(run["ok"])
        self.assertNotEqual(run["status"], "OK")

    # --- 3) legacy education 只能是诊断 --------------------------------------------
    def test_r2_legacy_education_is_manual_supplied_unverified_and_blocks_build(self) -> None:
        # 注意：不带 noise_sources 的极简 legacy 快照会命中 audit_city_systems.py:1067 的
        # `sc` 名字遮蔽缺陷（sc 被 499 行的 supply_chain 字典占用），本用例按 legacy 也常带
        # 人工噪声源分段（x2/z2 → ENDPOINTS_ONLY）的形态构造输入，以覆盖教育诊断契约本身。
        legacy = {"city": {"name": "legacy-city", "population": 100, "money": 5000},
                  "roads": [],
                  "education": {"elementary": {"capacity": 100, "students": 60}},
                  "noise_sources": [{"kind": "commercial", "x": 0, "z": 0,
                                     "x2": 80, "z2": 0, "buffer_m": 50}]}
        with tempfile.TemporaryDirectory() as td:
            r = acs.audit(legacy, mode="finite", mode_source="test", city_log=Path(td) / "cl.md")
        edu = r["summary"].get("education") or {}
        self.assertEqual(edu.get("status"), "MANUAL_SUPPLIED_UNVERIFIED")
        self.assertEqual(edu.get("provenance"), "MANUAL_SUPPLIED_UNVERIFIED")
        self.assertEqual(edu.get("elementary", {}).get("status"), "MANUAL_SUPPLIED_UNVERIFIED")
        self.assertEqual(edu.get("elementary", {}).get("provenance"), "MANUAL_SUPPLIED_UNVERIFIED")
        self.assertEqual(edu.get("elementary", {}).get("saturation_pct"), 60.0)
        codes = {a["code"] for a in r.get("advisories", [])}
        self.assertIn("EDUCATION_MANUAL_SUPPLIED_UNVERIFIED", codes)
        # 不得借旧数据造红绿灯
        issue_codes = {i["code"] for i in r.get("issues", [])}
        self.assertNotIn("EDUCATION_CAPACITY_OVERFLOW", issue_codes)
        obs = {o["metric"]: o for o in r["observability"]}
        self.assertEqual(obs["education_capacity_enrollment"]["status"], sc.UNOBSERVABLE)
        # 正式 build：即使逐项清完盲区也必须被 legacy 覆盖门禁挡住
        bare = self.run_full(legacy, [], "legacy-bare")
        blind = sorted({o["metric"] for o in bare["observability"]
                        if o.get("status") == sc.UNOBSERVABLE})
        res = self.run_full(legacy, blind, "legacy-cleared")
        self.assertTrue(res["manual_clearance_ok"], res["manual_clearance_errors"])
        self.assertFalse(res["build_allowed"])
        self.assertFalse(res["ok"])
        self.assertFalse(res["coverage_complete"])
        self.assertEqual(res["coverage_status"], sc.LEGACY_UNVERIFIED)
        self.assertEqual(res["sample_or_full"], "sample")
        self.assertEqual(res["steps"]["schema"]["schema_kind"], "legacy")
        self.assertFalse(res["steps"]["schema"]["full_coverage"])
        self.assertIn(sc.LEGACY_UNVERIFIED, res["build_blockers"])
        self.assertIn("COVERAGE_NOT_FULL", res["build_blockers"])
        self.assertNotEqual(res["status"], "OK")

    # --- 4) 输入快照与 CLI 身份冲突 ------------------------------------------------
    def test_r2_snapshot_identity_conflicts_and_invalid_synthetic_fail_closed(self) -> None:
        cases = [
            ("save_id", {"save_id": "other-save"}, "SAVE_ID_MISMATCH"),
            ("nested run_id", {"identity": {"run_id": "other-run"}}, "RUN_ID_MISMATCH"),
            ("top synthetic", {"synthetic": False}, "SYNTHETIC_MISMATCH"),
            ("revision", {"revision": "999"}, "REVISION_MISMATCH"),
            ("input invalid synthetic", {"synthetic": "maybe"}, "INVALID_SYNTHETIC"),
        ]
        for label, patch, expected in cases:
            with self.subTest(case=label):
                data = json.loads(json.dumps(self.healthy))
                data.update(patch)
                res = self.run_full(data, self.blind, f"id-{label}")
                self.assertEqual(res["status"], "IDENTITY_MISMATCH", label)
                self.assertFalse(res["ok"])
                self.assertFalse(res["build_allowed"])
                self.assertFalse(res["identity_ok"])
                self.assertIn(expected, res["identity_errors"], res["identity_errors"])
                self.assertIn("IDENTITY_MISMATCH", res["build_blockers"])
        # CLI 侧非法 synthetic=maybe 直接 fail-closed（不得默认成 false）
        res = self.run_full(self.healthy, [], "id-cli-maybe", synthetic="maybe")
        self.assertEqual(res["status"], "IDENTITY_MISMATCH")
        self.assertIn("INVALID_SYNTHETIC", res["identity_errors"])
        self.assertFalse(res["build_allowed"])

    # --- 5) 时序身份：外来硬阻断 / 同 save 多 run 正常 ------------------------------
    def test_r2_timeseries_foreign_identity_hard_blocks_and_multi_run_history_ok(self) -> None:
        rows = healthy_rows()
        foreign_save = [dict(rows[0], save_id="other-save"), *rows[1:]]
        foreign_syn = [dict(rows[0], synthetic=False), *rows[1:]]
        anonymous = [dict(rows[0]), {"t": "2027-02", "metrics": {"cash": 1}}, rows[2]]
        for label, payload in (("foreign_save", foreign_save), ("foreign_synthetic", foreign_syn),
                               ("anonymous", anonymous)):
            with self.subTest(case=label):
                ts = write_jsonl(self.td / f"ts-{label}.jsonl", payload)
                res = self.run_full(self.healthy, self.blind, f"ts-{label}", timeseries=ts)
                self.assertFalse(res["ok"], label)
                self.assertFalse(res["pipeline_ok"], label)
                self.assertFalse(res["build_allowed"], label)
                self.assertEqual(res["status"], "IDENTITY_BLOCKED", label)
                self.assertTrue(any(e.startswith("TIMESERIES_IDENTITY") for e in res["identity_errors"]),
                                res["identity_errors"])
                self.assertIn("IDENTITY_BLOCKED", res["build_blockers"], label)
        # 同 save 多 run：合法历史，不得被当成外来数据一刀切
        multi = [dict(rows[0], run_id="R1"), dict(rows[1], run_id="R2"), dict(rows[2], run_id="R3")]
        ts = write_jsonl(self.td / "ts-multi.jsonl", multi)
        # 缺省 run_id 才允许同 save/synthetic/revision 多 run 历史参与预测
        res = self.run_full(dict(self.healthy, run_id=RID), self.blind, "ts-multi", timeseries=ts, run_id=None)
        self.assertTrue(res["pipeline_ok"], res["identity_errors"])
        self.assertNotIn("IDENTITY_BLOCKED", res["build_blockers"])
        self.assertEqual(res["steps"]["forecast"]["samples"], 3)
        stats = res["steps"]["forecast"]["series_stats"]
        self.assertEqual(stats["runs_in_series"], ["R1", "R2", "R3"])
        self.assertEqual(stats["filtered_foreign_save_or_synthetic"], 0)
        # 显式 run_id 严格只过滤该 run 的样本
        explicit = self.run_full(self.healthy, self.blind, "ts-multi-explicit",
                                 timeseries=ts, run_id="R2")
        self.assertEqual(explicit["steps"]["forecast"]["samples"], 1)
        estats = explicit["steps"]["forecast"]["series_stats"]
        self.assertEqual(estats["runs_in_series"], ["R2"])
        self.assertEqual(estats["filtered_other_run"], 2)
        self.assertTrue(estats["run_id_filter_applied"])

    def test_r2_forecast_cli_rejects_anonymous_mixed_and_invalid_args(self) -> None:
        legal = run_cli("forecast_trends.py", "--timeseries", str(self.ts),
                        "--save-id", SID, "--synthetic", "true", "--revision", "1")
        self.assertEqual(legal.returncode, 0, legal.stderr[:300])
        anonymous = run_cli("forecast_trends.py", "--timeseries", str(self.ts))
        self.assertEqual(anonymous.returncode, 2)
        self.assertIn("MISSING_SAVE_ID", anonymous.stdout)
        no_syn = run_cli("forecast_trends.py", "--timeseries", str(self.ts), "--save-id", SID)
        self.assertEqual(no_syn.returncode, 2)
        self.assertIn("MISSING_SYNTHETIC", no_syn.stdout)
        bad_syn = run_cli("forecast_trends.py", "--timeseries", str(self.ts),
                          "--save-id", SID, "--synthetic", "maybe")
        self.assertEqual(bad_syn.returncode, 2)
        self.assertIn("INVALID_SYNTHETIC", bad_syn.stdout)
        rows = healthy_rows()
        mixed = write_jsonl(self.td / "ts-forecast-mixed.jsonl",
                            [dict(rows[0]), {"t": "2027-02", "metrics": {"cash": 1}},
                             dict(rows[1], save_id="other-save")])
        cp = run_cli("forecast_trends.py", "--timeseries", str(mixed),
                     "--save-id", SID, "--synthetic", "true", "--revision", "1")
        self.assertEqual(cp.returncode, 2)
        out = json.loads(cp.stdout)
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], "IDENTITY_BLOCKED")
        self.assertTrue(any(str(e).startswith("TIMESERIES_IDENTITY") for e in
                            out.get("identity_errors", [])), out.get("identity_errors"))

    # --- 6) 驾驶舱：旧 run 不误封 / 空身份·外来时序·旧 revision 拒绝 ----------------
    def _dashboard(self, label: str, *, profile: Path | None = None, summary: Path | None = None,
                   timeseries: Path | None = None, receipt: Path | None = None,
                   save_id: str | None = SID, run_id: str | None = "run-new",
                   synthetic: str | None = "true", revision: str | None = "1") -> tuple[int, str, str]:
        out = self.td / f"dash-{label}.html"
        args = ["--profile", str(profile or self.dash_prof),
                "--audit-summary", str(summary or self.dash_summary),
                "--timeseries", str(timeseries or self.ts),
                "--maps-dir", str(self.dash_maps),
                "--map-receipt", str(receipt or self.dash_receipt),
                "--decisions", str(self.dash_decisions),
                "--out", str(out)]
        if save_id is not None:
            args += ["--save-id", save_id]
        if run_id is not None:
            args += ["--run-id", run_id]
        if synthetic is not None:
            args += ["--synthetic", synthetic]
        if revision is not None:
            args += ["--revision", revision]
        cp = run_cli("render_dashboard.py", *args)
        text = out.read_text(encoding="utf-8") if out.exists() else ""
        return cp.returncode, text, cp.stdout + cp.stderr

    @classmethod
    def _prepare_dashboard(cls) -> None:
        """持久画像（旧 run）+ 新 run 的 summary/回执，身份其余字段一致。"""
        cls.dash_prof = cls.td / "dash-profile.json"
        dgm.detect(cls.healthy, city="新港", confirm="finite", unlock_all=False, save=True,
                   profile_path=cls.dash_prof, save_id=SID, run_id="run-old",
                   synthetic=True, revision="1")
        cls.dash_summary = cls.td / "dash-summary.json"
        cls.dash_summary.write_text(json.dumps({
            "schema_version": 3, "profile": "full", "mode": "finite",
            "generated_at": "2026-12-19T10:00:00+08:00",
            "save_id": SID, "run_id": "run-new", "synthetic": True, "revision": "1",
            "identity": {"city": "新港", "save_id": SID, "run_id": "run-new",
                         "synthetic": True, "revision": "1"},
            "status": "OK",
            "steps": {"schema": {"ok": True, "status": "OK"},
                      "mode": {"ok": True, "status": "MANUAL_CONFIRMED"}},
        }, ensure_ascii=False), encoding="utf-8")
        cls.dash_maps = cls.td / "dash-maps"
        cls.dash_receipt = cls.td / "dash-receipt.json"
        snapshot = cls.td / "dash-snapshot.json"
        snapshot.write_text(json.dumps({**cls.healthy, "save_id": SID, "run_id": "run-new",
                                        "synthetic": True, "revision": 1}, ensure_ascii=False), encoding="utf-8")
        cp = run_cli("render_planning_map.py", "--input", str(snapshot),
                     "--out-dir", str(cls.dash_maps), "--name", "dash", "--dpi", "60",
                     "--out", str(cls.dash_receipt), "--save-id", SID, "--run-id", "run-new",
                     "--synthetic", "true", "--revision", "1")
        if cp.returncode != 0:  # pragma: no cover - surfaced as dashboard failure
            raise AssertionError(cp.stderr[:300])
        cls.dash_decisions = cls.td / "dash-decisions.json"
        cls.dash_decisions.write_text(json.dumps({
            "save_id": SID, "run_id": "run-new", "synthetic": True, "revision": "1",
            "identity": {"city": "新港", "save_id": SID, "run_id": "run-new",
                         "synthetic": True, "revision": "1"},
            "cards": [],
        }, ensure_ascii=False), encoding="utf-8")

    def test_r2_dashboard_persistent_profile_old_run_with_new_summary_not_blocked(self) -> None:
        rc, text, raw = self._dashboard("ok")
        self.assertEqual(rc, 0, raw[:400])
        self.assertNotIn("IDENTITY_BLOCKED", text)
        self.assertNotIn("PROFILE_IDENTITY_MISMATCH", raw)
        # 摘要缺 revision 而画像有 revision -> 旧 audit 不得接力
        stale = json.loads(self.dash_summary.read_text(encoding="utf-8"))
        stale.pop("revision", None)
        stale["identity"].pop("revision", None)
        p = self.td / "dash-summary-norev.json"
        p.write_text(json.dumps(stale, ensure_ascii=False), encoding="utf-8")
        rc, _, raw = self._dashboard("sum-norev", summary=p)
        self.assertEqual(rc, 1, "画像有 revision 而 summary 缺失必须拒绝")
        self.assertIn("SUMMARY_REVISION_MISMATCH", raw)

    def test_r2_dashboard_rejects_empty_identity_foreign_timeseries_and_stale_map(self) -> None:
        # 空身份：空画像 + 无 CLI 身份
        empty_prof = self.td / "dash-empty-profile.json"
        empty_prof.write_text(json.dumps({"profiles": {}, "active": None}), encoding="utf-8")
        rc, _, raw = self._dashboard("empty", profile=empty_prof, save_id=None, run_id=None,
                                     synthetic=None, revision=None)
        self.assertEqual(rc, 1, "空身份必须拒绝")
        self.assertIn("MISSING_SAVE_ID", raw)
        # 外来 save 的时序必须阻断而不是静默过滤
        foreign = write_jsonl(self.td / "dash-foreign.jsonl",
                              [dict(healthy_rows()[0], save_id="other-save")])
        rc, _, raw = self._dashboard("foreign-ts", timeseries=foreign)
        self.assertEqual(rc, 1, "外来时序必须阻断")
        self.assertIn("TIMESERIES_IDENTITY_MISMATCH", raw)
        # 旧 revision 的地图回执不得接力
        stale_rec = json.loads(self.dash_receipt.read_text(encoding="utf-8"))
        stale_rec["revision"] = "0"
        stale_rec["identity"] = dict(stale_rec.get("identity") or {}, revision="0")
        p = self.td / "dash-receipt-stale.json"
        p.write_text(json.dumps(stale_rec, ensure_ascii=False), encoding="utf-8")
        rc, _, raw = self._dashboard("stale-map", receipt=p)
        self.assertEqual(rc, 1, "旧 map revision 必须拒绝")
        self.assertIn("MAP_RECEIPT_REVISION_MISMATCH", raw)

    # --- 7) 专项 critical / T1 即使全清盲区也不得放行 ------------------------------
    def test_r2_specialty_t1_redline_still_blocks_after_full_clearance(self) -> None:
        real = arh.audit

        def t1_double(data, **kw):
            payload = real(data, **kw)
            payload["issues"] = list(payload.get("issues") or []) + [{
                "code": "T1_LIFE_LINE_CROSSED", "severity": "t1", "entities": {},
                "detail": "测试替身：专项 T1 红线", "fix": "n/a"}]
            return payload

        arh.audit = t1_double
        try:
            res = self.run_full(self.healthy, self.blind, "specialty-t1")
        finally:
            arh.audit = real
        self.assertTrue(res["manual_clearance_ok"], res["manual_clearance_errors"])
        self.assertFalse(any(o.get("status") == sc.UNOBSERVABLE for o in res["observability"]))
        self.assertGreaterEqual(res["non_forecast_t1_redline"], 1)
        self.assertFalse(res["non_forecast_health_ok"])
        self.assertFalse(res["city_health_ok"])
        self.assertFalse(res["build_allowed"])
        self.assertIn("NON_FORECAST_T1_REDLINE", res["build_blockers"])
        self.assertIn("T1_REDLINE_OVERRIDE", res["build_blockers"])
        self.assertEqual(res["status"], "T1_REDLINE_OVERRIDE")
        self.assertIn("road_hierarchy", res["t1_steps"])

    # --- 8) ENDPOINTS_ONLY：road_centerline_geometry 必须逐项确认 ------------------
    def test_r2_endpoints_only_road_centerline_geometry_confirmation_required(self) -> None:
        self.assertIn("road_centerline_geometry", self.blind)
        bare = self.run_full(self.healthy, [], "geom-bare")
        self.assertTrue(bare["geometry_manual_review_required"])
        road_payload = json.loads(Path(bare["steps"]["road_hierarchy"]["output"]).read_text(
            encoding="utf-8"))
        self.assertEqual(road_payload["geometry_fidelity"],
                         sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY)
        self.assertEqual(road_payload["road_centerline_geometry"],
                         sc.GEOMETRY_FIDELITY_ENDPOINTS_ONLY)
        self.assertIn("road_centerline_geometry",
                      [o["metric"] for o in bare["observability"]])
        self.assertFalse(bare["build_allowed"])
        self.assertIn("UNOBSERVABLE_MANUAL_CHECK", bare["build_blockers"])
        # 只清其它盲区、漏掉 road_centerline_geometry -> 仍然拒绝
        partial = [m for m in self.blind if m != "road_centerline_geometry"]
        res = self.run_full(self.healthy, partial, "geom-partial")
        self.assertFalse(res["manual_clearance_errors"], res["manual_clearance_errors"])
        self.assertFalse(res["build_allowed"], "未确认 ENDPOINTS_ONLY 几何必须拒绝")
        self.assertIn("UNOBSERVABLE_MANUAL_CHECK", res["build_blockers"])
        self.assertEqual(res["status"], "UNOBSERVABLE_MANUAL_CHECK")
        # 确认后（且没有其它红灯）才放行
        full = self.run_full(self.healthy, self.blind, "geom-full")
        self.assertEqual(full["manual_confirmed_metrics"], self.blind)
        self.assertTrue(full["build_allowed"], full["build_blockers"])
        self.assertTrue(full["geometry_manual_review_required"])
        self.assertEqual(full["status"], "OK")

    def test_r2_healthy_sample_build_allowed_after_full_coverage_health_and_clearance(self) -> None:
        res = self.run_full(self.healthy, self.blind, "healthy-green")
        # full coverage
        self.assertEqual(res["coverage_scope"], "full")
        self.assertTrue(res["coverage_complete"])
        self.assertEqual(res["coverage_status"], sc.COVERAGE_OK)
        self.assertEqual(res["sample_or_full"], "full")
        # 健康时序
        self.assertTrue(res["forecast_health"]["health_ok"])
        self.assertEqual(res["forecast_health"]["breached"], 0)
        self.assertEqual(res["forecast_health"]["t1_redline_override"], 0)
        # 全部盲区逐项确认
        self.assertEqual(sorted(res["manual_confirmed_metrics"]), self.blind)
        self.assertTrue(res["manual_clearance_ok"])
        self.assertFalse(res["unobservable_blocking"])
        # 专项零红灯 + 放行
        self.assertEqual(res["non_forecast_critical"], 0)
        self.assertEqual(res["non_forecast_t1_redline"], 0)
        self.assertTrue(res["city_health_ok"], res["health_blockers"])
        self.assertTrue(res["pipeline_ok"], res["steps"])
        self.assertTrue(res["build_allowed"], res["build_blockers"])
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["build_blockers"], [])

    # --- 9) spatial：跨层过滤 + revision 默认拒绝 ---------------------------------
    def test_r2_spatial_registry_cross_layer_filter_and_revision_gates(self) -> None:
        reg = str(self.td / "r2-reg.json")
        ident = ["--save-id", SID, "--synthetic", "true", "--revision", "1"]
        self.assertEqual(spatial_registry.main(["--file", reg, "init", *ident]), 0)
        self.assertEqual(spatial_registry.main(
            ["--file", reg, "add-corridor", "C1", "0", "0", "80", "80", "--z-layer", "+10m",
             *ident]), 0)

        def check(*args) -> tuple[int, dict]:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = spatial_registry.main(["--file", reg, "check", *args])
            return rc, json.loads(buf.getvalue())

        rc, same = check("10", "10", "--z-layer", "+10m")
        self.assertEqual(rc, 0)
        self.assertTrue(same["blocked"])
        self.assertEqual(same["hit_corridors"], ["C1"])
        self.assertEqual(same["cross_layer_corridors"], [])
        rc, cross = check("10", "10", "--z-layer", "-20m")
        self.assertEqual(rc, 0)
        self.assertFalse(cross["blocked"], "跨层走廊不得按 XY 一概阻断")
        self.assertEqual(cross["cross_layer_corridors"], ["C1"])
        self.assertEqual(cross["z_layer_policy"], "exact_layer_filter")
        rc, none = check("10", "10")
        self.assertEqual(rc, 0)
        self.assertTrue(none["blocked"], "未指定 z_layer 时保守阻断")
        self.assertEqual(none["z_layer_policy"], "conservative_any_layer")
        # revision 默认拒绝，显式 accept/reset 才放行
        rc, _ = check("10", "10", "--revision", "1")
        self.assertEqual(rc, 0)
        rc, stale = check("10", "10", "--revision", "2")
        self.assertEqual(rc, 2)
        self.assertEqual(stale["code"], "REVISION_MISMATCH")
        rc, _ = check("10", "10", "--revision", "2", "--accept-revision")
        self.assertEqual(rc, 0, "显式 --accept-revision 必须放行")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = spatial_registry.main(["--file", reg, "add-anchor", "A", "8", "8", "--z-layer", "0m",
                                        "--save-id", SID, "--synthetic", "true",
                                        "--revision", "2"])
        self.assertEqual(rc, 2, "写入遇到同 save 新 revision 默认拒绝")
        self.assertIn("REVISION_MISMATCH", buf.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = spatial_registry.main(["--file", reg, "add-anchor", "A", "8", "8", "--z-layer", "0m",
                                        "--save-id", SID, "--synthetic", "true",
                                        "--revision", "2", "--accept-revision"])
        self.assertEqual(rc, 0)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = spatial_registry.main(["--file", reg, "add-anchor", "B", "16", "16", "--z-layer", "0m",
                                        "--save-id", SID, "--synthetic", "true",
                                        "--revision", "3", "--reset"])
        self.assertEqual(rc, 0)
        data = json.loads(Path(reg).read_text(encoding="utf-8"))
        self.assertEqual(list(data["anchors"]), ["B"], "--reset 必须清空旧空间状态")
        self.assertEqual(data["revision"], "3")

    # --- 10) 独立 CLI 身份退出码 ---------------------------------------------------
    def test_r2_standalone_audit_cli_identity_exit_codes(self) -> None:
        city_log = str(self.td / "r2-cl.md")
        legal_acs = run_cli("audit_city_systems.py", "--input", str(self.snap), "--mode", "finite",
                            "--save-id", SID, "--run-id", RID, "--synthetic", "true",
                            "--city-log", city_log, "--out", str(self.td / "acs-ok.json"))
        self.assertEqual(legal_acs.returncode, 0, legal_acs.stderr[:300])
        payload = json.loads((self.td / "acs-ok.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["save_id"], SID)
        self.assertIs(payload["synthetic"], True)
        # 缺 save_id（即使 --mode finite）-> rc2
        cp = run_cli("audit_city_systems.py", "--input", str(self.snap), "--mode", "finite",
                     "--city-log", city_log, "--out", str(self.td / "acs-nosave.json"))
        self.assertEqual(cp.returncode, 2, cp.stdout[:300])
        out = json.loads((self.td / "acs-nosave.json").read_text(encoding="utf-8"))
        self.assertFalse(out.get("ok", False))
        self.assertEqual(out.get("status"), "IDENTITY_REQUIRED")
        # 缺 synthetic -> rc2
        cp = run_cli("audit_city_systems.py", "--input", str(self.snap), "--mode", "finite",
                     "--save-id", SID, "--run-id", RID, "--city-log", city_log,
                     "--out", str(self.td / "acs-nosyn.json"))
        self.assertEqual(cp.returncode, 2, cp.stdout[:300])
        # city_growth_check 同口径
        growth = str(FIXTURES / "city_growth_finite.json")
        legal_cg = run_cli("city_growth_check.py", "--input", growth, "--mode", "finite",
                           "--save-id", SID, "--run-id", RID, "--synthetic", "true",
                           "--out", str(self.td / "cg-ok.json"))
        self.assertEqual(legal_cg.returncode, 0, legal_cg.stderr[:300])
        cp = run_cli("city_growth_check.py", "--input", growth, "--mode", "finite",
                     "--out", str(self.td / "cg-nosave.json"))
        self.assertEqual(cp.returncode, 2, cp.stdout[:300])
        cp = run_cli("city_growth_check.py", "--input", growth, "--mode", "finite",
                     "--save-id", SID, "--out", str(self.td / "cg-nosyn.json"))
        self.assertEqual(cp.returncode, 2, cp.stdout[:300])
        # demo 地图缺 run_id -> rc2
        cp = run_cli("render_planning_map.py", "--input", str(self.snap),
                     "--out-dir", str(self.td / "r2-maps"), "--name", "noid", "--dpi", "60",
                     "--out", str(self.td / "r2-noid.json"), "--save-id", SID,
                     "--synthetic", "true")
        self.assertEqual(cp.returncode, 2, cp.stderr[:300])
        rec = json.loads((self.td / "r2-noid.json").read_text(encoding="utf-8"))
        self.assertFalse(rec["ok"])
        self.assertIn("MISSING_RUN_ID", rec["code"])

    # --- 11) source-aligned service_budgets.services 字典必须拒绝 ------------------
    def test_r2_source_aligned_service_budgets_dict_rejected(self) -> None:
        data = json.loads(json.dumps(self.healthy))
        data["service_budgets"]["services"] = {"Garbage": 100, "Education": 100}
        res = vss.validate(data, scope="full")
        self.assertFalse(res["ok"])
        self.assertTrue(any("service_budgets.services must be array" in e for e in res["errors"]),
                        res["errors"])
        data2 = json.loads(json.dumps(self.healthy))
        data2["service_budgets"]["services"] = "oops"
        res2 = vss.validate(data2, scope="full")
        self.assertFalse(res2["ok"])
        self.assertTrue(any("service_budgets" in e for e in res2["errors"]), res2["errors"])
        # 数组合法且字段齐全
        good = vss.validate(self.healthy, scope="full")
        self.assertTrue(good["ok"], good["errors"])
        for item in self.healthy["service_budgets"]["services"]:
            self.assertLessEqual({"name", "budgetPercent", "efficiencyPercent",
                                  "estimatedUpkeep", "buildings"}, set(item))

    # --- 12) 分册文案：01 不再说“未暴露 y”，07 估算不得红绿 ------------------------
    def test_r2_manual_docs_never_claim_unexposed_y_or_estimate_red_green(self) -> None:
        m01 = (REPO / "docs/manual/01-highway-and-grid.md").read_text(encoding="utf-8")
        forbidden = re.findall(r"(?:未暴露|不暴露|没有暴露)\s*y\b", m01)
        self.assertEqual(forbidden, [], "01 不得再声称 y 未暴露")
        self.assertNotRegex(m01, r"(?<!不是)缺\s*y\b")
        self.assertIn("含 `x,y,z`", m01, "01 必须写明 start/end 暴露 x,y,z")
        self.assertIn("不是缺 y", m01)
        m07 = (REPO / "docs/manual/07-utilities-lifelines.md").read_text(encoding="utf-8")
        est_lines = [l for l in m07.splitlines() if "estimated_" in l or "估算" in l]
        self.assertGreaterEqual(len(est_lines), 4)
        for line in est_lines:
            if "红灯" in line or "绿灯" in line:
                self.assertTrue(any(neg in line for neg in
                                    ("不得", "不能", "禁止", "严禁", "仅", "不可", "不应", "不是")),
                                f"07 估算不得直接判红绿: {line[:120]}")
        self.assertIn("不得据估算", m07)
        self.assertGreaterEqual(m07.count("estimated_"), 4)
        self.assertGreaterEqual(m07.count("UNOBSERVABLE"), 4)

    # --- 13) 实际 CLI 合法/非法退出码契约 -----------------------------------------
    def test_r2_cli_contract_legal_and_illegal_exit_codes(self) -> None:
        good = self.td / "cli-good.json"
        good.write_text(json.dumps(self.healthy, ensure_ascii=False), encoding="utf-8")
        bad = json.loads(json.dumps(self.healthy))
        bad["roads"].pop("totalMatches", None)
        bad_p = self.td / "cli-bad.json"
        bad_p.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        # validate_snapshot_schema: 合法 0 / 非法 1
        self.assertEqual(run_cli("validate_snapshot_schema.py", "--input", str(good)).returncode, 0)
        self.assertEqual(run_cli("validate_snapshot_schema.py", "--input", str(bad_p)).returncode, 1)
        # render_planning_map: 合法 0 / 缺 run_id 2
        self.assertEqual(run_cli("render_planning_map.py", "--input", str(self.snap),
                                 "--out-dir", str(self.td / "cli-maps"), "--name", "ok",
                                 "--dpi", "60", "--out", str(self.td / "cli-rec-ok.json"),
                                 "--save-id", SID, "--run-id", RID, "--synthetic", "true").returncode, 0)
        self.assertEqual(run_cli("render_planning_map.py", "--input", str(self.snap),
                                 "--out-dir", str(self.td / "cli-maps"), "--name", "bad",
                                 "--dpi", "60", "--out", str(self.td / "cli-rec-bad.json"),
                                 "--save-id", SID, "--synthetic", "true").returncode, 2)
        # forecast_trends: 合法 0 / 匿名 2
        self.assertEqual(run_cli("forecast_trends.py", "--timeseries", str(self.ts),
                                 "--save-id", SID, "--synthetic", "true", "--revision", "1").returncode, 0)
        self.assertEqual(run_cli("forecast_trends.py", "--timeseries", str(self.ts)).returncode, 2)
        # run_audit: 全绿放行 0 / 缺 save_id 1
        blind_args: list[str] = []
        for metric in self.blind:
            blind_args += ["--manual-check-confirm", metric]
        legal = run_cli("run_audit.py", "--input", str(self.snap), "--profile", "full",
                        "--mode", "finite", "--state-profile", str(self.prof),
                        "--save-id", SID, "--run-id", RID, "--synthetic", "true",
                        "--revision", "1", "--timeseries", str(self.ts),
                        "--out", str(self.td / "cli-audit-ok.json"),
                        "--out-dir", str(self.td / "cli-audit-ok-snap"), *blind_args)
        self.assertEqual(legal.returncode, 0, legal.stderr[:400])
        ok_summary = json.loads((self.td / "cli-audit-ok.json").read_text(encoding="utf-8"))
        self.assertTrue(ok_summary["build_allowed"], ok_summary["build_blockers"])
        self.assertEqual(ok_summary["status"], "OK")
        illegal = run_cli("run_audit.py", "--input", str(self.snap), "--profile", "full",
                          "--mode", "finite", "--state-profile", str(self.td / "np2.json"),
                          "--timeseries", str(self.ts),
                          "--out", str(self.td / "cli-audit-bad.json"),
                          "--out-dir", str(self.td / "cli-audit-bad-snap"))
        self.assertEqual(illegal.returncode, 1, illegal.stderr[:300])
        self.assertEqual(json.loads((self.td / "cli-audit-bad.json").read_text(
            encoding="utf-8"))["status"], "IDENTITY_REQUIRED")

    # --- 14) bridge_guard ----------------------------------------------------------
    def test_r2_bridge_guard_url_role_lock_transport_and_token_handling(self) -> None:
        import bridge_guard as bg

        # 非 loopback / 凭据 / 错端口 一律拒绝
        with self.assertRaises(bg.BridgeUrlError) as ctx:
            bg.parse_bridge_url("http://192.168.1.5:8642")
        self.assertEqual(ctx.exception.code, "BRIDGE_HOST_FORBIDDEN")
        with self.assertRaises(bg.BridgeUrlError) as ctx:
            bg.parse_bridge_url("http://user:s3cr3t-pass@127.0.0.1:8642")
        self.assertEqual(ctx.exception.code, "BRIDGE_CREDENTIAL_FORBIDDEN")
        self.assertNotIn("s3cr3t-pass", str(ctx.exception))
        with self.assertRaises(bg.BridgeUrlError) as ctx:
            bg.parse_bridge_url("http://127.0.0.1:9999")
        self.assertEqual(ctx.exception.code, "BRIDGE_PORT_FORBIDDEN")
        # loopback 等价形式 + 正确端口 -> 归一化放行
        for url in ("http://127.0.0.1:8642", "http://localhost:8642", "http://[::1]:8642",
                    "http://127.1:8642", "http://127.0.0.1:8642/"):
            with self.subTest(url=url):
                ep = bg.parse_bridge_url(url)
                self.assertEqual(ep["host"], "127.0.0.1")
                self.assertEqual(ep["port"], 8642)
        # 错角色 / 写无锁 / 错 token 一律拒绝
        with self.assertRaises(bg.BridgeAuthError) as ctx:
            bg.authorize_request("GET", "/city/overview", role="road-network-agent")
        self.assertEqual(ctx.exception.code, "BRIDGE_ROLE_DENIED")
        with self.assertRaises(bg.BridgeAuthError) as ctx:
            bg.authorize_request("GET", "/city/overview", role="builder-ops")
        self.assertEqual(ctx.exception.code, "BRIDGE_ROLE_DENIED")
        with self.assertRaises(bg.BridgeAuthError) as ctx:
            bg.authorize_request("POST", "/sim/control", role="snapshot-analyst")
        self.assertEqual(ctx.exception.code, "BRIDGE_ROLE_DENIED")
        lock_path = self.td / "r2-work-order.lock"
        with self.assertRaises(bg.BridgeLockError) as ctx:
            bg.authorize_request("POST", "/sim/control", role="builder-ops", lock_path=lock_path)
        self.assertEqual(ctx.exception.code, "BRIDGE_LOCK_TOKEN_REQUIRED")
        rec = wol.acquire(save_id=SID, wo_id="WO-R2", run_id=RID, synthetic=True,
                          revision=1, lock_path=str(lock_path))
        # bridge_guard 必须校验锁内正整数 revision：缺失 revision 的损坏锁 fail-closed
        bad_rev_lock = self.td / "bad-revision.lock"
        raw_lock = json.loads(lock_path.read_text(encoding="utf-8"))
        raw_lock["token"] = rec["token"]
        raw_lock.pop("revision", None)
        bad_rev_lock.write_text(json.dumps(raw_lock), encoding="utf-8")
        with self.assertRaises(bg.BridgeLockError) as ctx:
            bg.authorize_request("POST", "/sim/control", role="builder-ops",
                                 lock_token=rec["token"], lock_path=bad_rev_lock)
        self.assertEqual(ctx.exception.code, "BRIDGE_LOCK_INVALID")
        with self.assertRaises(bg.BridgeLockError) as ctx:
            bg.authorize_request("POST", "/sim/control", role="builder-ops",
                                 lock_token="wrong-token", lock_path=lock_path)
        self.assertEqual(ctx.exception.code, "BRIDGE_LOCK_TOKEN_MISMATCH")
        self.assertNotIn("wrong-token", str(ctx.exception))
        # CLI：错 token 不回显 token 本身（默认锁路径无锁 -> fail-closed 拒绝）
        cp = run_cli("bridge_guard.py", "--role", "builder-ops", "--method", "POST",
                     "--path", "/sim/control", "--lock-token", "LEAK_ME_TOKEN_42")
        self.assertEqual(cp.returncode, 3, cp.stdout[:300])
        self.assertNotIn("LEAK_ME_TOKEN_42", cp.stdout + cp.stderr)
        self.assertTrue(any(code in cp.stderr for code in
                            ("BRIDGE_LOCK_NOT_HELD", "BRIDGE_LOCK_TOKEN_MISMATCH")),
                        cp.stderr)
        # fake transport：不发真实网络、不写锁文件
        seen: list[dict] = []

        def fake_transport(**kwargs):
            seen.append(kwargs)
            return {"status": 200, "json": {"ok": True}}

        before = lock_path.read_bytes()
        ok = bg.guarded_request("POST", "/sim/control", role="builder-ops",
                                lock_token=rec["token"], lock_path=lock_path,
                                transport=fake_transport, body={"speed": 0}, environ={})
        self.assertTrue(ok["executed"])
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["method"], "POST")
        self.assertEqual(lock_path.read_bytes(), before, "guard 不得改写工单锁")
        wol.release(rec["token"], lock_path=str(lock_path))
        fresh_lock = self.td / "never-created.lock"
        get_ok = bg.guarded_request("GET", "/city/overview", role="snapshot-analyst",
                                    lock_path=fresh_lock, transport=fake_transport, environ={})
        self.assertTrue(get_ok["executed"])
        self.assertFalse(fresh_lock.exists(), "GET 不得创建锁文件")
        self.assertEqual(len(seen), 2)


# --------------------------------------------------------------------------------------
# 第三轮契约回归（健康夹具活动载荷 / 19 必需块 / DATA_MISSING / 跨 revision / 身份冲突 /
# run_id 过滤 / 六个独立审计 CLI 身份与 legacy 诊断）
# --------------------------------------------------------------------------------------
class Round3ContractRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.td = Path(cls._tmp.name)
        cls.healthy = healthy_fixture.build_healthy_snapshot()
        cls.healthy_path = cls.td / "healthy.json"
        cls.healthy_path.write_text(json.dumps(cls.healthy, ensure_ascii=False), encoding="utf-8")
        cls.prof = cls.td / "profile-rev1.json"
        dgm.detect(cls.healthy, city="新港", confirm="finite", unlock_all=False, save=True,
                   profile_path=cls.prof, save_id=SID, run_id=RID, synthetic=True, revision="1")
        cls.ts = write_jsonl(cls.td / "ts.jsonl", healthy_rows())
        bare = cls.run_full(cls.healthy, [], "bare")
        cls.blind = sorted({o["metric"] for o in bare["observability"]
                            if o.get("status") == sc.UNOBSERVABLE})

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    @classmethod
    def run_full(cls, data: dict, manual: list[str], label: str, *, suite: str = "full",
                 revision: str | None = "1", timeseries: Path | None = None,
                 run_id: str | None = RID, synthetic: bool | str = True,
                 save_id: str | None = SID) -> dict:
        return run_audit.run(
            data=data, suite=suite, mode_arg="finite", state_profile=cls.prof, city="新港",
            timeseries=timeseries or cls.ts, out_dir=cls.td / f"r3-{label}",
            save_id=save_id, run_id=run_id, synthetic=synthetic, revision=revision,
            manual_confirmed_metrics=manual)

    @staticmethod
    def _stdout_receipt(cp: subprocess.CompletedProcess) -> dict:
        lines = [ln for ln in cp.stdout.splitlines() if ln.strip()]
        return json.loads(lines[-1]) if lines else {}

    def test_r3_healthy_steps_payload_health_ok_and_service_coverage_clean(self) -> None:
        res = self.run_full(self.healthy, self.blind, "healthy-green")
        self.assertTrue(res["build_allowed"], res["build_blockers"])
        self.assertTrue(res["city_health_ok"], res["health_blockers"])
        self.assertEqual(res["status"], "OK")
        self.assertEqual(sorted(res["manual_confirmed_metrics"]), self.blind)
        explicit_health_steps = ("road_hierarchy", "service_coverage", "city_growth",
                                 "multimodal_transit", "city_systems", "forecast")
        for step, st in res["steps"].items():
            self.assertTrue(st.get("ok"), step)
            self.assertIsNot(st.get("health_ok"), False, f"{step} 步骤 health_ok=false")
            payload = json.loads(Path(st["output"]).read_text(encoding="utf-8"))
            # 任何显式 health_ok 都不得为 false；专项/预测载荷必须显式 true
            if "health_ok" in payload:
                self.assertIs(payload["health_ok"], True, f"{step} payload health_ok 非 true")
            if step in explicit_health_steps:
                self.assertIs(payload.get("health_ok"), True, f"{step} payload 缺显式 health_ok=true")
                self.assertIs(st.get("health_ok"), True, f"{step} 步骤缺显式 health_ok=true")
        self.assertTrue(res["steps"]["buildable"].get("health_ok"))
        sc_payload = json.loads(Path(res["steps"]["service_coverage"]["output"]).read_text(encoding="utf-8"))
        self.assertIs(sc_payload["health_ok"], True)
        self.assertIs(sc_payload["city_health_ok"], True)
        self.assertIs(sc_payload["summary"]["health_ok"], True)
        self.assertEqual(sc_payload["summary"]["critical_services"], [])
        self.assertEqual(sc_payload["summary"]["warn_services"], [])
        self.assertEqual(set(sc_payload["summary"]["ok_services"]), set(csc.REQUIRED_DEFAULT))
        self.assertTrue(all(v.get("status") == "ok" for v in sc_payload["services"].values()))

    def test_r3_every_missing_full_required_block_blocks_validate_and_run_audit(self) -> None:
        self.assertEqual(len(sc.FULL_REQUIRED_BLOCKS), 19)
        self.assertEqual(sc.FULL_REQUIRED_BLOCKS[-1], "resources")
        for block in sc.FULL_REQUIRED_BLOCKS:
            with self.subTest(block=block):
                data = copy.deepcopy(self.healthy)
                data.pop(block, None)
                # 即使自报 full+complete=true 也不得豁免缺失必需块
                data["coverage"] = {"scope": "full", "complete": True}
                vr = vss.validate(data, scope="full")
                self.assertFalse(vr["ok"], f"{block} 缺失必须 validate 失败")
                self.assertFalse(vr["coverage_complete"], block)
                self.assertIn(sc.COVERAGE_INCOMPLETE, vr["error_codes"], block)
                self.assertTrue(any(block in e for e in vr["errors"]), (block, vr["errors"][:3]))
                run = self.run_full(data, self.blind, f"missing-{block}")
                self.assertFalse(run["build_allowed"], block)
                self.assertFalse(run["ok"], block)
                self.assertFalse(run["steps"]["schema"]["ok"], block)
                self.assertFalse(run["coverage_complete"], block)
                self.assertNotEqual(run["status"], "OK", block)

    def test_r3_population_26000_without_demand_points_is_data_missing(self) -> None:
        data = copy.deepcopy(self.healthy)
        data["buildings"] = {"totalMatches": 0, "returned": 0,
                             "note": "r3 synthetic no-demand case", "buildings": []}
        self.assertEqual(data["city_overview"]["population"], 26000)
        cov = csc.check(data)
        self.assertEqual(cov["status"], "DATA_MISSING")
        self.assertFalse(cov["health_ok"])
        self.assertFalse(cov["city_health_ok"])
        self.assertEqual(cov["reason"], "DEMAND_DATA_MISSING")
        self.assertFalse(cov["applicable"])
        self.assertEqual(cov["summary"]["critical_services"], [])
        self.assertIs(cov["summary"]["health_ok"], False)
        run = self.run_full(data, self.blind, "data-missing")
        self.assertTrue(run["pipeline_ok"], run["steps"])
        self.assertFalse(run["city_health_ok"])
        self.assertFalse(run["build_allowed"])
        self.assertFalse(run["ok"])
        self.assertIn("NON_FORECAST_HEALTH_FAIL", run["health_blockers"])
        self.assertIn("CITY_HEALTH_NOT_OK", run["build_blockers"])
        self.assertIn("service_coverage", run["non_forecast_health_fail"])
        st = run["steps"]["service_coverage"]
        self.assertFalse(st["health_ok"])
        self.assertEqual(st["status"], "DATA_MISSING")
        payload = json.loads(Path(st["output"]).read_text(encoding="utf-8"))
        self.assertEqual(payload["summary"]["critical_services"], [])
        self.assertFalse(payload["health_ok"])

    def test_r3_specialty_health_false_blocks_city_health_and_build_allowed(self) -> None:
        # service_coverage critical_services 非空 -> health_ok=false -> 顶层门禁阻断
        crit = copy.deepcopy(self.healthy)
        buildings = crit["buildings"]["buildings"]
        buildings[:] = [b for b in buildings
                        if b.get("entity", {}).get("index") not in (313, 314, 315)]
        crit["buildings"]["totalMatches"] = len(buildings)
        crit["buildings"]["returned"] = len(buildings)
        stops = crit["transit_stops"]["stops"]
        stops[:] = [st for st in stops if st.get("entity", {}).get("index") != 505]
        crit["transit_stops"]["totalMatches"] = len(stops)
        crit["transit_stops"]["returned"] = len(stops)
        cov = csc.check(crit)
        self.assertFalse(cov["health_ok"])
        self.assertTrue(cov["summary"]["critical_services"])
        res = self.run_full(crit, self.blind, "critical-services")
        self.assertTrue(res["pipeline_ok"], res["steps"])
        self.assertFalse(res["city_health_ok"])
        self.assertFalse(res["build_allowed"])
        self.assertFalse(res["ok"])
        self.assertGreaterEqual(res["non_forecast_critical_services"], 1)
        self.assertIn("service_coverage", res["critical_service_steps"])
        self.assertFalse(res["steps"]["service_coverage"]["health_ok"])
        self.assertIn("NON_FORECAST_HEALTH_FAIL", res["health_blockers"])
        self.assertIn("CITY_HEALTH_NOT_OK", res["build_blockers"])

        # 任意专项显式 health_ok=false（即使无 critical/T1 issue）也必须阻断顶层门禁
        real = arh.audit

        def unhealthy(data, **kw):
            out = dict(real(data, **kw))
            out["health_ok"] = False
            out["city_health_ok"] = False
            return out

        arh.audit = unhealthy
        try:
            res2 = self.run_full(self.healthy, self.blind, "specialty-health-false")
        finally:
            arh.audit = real
        self.assertTrue(res2["pipeline_ok"], res2["steps"])
        self.assertEqual(res2["non_forecast_critical"], 0)
        self.assertEqual(res2["non_forecast_t1_redline"], 0)
        self.assertIn("road_hierarchy", res2["non_forecast_health_fail"])
        self.assertFalse(res2["steps"]["road_hierarchy"]["health_ok"])
        self.assertFalse(res2["city_health_ok"])
        self.assertFalse(res2["build_allowed"])
        self.assertIn("NON_FORECAST_HEALTH_FAIL", res2["health_blockers"])
        self.assertIn("CITY_HEALTH_NOT_OK", res2["build_blockers"])

    def test_r3_profile_rev1_reused_with_rev2_warning_and_mixed_revision_blocked(self) -> None:
        data = copy.deepcopy(self.healthy)
        data["revision"] = "2"
        rows = healthy_rows()
        for row in rows:
            row["revision"] = "2"
        ts2 = write_jsonl(self.td / "ts-rev2.jsonl", rows)
        res = self.run_full(data, self.blind, "profile-rev2", revision="2", timeseries=ts2)
        self.assertTrue(res["pipeline_ok"], res["steps"])
        self.assertTrue(res["city_health_ok"], res["health_blockers"])
        self.assertTrue(res["build_allowed"], res["build_blockers"])
        self.assertTrue(res["identity_ok"], res["identity_errors"])
        self.assertEqual(res["profile_revision"], "1")
        self.assertEqual(res["current_revision"], "2")
        self.assertIn("PROFILE_REVISION_DIFFERS", res["profile_revision_warning"] or "")
        self.assertIn("PROFILE_REVISION_DIFFERS", [w.get("code") for w in res["policy_warnings"]])
        self.assertEqual(res["summary"]["profile_revision"], "1")
        self.assertEqual(res["summary"]["current_revision"], "2")

        # 当前产物之间 revision 混合 -> 硬阻断
        mixed_rows = copy.deepcopy(rows)
        mixed_rows[0]["revision"] = "1"
        ts_mixed = write_jsonl(self.td / "ts-rev2-mixed.jsonl", mixed_rows)
        bad = self.run_full(data, self.blind, "profile-rev2-mixed",
                            revision="2", timeseries=ts_mixed)
        self.assertEqual(bad["status"], "IDENTITY_BLOCKED")
        self.assertFalse(bad["build_allowed"])
        self.assertFalse(bad["ok"])
        self.assertTrue(any("TIMESERIES_IDENTITY_MISMATCH" in e for e in bad["identity_errors"]),
                        bad["identity_errors"])
        # 输入快照 rev2 与 CLI/当前 rev1 冲突 -> 硬阻断
        bad2 = self.run_full(data, self.blind, "profile-rev-mismatch",
                             revision="1", timeseries=self.ts)
        self.assertEqual(bad2["status"], "IDENTITY_MISMATCH")
        self.assertIn("REVISION_MISMATCH", bad2["identity_errors"])
        self.assertFalse(bad2["build_allowed"])

    def test_r3_dashboard_profile_rev1_products_rev2_allowed_warning_and_mixed_blocked(self) -> None:
        dd = self.td / "dash-r3"
        dd.mkdir(exist_ok=True)
        snap2 = dd / "snap-rev2.json"
        h2 = copy.deepcopy(self.healthy)
        h2.update(save_id=SID, run_id="run-new", synthetic=True, revision="2")
        snap2.write_text(json.dumps(h2, ensure_ascii=False), encoding="utf-8")
        maps = dd / "maps"
        maps.mkdir(exist_ok=True)
        rec = dd / "receipt-rev2.json"
        cp_map = run_cli("render_planning_map.py", "--input", str(snap2),
                         "--out-dir", str(maps), "--name", "r3rev2", "--dpi", "60",
                         "--out", str(rec), "--save-id", SID, "--run-id", "run-new",
                         "--synthetic", "true", "--revision", "2")
        self.assertEqual(cp_map.returncode, 0, cp_map.stderr[:300])
        rec_data = json.loads(rec.read_text(encoding="utf-8"))
        self.assertEqual(rec_data["identity"]["revision"], 2)
        self.assertEqual(rec_data["revision"], 2)

        rows = healthy_rows()
        for row in rows:
            row["run_id"] = "run-new"
            row["revision"] = "2"
        ts2 = write_jsonl(dd / "ts-rev2.jsonl", rows)
        summary = {
            "schema_version": 3, "profile": "full", "mode": "finite",
            "generated_at": "2026-12-19T10:00:00+08:00",
            "save_id": SID, "run_id": "run-new", "synthetic": True, "revision": "2",
            "identity": {"city": "新港", "save_id": SID, "run_id": "run-new",
                         "synthetic": True, "revision": "2"},
            "status": "OK",
            "steps": {"schema": {"ok": True, "status": "OK"},
                      "mode": {"ok": True, "status": "MANUAL_CONFIRMED"}},
        }
        summary_p = dd / "summary-rev2.json"
        summary_p.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
        decisions = {
            "save_id": SID, "run_id": "run-new", "synthetic": True, "revision": "2",
            "identity": {"city": "新港", "save_id": SID, "run_id": "run-new",
                         "synthetic": True, "revision": "2"},
            "cards": [{"title": "r3 待拍板卡", "status": "待拍板",
                       "options": [{"name": "A", "pros": "快", "cons": "慢", "impact": "小"}],
                       "recommendation": "A"}],
        }
        dec_p = dd / "decisions-rev2.json"
        dec_p.write_text(json.dumps(decisions, ensure_ascii=False), encoding="utf-8")
        out = dd / "dashboard.html"

        def dashboard(*, summary_path: Path = summary_p, ts_path: Path = ts2,
                      receipt_path: Path = rec, decisions_path: Path = dec_p):
            return run_cli("render_dashboard.py", "--profile", str(self.prof),
                           "--audit-summary", str(summary_path), "--timeseries", str(ts_path),
                           "--maps-dir", str(maps), "--map-receipt", str(receipt_path),
                           "--decisions", str(decisions_path), "--out", str(out),
                           "--save-id", SID, "--run-id", "run-new", "--synthetic", "true",
                           "--revision", "2")

        cp = dashboard()
        self.assertEqual(cp.returncode, 0, cp.stdout[:400] + cp.stderr[:200])
        receipt = self._stdout_receipt(cp)
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["profile_revision"], "1")
        self.assertEqual(receipt["current_revision"], "2")
        self.assertIn("PROFILE_REVISION_DIFFERS", receipt["profile_revision_warning"] or "")
        html = out.read_text(encoding="utf-8")
        self.assertNotIn("IDENTITY_BLOCKED", html)
        self.assertIn("PROFILE_REVISION_DIFFERS", html)

        # 混合 revision：map receipt 仍旧 rev1 -> 阻断
        stale = json.loads(json.dumps(rec_data))
        stale["revision"] = "1"
        stale["identity"]["revision"] = "1"
        stale_p = dd / "receipt-rev1.json"
        stale_p.write_text(json.dumps(stale, ensure_ascii=False), encoding="utf-8")
        cp_mixed = dashboard(receipt_path=stale_p)
        self.assertEqual(cp_mixed.returncode, 1)
        self.assertIn("MAP_RECEIPT_REVISION_MISMATCH", cp_mixed.stdout)
        # 混合 revision：时序含 rev1 行 -> 阻断
        mixed_rows = copy.deepcopy(rows)
        mixed_rows[0]["revision"] = "1"
        ts_mixed = write_jsonl(dd / "ts-rev1-mixed.jsonl", mixed_rows)
        cp_ts = dashboard(ts_path=ts_mixed)
        self.assertEqual(cp_ts.returncode, 1)
        self.assertIn("TIMESERIES_REVISION_MISMATCH", cp_ts.stdout)

    def test_r3_dashboard_profile_only_requires_run_id_and_reports_audit_missing(self) -> None:
        dd = self.td / "dash-profile-only"
        dd.mkdir(exist_ok=True)
        maps = dd / "maps"
        maps.mkdir(exist_ok=True)
        out = dd / "dashboard.html"
        base_args = ["--profile", str(self.prof),
                     "--audit-summary", str(dd / "no-summary.json"),
                     "--timeseries", str(dd / "no-ts.jsonl"),
                     "--maps-dir", str(maps),
                     "--decisions", str(dd / "no-decisions.json"),
                     "--out", str(out)]
        cp = run_cli("render_dashboard.py", *base_args)
        self.assertEqual(cp.returncode, 1, cp.stdout[:300])
        rec = self._stdout_receipt(cp)
        self.assertFalse(rec["ok"])
        self.assertFalse(rec["identity_ok"])
        codes = [i.get("code") for i in rec.get("identity_issues", [])]
        self.assertIn("MISSING_RUN_ID", codes)

        cp2 = run_cli("render_dashboard.py", *base_args, "--run-id", "run-new")
        self.assertEqual(cp2.returncode, 0, cp2.stdout[:400] + cp2.stderr[:200])
        rec2 = self._stdout_receipt(cp2)
        self.assertTrue(rec2["ok"])
        self.assertTrue(rec2["identity_ok"])
        self.assertTrue(rec2["profile_only"])
        self.assertTrue(rec2["audit_missing"])
        self.assertEqual(rec2["audit_status"], "MISSING")
        self.assertFalse(rec2["audit_present"])
        self.assertEqual(rec2["run_id"], "run-new")

    def test_r3_toplevel_nested_identity_conflict_blocks_four_tools(self) -> None:
        base = copy.deepcopy(self.healthy)
        base["save_id"] = SID
        base["run_id"] = RID
        base["synthetic"] = True
        base["revision"] = "1"
        base["identity"] = {"city": "新港", "save_id": SID, "run_id": RID,
                            "synthetic": True, "revision": 1}
        other_vals = {"save_id": "other-save", "run_id": "other-run", "revision": 2}
        dd = self.td / "conflicts-r3"
        dd.mkdir(exist_ok=True)
        empty_maps = dd / "empty-maps"
        empty_maps.mkdir(exist_ok=True)
        for field, other in other_vals.items():
            with self.subTest(field=field):
                conflict = copy.deepcopy(base)
                conflict["identity"][field] = other
                # run_audit
                res = self.run_full(conflict, self.blind, f"raw-conflict-{field}")
                self.assertEqual(res["status"], "IDENTITY_MISMATCH", field)
                self.assertFalse(res["identity_ok"], field)
                self.assertFalse(res["build_allowed"], field)
                self.assertTrue(any(field.upper() in e or "IDENTITY_MISMATCH" in e
                                    for e in res["identity_errors"]), res["identity_errors"])
                # forecast CLI
                row = healthy_rows()[0]
                row["save_id"] = SID
                row["run_id"] = RID
                row["synthetic"] = True
                row["revision"] = "1"
                row["identity"] = dict(base["identity"])
                row["identity"][field] = other
                ts_path = write_jsonl(dd / f"fc-conflict-{field}.jsonl", [row])
                cp_fc = run_cli("forecast_trends.py", "--timeseries", str(ts_path),
                                "--save-id", SID, "--synthetic", "true", "--revision", "1")
                self.assertEqual(cp_fc.returncode, 2, field)
                out_fc = json.loads(cp_fc.stdout)
                self.assertFalse(out_fc["ok"], field)
                self.assertEqual(out_fc["status"], "IDENTITY_BLOCKED", field)
                self.assertTrue(any("TIMESERIES_IDENTITY_MISMATCH" in e and field in e
                                    for e in out_fc.get("identity_errors", [])),
                                out_fc.get("identity_errors"))
                # render_planning_map CLI
                snap_path = dd / f"snap-conflict-{field}.json"
                snap_path.write_text(json.dumps(conflict, ensure_ascii=False), encoding="utf-8")
                rec_path = dd / f"map-rec-conflict-{field}.json"
                cp_map = run_cli("render_planning_map.py", "--input", str(snap_path),
                                 "--out-dir", str(dd / "maps"), "--name", f"conf-{field}",
                                 "--dpi", "60", "--out", str(rec_path), "--save-id", SID,
                                 "--run-id", RID, "--synthetic", "true", "--revision", "1")
                self.assertEqual(cp_map.returncode, 2, field)
                rec = json.loads(rec_path.read_text(encoding="utf-8"))
                self.assertFalse(rec["ok"], field)
                self.assertEqual(rec["status"], "IDENTITY_BLOCKED", field)
                self.assertIn("IDENTITY_MISMATCH", rec["error_codes"], field)
                self.assertIn(f"{field.upper()}_MISMATCH", rec["error_codes"], field)
                # render_dashboard CLI（summary 顶层/嵌套冲突）
                summary = {
                    "schema_version": 3, "profile": "full", "mode": "finite",
                    "generated_at": "2026-12-19T10:00:00+08:00",
                    "save_id": SID, "run_id": RID, "synthetic": True, "revision": "1",
                    "identity": {"city": "新港", "save_id": SID, "run_id": RID,
                                 "synthetic": True, "revision": "1"},
                    "status": "OK",
                    "steps": {"schema": {"ok": True, "status": "OK"},
                              "mode": {"ok": True, "status": "MANUAL_CONFIRMED"}},
                }
                summary["identity"][field] = other
                sum_path = dd / f"sum-conflict-{field}.json"
                sum_path.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
                cp_dash = run_cli("render_dashboard.py", "--profile", str(self.prof),
                                  "--audit-summary", str(sum_path),
                                  "--timeseries", str(dd / "no-ts.jsonl"),
                                  "--maps-dir", str(empty_maps),
                                  "--decisions", str(dd / "no-decisions.json"),
                                  "--out", str(dd / f"dash-conflict-{field}.html"),
                                  "--save-id", SID, "--run-id", RID,
                                  "--synthetic", "true", "--revision", "1")
                self.assertEqual(cp_dash.returncode, 1, field)
                rec_dash = self._stdout_receipt(cp_dash)
                self.assertFalse(rec_dash["ok"], field)
                self.assertFalse(rec_dash["identity_ok"], field)
                issue_codes = [i.get("code") for i in rec_dash.get("identity_issues", [])]
                self.assertTrue(any(str(c).endswith("MISMATCH") for c in issue_codes),
                                issue_codes)

    def test_r3_explicit_run_id_keeps_one_sample_omitted_allows_three(self) -> None:
        rows = healthy_rows()
        multi = [dict(rows[0], run_id="R1"), dict(rows[1], run_id="R2"),
                 dict(rows[2], run_id="R3")]
        all3 = ft.forecast(multi, save_id=SID, synthetic=True, revision="1", strict_identity=True)
        self.assertEqual(all3["samples"], 3)
        self.assertFalse(all3["run_id_filter_applied"])
        one = ft.forecast(multi, save_id=SID, run_id="R2", synthetic=True, revision="1",
                          strict_identity=True)
        self.assertEqual(one["samples"], 1)
        self.assertEqual(one["requested_run_id"], "R2")
        self.assertTrue(one["run_id_filter_applied"])

    def test_r3_full_audit_snapshot_run_id_binds_output_and_keeps_default_history(self) -> None:
        work = self.td / "snapshot-run-id"
        work.mkdir()
        snapshot = work / "raw.json"
        identity = {"save_id": SID, "run_id": RID, "synthetic": True, "revision": "1"}
        snapshot.write_text(json.dumps(dict(self.healthy, **identity)), encoding="utf-8")
        rows = healthy_rows()
        for row in rows[:2]:
            row["run_id"] = "prior-run"
        ts = write_jsonl(work / "samples.jsonl", rows)
        args = ["--input", str(snapshot), "--profile", "full", "--mode", "finite",
                "--state-profile", str(work / "no-profile.json"), "--save-id", SID,
                "--synthetic", "true", "--revision", "1", "--timeseries", str(ts)]
        for metric in self.blind:
            args += ["--manual-check-confirm", metric]

        for explicit in (False, True):
            with self.subTest(explicit=explicit):
                out = work / f"summary-{explicit}.json"
                details = work / f"details-{explicit}"
                run_args = ["--run-id", RID] if explicit else []
                cp = run_cli("run_audit.py", *args, *run_args, "--out", str(out), "--out-dir", str(details))
                result = json.loads(out.read_text(encoding="utf-8"))
                self.assertEqual(cp.returncode, 0, result["build_blockers"])
                self.assertEqual(result["run_id"], RID)
                forecast = json.loads((details / "audit_forecast.json").read_text(encoding="utf-8"))
                self.assertEqual(forecast["identity"]["run_id"], RID)
                self.assertEqual(forecast["run_id_filter_applied"], explicit)
                self.assertEqual(forecast["samples"], 1 if explicit else 3)
                cash = next(item for item in forecast["forecasts"] if item["metric"] == "cash")
                self.assertEqual(cash["slope_per_step"], 0.0 if explicit else -10000.0)
                self.assertEqual(bool(forecast["cooldowns"]), not explicit)

        identity.pop("run_id")
        snapshot.write_text(json.dumps(dict(self.healthy, **identity)), encoding="utf-8")
        out = work / "summary-missing-run.json"
        cp = run_cli("run_audit.py", *args, "--out", str(out), "--out-dir", str(work / "blocked"))
        blocked = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(cp.returncode, 1, cp.stderr)
        self.assertEqual(blocked["status"], "IDENTITY_REQUIRED")
        self.assertIsNone(blocked["run_id"])
        self.assertFalse(blocked["build_allowed"])
        self.assertIn("MISSING_RUN_ID", blocked["identity_errors"])

    def test_r3_current_timeseries_requires_revision_at_all_cli_entry_points(self) -> None:
        work = self.td / "timeseries-revision"
        work.mkdir()
        identity_args = ["--save-id", SID, "--synthetic", "true"]
        snapshot = work / "snapshot.json"
        data = dict(self.healthy)
        data.pop("revision")
        snapshot.write_text(json.dumps(data), encoding="utf-8")
        summary = work / "result.json"
        details = work / "details"
        html_path = work / "dashboard.html"
        for case in ("current", "missing-row", "null-row", "blank-row", "unknown-current"):
            with self.subTest(case=case):
                rows = healthy_rows()
                rows[1]["run_id"] = "prior-run"
                rows[1]["interventions"][0]["name"] = "prior-run-tax-change"
                rev_args = ["--revision", "1"] if case != "unknown-current" else []
                if case == "missing-row":
                    rows[1].pop("revision")
                elif case == "null-row":
                    rows[1]["revision"] = None
                elif case == "blank-row":
                    rows[1]["revision"] = "  "
                ts = write_jsonl(work / "samples.jsonl", rows)

                audit = run_cli("run_audit.py", "--input", str(snapshot), "--profile", "traffic",
                                "--mode", "finite", "--state-profile", str(self.prof),
                                "--timeseries", str(ts), "--out", str(summary),
                                "--out-dir", str(details), *identity_args, *rev_args)
                audit_result = json.loads(summary.read_text(encoding="utf-8"))
                audit_forecast = json.loads((details / "audit_forecast.json").read_text(encoding="utf-8"))
                forecast = run_cli("forecast_trends.py", "--timeseries", str(ts), *identity_args, *rev_args)
                cli_forecast = json.loads(forecast.stdout)
                dash = run_cli("render_dashboard.py", "--profile", str(self.prof),
                               "--audit-summary", str(work / "no-summary.json"),
                               "--maps-dir", str(work / "no-maps"), "--decisions", str(work / "no-decisions.json"),
                               "--timeseries", str(ts), "--out", str(html_path), "--run-id", RID,
                               *identity_args, *rev_args)
                receipt = self._stdout_receipt(dash)
                html = html_path.read_text(encoding="utf-8")
                if case == "current":
                    self.assertTrue(audit_result["identity_ok"], audit_result["identity_errors"])
                    self.assertEqual((forecast.returncode, dash.returncode), (0, 0))
                    for result in (audit_forecast, cli_forecast):
                        self.assertEqual(result["samples"], 3)
                        self.assertTrue(result["cooldowns"])
                    self.assertIn("prior-run-tax-change", html)
                    continue

                self.assertEqual((audit.returncode, forecast.returncode, dash.returncode), (1, 2, 1))
                self.assertFalse(audit_result["build_allowed"])
                self.assertEqual(audit_result["status"], "IDENTITY_BLOCKED")
                for result in (audit_forecast, cli_forecast):
                    self.assertIn("MISSING_REVISION", " ".join(result["identity_errors"]))
                    self.assertEqual(result["forecasts"], [])
                    self.assertEqual(result["cooldowns"], [])
                self.assertEqual((receipt["forecasts"], receipt["cooldowns"]), (0, 0))
                self.assertNotIn("prior-run-tax-change", html)
                dash_code = ("TIMESERIES_CURRENT_REVISION_UNKNOWN" if case == "unknown-current"
                             else "TIMESERIES_IDENTITY_UNKNOWN")
                self.assertIn(dash_code, [item["code"] for item in receipt["identity_issues"]])
                self.assertEqual(receipt["current_revision"], None if case == "unknown-current" else "1")

    def test_r3_full_audit_requires_current_revision_even_without_history(self) -> None:
        fixture = dict(self.healthy)
        fixture.pop("revision")
        snapshot = self.td / "revisionless.json"
        snapshot.write_text(json.dumps(fixture), encoding="utf-8")
        result = self.td / "revisionless-result.json"
        args = ["--input", str(snapshot), "--state-profile", str(self.prof), "--mode", "finite",
                "--timeseries", str(self.td / "no-history.jsonl"), "--out", str(result),
                "--out-dir", str(self.td / "revisionless-details"), "--save-id", SID,
                "--run-id", RID, "--synthetic", "true"]
        for metric in self.blind:
            args += ["--manual-check-confirm", metric]

        full = run_cli("run_audit.py", "--profile", "full", *args)
        self.assertEqual(full.returncode, 1, full.stderr)
        blocked = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(blocked["status"], "IDENTITY_REQUIRED")
        self.assertFalse(blocked["identity_ok"])
        self.assertFalse(blocked["build_allowed"])
        self.assertIn("MISSING_REVISION", blocked["identity_errors"])

        current = run_cli("run_audit.py", "--profile", "full", "--revision", "1", *args)
        self.assertEqual(current.returncode, 1, current.stderr)
        assessed = json.loads(result.read_text(encoding="utf-8"))
        self.assertTrue(assessed["identity_ok"], assessed["identity_errors"])
        self.assertEqual(assessed["steps"]["forecast"]["status"], "NO_DATA")

        diagnostic = run_cli("run_audit.py", "--profile", "probe", *args)
        probe = json.loads(result.read_text(encoding="utf-8"))
        self.assertIn("schema", probe["steps"], diagnostic.stderr)
        self.assertFalse(probe["build_allowed"])

    def test_r3_forecast_cli_rejects_interventions_without_row_identity(self) -> None:
        inp = self.td / "unbound-interventions.json"
        rows = healthy_rows()
        events = rows[1].pop("interventions")
        inp.write_text(json.dumps({"series": rows, "interventions": events}), encoding="utf-8")
        args = ["--input", str(inp), "--save-id", SID, "--synthetic", "true", "--revision", "1"]
        blocked = run_cli("forecast_trends.py", *args)
        self.assertEqual(blocked.returncode, 2, blocked.stderr)
        result = json.loads(blocked.stdout)
        self.assertIn("UNBOUND_INTERVENTIONS", " ".join(result["identity_errors"]))
        self.assertEqual(result["cooldowns"], [])

        rows[1]["interventions"] = events
        inp.write_text(json.dumps({"series": rows}), encoding="utf-8")
        current = run_cli("forecast_trends.py", *args)
        self.assertEqual(current.returncode, 0, current.stderr)
        self.assertTrue(json.loads(current.stdout)["cooldowns"])

    def test_r3_six_independent_cli_identity_conflict_invalid_synthetic_and_legacy_diagnostic(self) -> None:
        conflict_data = read_fixture()
        conflict_data["save_id"] = "other-save"
        conflict_path = self.td / "cli-r3-conflict.json"
        conflict_path.write_text(json.dumps(conflict_data, ensure_ascii=False), encoding="utf-8")
        cli_dir = self.td / "cli-r3"
        cli_dir.mkdir(exist_ok=True)
        city_log = cli_dir / "city-log.md"

        def mk_args(script: str, inp: Path, out: Path) -> list[str]:
            if script == "city_growth_check.py":
                return ["--input", str(inp), "--mode", "finite", "--out", str(out)]
            if script == "audit_city_systems.py":
                return ["--input", str(inp), "--mode", "finite",
                        "--city-log", str(city_log), "--out", str(out)]
            return ["--input", str(inp), "--out", str(out)]

        scripts = [
            "find_buildable_zone.py", "audit_road_hierarchy.py",
            "check_service_coverage.py", "city_growth_check.py",
            "audit_multimodal_transit.py", "audit_city_systems.py",
        ]
        for idx, script in enumerate(scripts):
            with self.subTest(script=script):
                def invoke(tag: str, inp: Path, *extra: str):
                    out = cli_dir / f"{idx}-{tag}.json"
                    cp = run_cli(script, *mk_args(script, inp, out), *extra)
                    payload = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
                    return cp, payload

                cp, payload = invoke("legal", SRC_FIXTURE, "--save-id", "S1",
                                     "--run-id", "R1", "--synthetic", "true")
                self.assertEqual(cp.returncode, 0, (script, cp.stderr[:300]))
                self.assertEqual(payload.get("save_id"), "S1", script)
                self.assertIs(payload.get("synthetic"), True, script)

                # 缺 save_id -> rc2 IDENTITY_REQUIRED
                cp, payload = invoke("nosave", SRC_FIXTURE, "--run-id", "R1",
                                     "--synthetic", "true")
                self.assertEqual(cp.returncode, 2, script)
                self.assertFalse(payload.get("ok"), script)
                self.assertEqual(payload.get("status"), "IDENTITY_REQUIRED", script)
                self.assertIn("MISSING_SAVE_ID", payload.get("identity_errors", []), script)
                # 缺 synthetic -> rc2 IDENTITY_REQUIRED
                cp, payload = invoke("nosyn", SRC_FIXTURE, "--save-id", "S1",
                                     "--run-id", "R1")
                self.assertEqual(cp.returncode, 2, script)
                self.assertEqual(payload.get("status"), "IDENTITY_REQUIRED", script)
                self.assertIn("MISSING_SYNTHETIC", payload.get("identity_errors", []), script)
                # 非法 synthetic -> rc2，不得默认成 false
                cp, payload = invoke("badsyn", SRC_FIXTURE, "--save-id", "S1",
                                     "--run-id", "R1", "--synthetic", "maybe")
                self.assertEqual(cp.returncode, 2, script)
                self.assertEqual(payload.get("status"), "IDENTITY_MISMATCH", script)
                self.assertIn("INVALID_SYNTHETIC", payload.get("identity_errors", []), script)
                # 输入快照与 CLI save_id 冲突 -> rc2
                cp, payload = invoke("conflict", conflict_path, "--save-id", "S1",
                                     "--run-id", "R1", "--synthetic", "true")
                self.assertEqual(cp.returncode, 2, script)
                self.assertEqual(payload.get("status"), "IDENTITY_MISMATCH", script)
                self.assertIn("SAVE_ID_MISMATCH", payload.get("identity_errors", []), script)
                # --allow-legacy 仅缺省身份诊断放行，输出诊断标记
                cp, payload = invoke("legacy", SRC_FIXTURE, "--allow-legacy")
                self.assertEqual(cp.returncode, 0, (script, cp.stderr[:300]))
                self.assertIs(payload.get("legacy_diagnostic"), True, script)
                self.assertIs(payload.get("diagnostic_only"), True, script)
                # 存在身份冲突时 --allow-legacy 不得绕过
                cp, payload = invoke("legacy-conflict", conflict_path, "--save-id", "S1",
                                     "--synthetic", "true", "--allow-legacy")
                self.assertEqual(cp.returncode, 2, script)
                self.assertEqual(payload.get("status"), "IDENTITY_MISMATCH", script)


# --------------------------------------------------------------------------------------
# source_contract 模块遮蔽回归：legacy 最小输入（无 noise_sources）必须能跑完 audit()
#
# 原崩溃点（audit_city_systems.audit 尾部）：
#   noise_geometry_unverified = noise_endpoints_only
#                               or top_geom_fid == source_contract.GEOMETRY_FIDELITY_ENDPOINTS_ONLY
# legacy 输入 noise_endpoints_only=False，必须求值右侧模块常量；一旦模块名被
# supply_chain 局部字典（sc / source_contract = data.get("supply_chain") ...）遮蔽，
# 就抛 AttributeError: 'dict' object has no attribute 'GEOMETRY_FIDELITY_ENDPOINTS_ONLY'。
# 只补一个 ENDPOINTS_ONLY 噪声源会让左侧为 True 短路跳过该属性访问，属于回避原崩溃，
# 因此两个分支拆成独立用例分别断言。
# --------------------------------------------------------------------------------------
class LegacyMinimalInputRegressionTests(unittest.TestCase):
    @staticmethod
    def legacy_minimal() -> dict:
        # 最小 legacy 输入：无 noise_sources、无 source_aligned 标记
        return {"city": {"name": "x"}, "population": 1, "money": 1, "roads": []}

    def test_legacy_minimal_input_without_noise_sources(self) -> None:
        data = self.legacy_minimal()
        self.assertNotIn("noise_sources", data, "本用例必须保持无 noise_sources，否则短路会掩盖原崩溃")
        self.assertNotIn("_source_aligned", data)

        # 模块引用仍是模块本身，未被别名替换或被局部变量顶掉
        mod = getattr(acs, "source_contract", None)
        self.assertIsNotNone(mod, "audit_city_systems 必须以 source_contract 名引用契约模块")
        self.assertIs(mod, sc)
        self.assertNotIn("source_contract", acs.audit.__code__.co_varnames,
                         "audit() 内不得出现同名局部变量遮蔽 source_contract 模块")

        res = acs.audit(data)  # 原崩溃：AttributeError，必须不抛
        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("city"), "x")

        # legacy 诊断
        diag = res.get("summary", {}).get("diagnosis")
        self.assertIsInstance(diag, dict)
        self.assertIn("root_cause", diag)
        self.assertNotEqual(diag["root_cause"], sc.UNOBSERVABLE)

        # education provenance（legacy 未提供 education -> 显式回传该字段）
        self.assertIn("education_provenance", res)
        self.assertIn("education_provenance", res.get("summary", {}))
        self.assertIn("education_status", res)
        self.assertIn("education_status", res.get("summary", {}))
        self.assertEqual(res.get("manual_supplied_unverified"), [])

        # geometry 字段（legacy 无噪声源 -> 字段齐全但不臆造 UNOBSERVABLE）
        for key in ("geometry_fidelity", "geometry_status", "road_centerline_geometry",
                    "geometry_unverified", "manual_review_required"):
            self.assertIn(key, res, f"缺少 geometry 字段 {key}")
        for key in ("geometry_status", "road_centerline_geometry", "geometry_unverified",
                    "noise_geometry_fidelity", "noise_violations_status"):
            self.assertIn(key, res.get("summary", {}), f"summary 缺少 geometry 字段 {key}")
        self.assertFalse(res["geometry_unverified"])
        self.assertFalse(res["manual_review_required"])
        self.assertIsNone(res["geometry_status"])
        self.assertIsNone(res["geometry_fidelity"])
        codes = [a.get("code") for a in res.get("advisories", [])]
        self.assertNotIn("NOISE_GEOMETRY_ENDPOINTS_ONLY", codes,
                         "无 noise_sources 的 legacy 输入不得凭空触发端点几何告警")

    def test_endpoints_only_noise_source_still_reports_unobservable(self) -> None:
        data = self.legacy_minimal()
        data["noise_sources"] = [{
            "id": "n1", "kind": "commercial", "x": 0, "z": 0, "x2": 10, "z2": 10,
            "geometry_fidelity": "ENDPOINTS_ONLY",
        }]
        res = acs.audit(data)
        self.assertTrue(res.get("ok"))
        self.assertTrue(res.get("geometry_unverified"))
        self.assertTrue(res.get("manual_review_required"))
        self.assertEqual(res.get("geometry_status"), sc.UNOBSERVABLE)
        self.assertEqual(res.get("summary", {}).get("geometry_status"), sc.UNOBSERVABLE)
        self.assertEqual(res.get("summary", {}).get("noise_violations_status"), sc.UNOBSERVABLE)
        self.assertEqual(res.get("geometry_fidelity"), "ENDPOINTS_ONLY")
        self.assertEqual(res.get("summary", {}).get("noise_geometry_fidelity"), "ENDPOINTS_ONLY")
        self.assertEqual(res.get("summary", {}).get("noise_geometry_unverified_sources"), 1)
        codes = [a.get("code") for a in res.get("advisories", [])]
        self.assertIn("NOISE_GEOMETRY_ENDPOINTS_ONLY", codes)


if __name__ == "__main__":
    unittest.main(verbosity=2)
