"""程序指纹取的脚本：编单时真正执行到的一个不少，无关的不算。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compile_tools  # noqa: E402
import plan_executor as pe  # noqa: E402
from test_city_plan import sample  # noqa: E402
from test_plan_executor import ExecutorCase  # noqa: E402


class CompileToolsTests(ExecutorCase):
    def test_every_script_that_runs_while_compiling_is_counted(self):
        self.write_plan(sample())
        for _ in range(2):  # 编第二遍时走续办那条路
            pe.compile_orders(self.plan_path, None, (1, 2), self.city.snapshot(self.revision), campaign_from=1)
            self.revision += 1
        ran = set()

        def watch(frame, event, arg):
            file = Path(frame.f_code.co_filename)
            if event == "call" and file.parent == compile_tools.HERE:
                ran.add(file.stem)
        sys.setprofile(watch)
        try:
            batch = pe._Batch(self.plan_path, None, (1, 2), self.city.snapshot(self.revision), campaign_from=1)
            batch.check(batch.phases)
            for phase in batch.phases:
                batch.compile(phase)
        finally:
            sys.setprofile(None)
        self.assertEqual(batch.done, [1, 2])
        self.assertGreater(len(ran), 8)
        self.assertLessEqual(ran, set(compile_tools.used()))

    def test_scripts_that_only_run_the_game_or_draw_maps_are_left_out(self):
        self.assertFalse({"build_campaign", "sim_hold", "order_list", "run_audit", "render_planning_map", "record_metrics"} & set(compile_tools.used()))


if __name__ == "__main__":
    unittest.main()
