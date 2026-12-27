import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prepare_bridge as bridge


class PrepareBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if shutil.which("git") is None:
            raise unittest.SkipTest("Git is required to exercise the offline bridge preparation")
        sandbox = tempfile.TemporaryDirectory()
        cls.addClassCleanup(sandbox.cleanup)
        cls.template = Path(sandbox.name).resolve()
        cls.source = cls.template / "upstream source"
        cls.source.mkdir()
        bridge._git(cls.source, "init", "--template=")
        bridge._git(cls.source, "config", "user.name", "Offline Fixture")
        bridge._git(cls.source, "config", "user.email", "offline@example.test")
        original = "first\nsecond\nthird\nfourth\nfifth\nsixth\n"
        file = cls.source / "tracked.txt"
        file.write_bytes(original.encode())
        bridge._git(cls.source, "add", "tracked.txt")
        bridge._git(cls.source, "commit", "-qm", "base")
        cls.base = bridge._git(cls.source, "rev-parse", "HEAD").decode().strip()
        inputs = cls.template / bridge.PATCH_DIRECTORY
        inputs.mkdir(parents=True)
        ports = {}
        previous = {}
        for number, name in enumerate(bridge.STAGES):
            file.write_bytes(original.replace("third", f"stage {number}").encode())
            options = ("--unified=0",) if number == 0 else ()
            patch = bridge._git(cls.source, "diff", *options, "HEAD")
            patch_path = bridge.PATCH_DIRECTORY / (name + ".patch")
            (cls.template / patch_path).write_bytes(patch)
            bridge._git(cls.source, "add", "tracked.txt")
            tree = bridge._git(cls.source, "write-tree").decode().strip()
            bridge._git(cls.source, "commit", "-qm", name)
            ports[name] = {
                "candidate_base": {
                    "component": "cs2_mcp",
                    "commit": cls.base,
                    "path": bridge.DESTINATION.as_posix(),
                    **previous,
                },
                "patch": patch_path.as_posix(),
                "patch_sha256": hashlib.sha256(patch).hexdigest(),
                "candidate_source_tree": tree,
                "bridge_version": bridge.VERSION,
            }
            previous = {"applies_after": patch_path.as_posix(), "base_source_tree": tree}
        cls.lock = {"components": {"cs2_mcp": {"path": bridge.SOURCE.as_posix(), "commit": cls.base}},
                    "source_ports": ports}
        cls.tree = tree

    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve()
        shutil.copytree(self.template / bridge.PATCH_DIRECTORY, self.root / bridge.PATCH_DIRECTORY)
        (self.root / "docs").mkdir()
        self.lock = json.loads(json.dumps(type(self).lock))
        self.destination = self.root / bridge.DESTINATION
        self.write_lock()

    def write_lock(self):
        (self.root / "docs/upstream-lock.json").write_text(json.dumps(self.lock), encoding="utf-8")

    def test_prepares_all_stages_and_revalidates_without_changing_either_index(self):
        source_index = (self.source / ".git/index").read_bytes()
        self.assertEqual(bridge.prepare(self.root, self.source)["status"], "PREPARED")
        index = (self.destination / ".git/index").read_bytes()
        report = bridge.prepare(self.root)
        self.assertEqual(report["status"], "VERIFIED")
        self.assertEqual(report["base"], self.base)
        self.assertEqual(tuple(report["stages"]), bridge.STAGES)
        self.assertEqual(report["stages"][bridge.STAGES[-1]], self.tree)
        self.assertIn(b"stage 7", (self.destination / "tracked.txt").read_bytes())
        self.assertEqual(bridge._git(self.destination, "remote"), b"")
        self.assertFalse((self.destination / ".git/objects/info/alternates").exists())
        self.assertEqual((self.destination / ".git/index").read_bytes(), index)
        self.assertEqual((self.source / ".git/index").read_bytes(), source_index)

    def test_reuses_the_default_vendor_checkout(self):
        source = self.root / bridge.SOURCE
        source.parent.mkdir()
        bridge._git(source.parent, "clone", "--local", "--no-hardlinks", "--", str(self.source), str(source))
        self.assertEqual(bridge.prepare(self.root)["status"], "PREPARED")

    def test_rejects_tampered_patch_before_creating_output(self):
        first = self.lock["source_ports"][bridge.STAGES[0]]
        path = self.root / first["patch"]
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            bridge.prepare(self.root, self.source)
        self.assertFalse(self.destination.exists())

    def test_rejects_wrong_intermediate_tree_even_with_valid_patch_bytes(self):
        ports = self.lock["source_ports"]
        ports[bridge.STAGES[2]]["candidate_source_tree"] = "1" * 40
        ports[bridge.STAGES[3]]["candidate_base"]["base_source_tree"] = "1" * 40
        self.write_lock()
        with self.assertRaisesRegex(ValueError, "cs2_planning tree mismatch"):
            bridge.prepare(self.root, self.source)
        self.assertFalse(self.destination.exists())
        self.assertEqual(list(self.destination.parent.iterdir()), [])

    def test_rejects_wrong_upstream_commit(self):
        self.lock["components"]["cs2_mcp"]["commit"] = "1" * 40
        for port in self.lock["source_ports"].values():
            port["candidate_base"]["commit"] = "1" * 40
        self.write_lock()
        with self.assertRaisesRegex(ValueError, "git checkout failed"):
            bridge.prepare(self.root, self.source)
        self.assertFalse(self.destination.exists())

    def test_keeps_existing_non_repository_directory(self):
        self.destination.mkdir(parents=True)
        kept = self.destination / "user-file"
        kept.write_bytes(b"existing content")
        with self.assertRaisesRegex(ValueError, "Existing destination is not a Git checkout"):
            bridge.prepare(self.root, self.source)
        self.assertEqual(kept.read_bytes(), b"existing content")

    def test_keeps_existing_worktree_edit_and_distinct_index(self):
        bridge.prepare(self.root, self.source)
        edited = self.destination / "tracked.txt"
        edited.write_bytes(b"uncommitted change")
        with self.assertRaisesRegex(ValueError, "Existing destination differs"):
            bridge.prepare(self.root, self.source)
        self.assertEqual(edited.read_bytes(), b"uncommitted change")
        bridge._git(self.destination, "add", "tracked.txt")
        index = (self.destination / ".git/index").read_bytes()
        with self.assertRaisesRegex(ValueError, "staged tree is different"):
            bridge.prepare(self.root, self.source)
        self.assertEqual((self.destination / ".git/index").read_bytes(), index)


if __name__ == "__main__":
    unittest.main()
