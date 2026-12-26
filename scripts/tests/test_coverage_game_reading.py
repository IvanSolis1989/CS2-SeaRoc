"""诊所、小学、小公园：直线代理判红时，用同一份快照里游戏自己的读数决定停工还是提醒。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_service_coverage as csc  # noqa: E402

SERVICES = ["clinic", "primary_school", "small_park"]
HOMES, FAMILIES = 40, 400


def city(near=20, **covered):
    """40 栋住宅，near 栋挨着诊所、小学、公园，其余在 3 km 外；covered 给出各服务覆盖的（栋，户）。"""
    def row(name):
        homes, families = covered.get(name, (HOMES, FAMILIES))
        return {"service": name, "residentialBuildings": HOMES, "coveredBuildings": homes, "coveredHouseholds": families}

    places = [("Low Density Residential", 0 if i < near else 3000) for i in range(HOMES)]
    places += [("Medical Clinic", 0), ("Elementary School", 0), ("Small Park", 0)]
    buildings = [{"entity": {"index": i, "version": 1}, "prefab": prefab, "position": {"x": x, "y": 0, "z": i}}
                 for i, (prefab, x) in enumerate(places)]
    level = {"students": 90, "capacity": 200, "eligible": 100, "schools": 1, "schoolsInactive": 0}
    sections = {
        "serviceCoverage": {"households": FAMILIES, "buildingsWithoutCoverageData": 0,
                            "services": [row(name) for name in ("Healthcare", "Education", "Park")]},
        "healthcare": {"sick": 5, "patients": 3, "patientCapacity": 100, "hospitals": 1, "hospitalsInactive": 0},
        "education": {"levels": [{"level": "elementary", **level}, {"level": "highSchool", **level}]}}
    return {"schema_version": 2, "city_overview": {"population": 1000},
            "state": {"cityName": "测试城", "simulation": {"frameIndex": 500}},
            "buildings": {"totalMatches": len(buildings), "returned": len(buildings), "buildings": buildings},
            "city_facts": {"schemaVersion": 1, "gameVersion": "g", "bridgeVersion": "b", "cityName": "测试城",
                           "frameIndex": 500, "stalenessWarning": None,
                           "sections": {name: {"ok": True, "data": data} for name, data in sections.items()}}}


def data_of(snapshot, name):
    return snapshot["city_facts"]["sections"][name]["data"]


class GameReadingTests(unittest.TestCase):
    def red(self, snapshot, required=SERVICES):
        return csc.check(snapshot, required=list(required))["summary"]["critical_services"]

    def test_good_game_readings_turn_the_three_proxy_reds_into_reminders(self):
        result = csc.check(city(Park=(20, 200)), required=SERVICES)
        self.assertTrue(result["health_ok"] and result["city_health_ok"])
        self.assertEqual(result["summary"]["warn_services"], SERVICES)
        for name, note in zip(SERVICES, result["summary"]["proxy_downgrades"]):
            with self.subTest(name):
                self.assertEqual(result["services"][name]["proxy_status"], "critical")
                for part in ("代理覆盖 50.0%", "(3000,", "20 栋", "不停工"):  # 代理覆盖率、偏远位置和结论都看得到
                    self.assertIn(part, note)
        self.assertIn("Healthcare 覆盖 40/40 栋", result["services"]["clinic"]["note"])
        self.assertIn("Park 覆盖 20/40 栋（50.0%）、200/400 户（50.0%）", result["services"]["small_park"]["note"])
        self.assertIn("跟着住宅补建", result["services"]["small_park"]["note"])

    def test_buildings_and_households_must_both_reach_the_line(self):
        for service, game, line in (("clinic", "Healthcare", 90), ("primary_school", "Education", 90), ("small_park", "Park", 50)):
            homes, families = HOMES * line // 100, FAMILIES * line // 100
            for covered, red in (((homes, families), []), ((homes - 1, FAMILIES), [service]), ((HOMES, families - 1), [service])):
                with self.subTest(service, covered=covered):
                    self.assertEqual(self.red(city(**{game: covered}), [service]), red)

    def test_short_capacity_or_idle_facilities_keep_the_red(self):
        for service, section, change in (
                ("clinic", "healthcare", {"sick": 101}), ("clinic", "healthcare", {"patientCapacity": 0, "sick": 0}),
                ("clinic", "healthcare", {"hospitalsInactive": 1}), ("clinic", "healthcare", {"hospitals": 0}),
                ("primary_school", "education", {"eligible": 201}), ("primary_school", "education", {"schoolsInactive": 1}),
                ("primary_school", "education", {"schools": 0, "capacity": 0, "students": 0, "eligible": 0})):
            with self.subTest(service, change=change):
                snapshot = city()
                data = data_of(snapshot, section)
                (data if section == "healthcare" else data["levels"][0]).update(change)
                self.assertEqual(self.red(snapshot), [service])

    def test_unusable_readings_leave_the_proxy_verdict_alone(self):
        def section(name, **change):
            return lambda s: data_of(s, name).update(change)

        def every_row(key, value):
            return lambda s: [row.update({key: value}) for row in data_of(s, "serviceCoverage")["services"]]

        cases = {
            "旧桥": lambda s: s.pop("city_facts"),
            "分区失败": lambda s: s["city_facts"]["sections"]["serviceCoverage"].update(ok=False),
            "读档后旧值": lambda s: s["city_facts"].update(stalenessWarning="stale"),
            "别的快照": lambda s: s["city_facts"].update(frameIndex=499),
            "别的城市": lambda s: s["city_facts"].update(cityName="别的城"),
            "清单不全": lambda s: s["buildings"].update(totalMatches=60),
            "采集不完整": lambda s: s.update(coverage={"complete": False}),
            "栋数为 0": every_row("residentialBuildings", 0),
            "户数为 0": section("serviceCoverage", households=0),
            "缺覆盖户数": every_row("coveredHouseholds", None),
            "缺服务行": section("serviceCoverage", services=[]),
            "没有覆盖数据的住宅多": section("serviceCoverage", buildingsWithoutCoverageData=5),
            "游戏只统计了一部分住宅": every_row("residentialBuildings", 30),
        }
        for label, change in cases.items():
            with self.subTest(label):
                snapshot = city()
                change(snapshot)
                self.assertEqual(self.red(snapshot), SERVICES)
        for service, name in (("clinic", "healthcare"), ("primary_school", "education")):
            with self.subTest(name):
                snapshot = city()
                snapshot["city_facts"]["sections"][name] = {"ok": False, "error": "x"}
                self.assertEqual(self.red(snapshot), [service])

    def test_low_game_coverage_is_red_even_when_the_proxy_looks_good(self):
        snapshot = city(near=HOMES, Healthcare=(19, 400), Education=(40, 199), Park=(19, 199))
        self.assertEqual(self.red(snapshot), SERVICES)
        self.assertEqual(csc.check(snapshot, required=SERVICES)["services"]["clinic"]["proxy_status"], "ok")

    def test_other_services_and_missing_facilities_are_not_excused(self):
        snapshot = city()
        snapshot["buildings"]["buildings"][HOMES]["prefab"] = "High School"  # 诊所换成高中：一座诊所都没有
        self.assertEqual(self.red(snapshot, ["clinic", "middle_school", "bus_stop"]),
                         ["clinic", "middle_school", "bus_stop"])


if __name__ == "__main__":
    unittest.main()
