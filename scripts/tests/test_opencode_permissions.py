import sys
import unittest
from fnmatch import fnmatchcase
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import source_contract  # noqa: E402
import sync_agents  # noqa: E402


class OpenCodePermissionTests(unittest.TestCase):
    def test_cs2_permissions_match_namespaced_v2_actions(self):
        agents = {
            name: sync_agents.parse_agent(REPO / "docs/agents" / f"{name}.md")
            for name in sync_agents.ALL_NAMES
        }
        config = sync_agents._build_opencode_config(agents)
        # OpenCode v2.6.4 permission.assert uses the server name as a prefix,
        # even though each tool registered by this MCP already starts with cs2_.
        actions = {f"cs2_{tool}" for tool in source_contract.READ_ONLY_TOOLS + source_contract.WRITE_TOOLS}
        expected = {
            "snapshot-analyst": {f"cs2_{tool}" for tool in source_contract.READ_ONLY_TOOLS},
            "carto-visual-inspector": {
                "cs2_cs2_get_camera", "cs2_cs2_set_camera", "cs2_cs2_screenshot",
                "cs2_cs2_game_state", "cs2_cs2_list_roads", "cs2_cs2_list_buildings",
                "cs2_cs2_gridmap", "cs2_cs2_terrain", "cs2_cs2_traffic",
            },
            "builder-ops": actions,
        }
        for name, agent in config["agents"].items():
            with self.subTest(agent=name):
                rules = config["permissions"] + agent["permissions"]
                allowed = {
                    action for action in actions
                    if next(rule["effect"] for rule in reversed(rules)
                            if fnmatchcase(action, rule["action"]) and rule["resource"] == "*") == "allow"
                }
                self.assertEqual(allowed, expected.get(name, set()))

        self.assertIn(
            {"action": "cities2-kb_search_encyclopedia", "resource": "*", "effect": "allow"},
            config["agents"]["snapshot-analyst"]["permissions"],
        )
