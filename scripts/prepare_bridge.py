"""Recreate the pinned searoc.8 source from an existing local Git repository."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path("vendor/cities-skylines-2-mcp")
DESTINATION = Path(".local/upstreams/cs2mcp-actions")
PATCH_DIRECTORY = Path("patches/cs2mcp")
VERSION = "0.9.0-searoc.8"
STAGES = (
    "cs2_terraform",
    "cs2_city_facts",
    "cs2_planning",
    "cs2_save_rollback",
    "cs2_network_transit_panels",
    "cs2_acceptance_hardening",
    "cs2_junction_controls",
    "cs2_city_actions",
)


def _git(directory, *args, input_bytes=None):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        GIT_ALLOW_PROTOCOL="file",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_OPTIONAL_LOCKS="0",
        GIT_TERMINAL_PROMPT="0",
    )
    result = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-C", str(directory), *args],
        input=input_bytes,
        capture_output=True,
        env=env,
    )
    if result.returncode:
        error = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"git {args[0]} failed ({result.returncode}): {error or 'unexpected state'}")
    return result.stdout


def _oid(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError(f"Invalid Git object ID in upstream lock: {value!r}")
    return value


def _locked_stages(root):
    lock = json.loads((root / "docs/upstream-lock.json").read_text(encoding="utf-8"))
    component = lock["components"]["cs2_mcp"]
    if Path(component["path"]) != SOURCE:
        raise ValueError("The locked upstream path does not match the searoc.8 source")
    base = _oid(component["commit"])
    ports = lock["source_ports"]
    last = ports[STAGES[-1]]
    if last["bridge_version"] != VERSION or Path(last["candidate_base"]["path"]) != DESTINATION:
        raise ValueError("The locked bridge version or destination does not match searoc.8")

    patch_directory = root / PATCH_DIRECTORY
    if patch_directory.resolve() != patch_directory:
        raise ValueError("The patch directory must be inside the repository at its locked path")
    stages = []
    previous_patch = previous_tree = None
    for name in STAGES:
        port = ports[name]
        candidate = port["candidate_base"]
        patch_name = port["patch"]
        patch_path = root / patch_name
        stage_tree = _oid(port["candidate_source_tree"])
        if (
            candidate["component"] != "cs2_mcp"
            or candidate["commit"] != base
            or candidate.get("applies_after") != previous_patch
            or candidate.get("base_source_tree") != previous_tree
        ):
            raise ValueError(f"Upstream lock base or patch chain mismatch at {name}")
        if patch_path.parent != patch_directory or patch_path.resolve() != patch_path:
            raise ValueError(f"Invalid patch path at {name}: {patch_name}")
        patch_bytes = patch_path.read_bytes()
        if hashlib.sha256(patch_bytes).hexdigest() != port["patch_sha256"]:
            raise ValueError(f"SHA-256 mismatch for {patch_name}")
        stages.append((name, patch_bytes, stage_tree))
        previous_patch, previous_tree = patch_name, stage_tree
    return base, stages


def _check_source(source, destination):
    if not source.is_dir() or source in destination.parents:
        raise ValueError(f"Expected a separate existing local upstream Git repository: {source}")
    bare = _git(source, "rev-parse", "--is-bare-repository").strip() == b"true"
    root_flag = "--absolute-git-dir" if bare else "--show-toplevel"
    git_root = Path(os.fsdecode(_git(source, "rev-parse", root_flag).rstrip(b"\r\n"))).resolve()
    if git_root != source:
        raise ValueError(f"Source must be the root of a local Git repository: {source}")


def _replay(source, checkout, base, stages):
    _git(checkout.parent, "clone", "--local", "--no-hardlinks", "--no-checkout", "--template=", "--",
         str(source), str(checkout))
    _git(checkout, "checkout", "--detach", base)
    if _git(checkout, "rev-parse", "HEAD").decode().strip() != base:
        raise ValueError("The restored checkout does not have the locked upstream commit")
    _git(checkout, "remote", "remove", "origin")
    for name, patch, expected_tree in stages:
        options = ("--unidiff-zero",) if name == "cs2_terraform" else ()
        try:
            _git(checkout, "apply", "--index", *options, "-", input_bytes=patch)
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from exc
        actual_tree = _git(checkout, "write-tree").decode().strip()
        if actual_tree != expected_tree:
            raise ValueError(f"{name} tree mismatch: expected {expected_tree}, got {actual_tree}")


def _verify_existing(destination, checkout, base):
    try:
        if (destination / ".git").resolve() != destination / ".git" or not (destination / ".git").is_dir():
            raise ValueError("expected an independent Git checkout")
        _check_source(destination, destination)
        _git(destination, "merge-base", "--is-ancestor", base, "HEAD")
        if _git(destination, "ls-files", "--stage", "-z") != _git(checkout, "ls-files", "--stage", "-z"):
            raise ValueError("the staged tree is different from the locked searoc.8 tree")
        entries = _git(destination, "ls-files", "-v", "-z").split(b"\0")
        if any(entry and not entry.startswith(b"H ") for entry in entries):
            raise ValueError("some tracked files cannot be verified (index flags)")
        _git(destination, "diff", "--no-ext-diff", "--quiet", "--")
        if _git(destination, "ls-files", "--others", "--exclude-standard", "-z"):
            raise ValueError("checkout contains untracked source files")
    except ValueError as exc:
        raise ValueError(f"Existing destination differs from the locked source; kept unchanged: {exc}") from exc


def prepare(root, source=None):
    root = root.resolve()
    destination = root / DESTINATION
    if destination.resolve() != destination:
        raise ValueError("The destination must be at its locked path without redirects")
    existing = os.path.lexists(destination)
    if existing and not (destination / ".git").is_dir():
        raise ValueError(f"Existing destination is not a Git checkout; kept unchanged: {destination}")
    base, stages = _locked_stages(root)
    if source is None:
        source = root / SOURCE
        if existing and not source.exists():
            source = destination
    source = source.resolve()
    _check_source(source, destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".prepare-bridge-", dir=destination.parent) as staging:
        checkout = Path(staging) / "source"
        _replay(source, checkout, base, stages)
        if existing:
            _verify_existing(destination, checkout, base)
        else:
            # Reserve the path exclusively before publishing, even on hosts where
            # renaming a directory would otherwise replace an existing empty one.
            destination.mkdir()
            for entry in checkout.iterdir():
                entry.rename(destination / entry.name)
    return {"status": "VERIFIED" if existing else "PREPARED", "version": VERSION, "base": base,
            "stages": {name: tree for name, _, tree in stages}, "path": DESTINATION.as_posix()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help=f"Existing local Git repository (default: {SOURCE.as_posix()})")
    args = parser.parse_args(argv)
    try:
        result = prepare(ROOT, args.source)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        print(f"prepare_bridge: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
