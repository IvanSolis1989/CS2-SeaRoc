#!/usr/bin/env python3
"""Print a candidate experiment profile from one saved native /game/saves inventory."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import PureWindowsPath
import sys
from uuid import UUID

from _common import load_json


CITY_NAME = "特拉普"
ROLES = {
    "formalSaveGuid": f"{CITY_NAME}-正式保留",
    "testSaveGuid": f"{CITY_NAME}-交通测试",
    "recoverySaveGuid": f"{CITY_NAME}-备用恢复",
}


def native_guid(value: object) -> UUID | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    return parsed if parsed.int else None


def make_profile(inventory: object) -> dict:
    if not isinstance(inventory, dict):
        raise ValueError("SAVE_INVENTORY_UNVERIFIED: expected one native save inventory")
    saves = inventory.get("saves")
    count = inventory.get("count")
    hidden = inventory.get("hiddenCount", 0)
    if (not isinstance(saves, list) or type(count) is not int or count != len(saves)
            or type(hidden) is not int or hidden != 0 or inventory.get("slotsOnly") is True
            or not all(isinstance(row, dict) for row in saves)):
        raise ValueError("SAVE_INVENTORY_UNVERIFIED: expected the full, unfiltered native save inventory")

    root = inventory.get("userDataPath")
    windows_path = PureWindowsPath(root) if isinstance(root, str) else None
    if (inventory.get("userDataPathVerified") is not True or windows_path is None
            or not windows_path.is_absolute() or ".." in windows_path.parts):
        raise ValueError("NATIVE_ROOT_UNVERIFIED: game user-data root is missing or unverified")

    # Index the entire inventory, including other names and cloud rows with a native GUID.
    matches = {name: [] for name in ROLES.values()}
    assets = Counter()
    for row in saves:
        name = row.get("name")
        asset = native_guid(row.get("checkpointGuid"))
        if isinstance(name, str) and name in matches:
            matches[name].append((row, asset))
        if asset is not None:
            assets[asset] += 1

    city_session = None
    selected = {}
    for key, name in ROLES.items():
        rows = matches[name]
        if len(rows) != 1:
            reason = "SAVE_ROLE_MISSING" if not rows else "SAVE_ROLE_AMBIGUOUS"
            raise ValueError(f"{reason}: {name}")
        row, asset = rows[0]
        if row.get("local") is not True or row.get("valid") is not True:
            raise ValueError(f"SAVE_ROLE_NOT_LOCAL_VALID: {name}")
        if row.get("autoSave") is not False:
            raise ValueError(f"SAVE_ROLE_MANUAL_SAVE_UNVERIFIED: {name}")
        if asset is None:
            raise ValueError(f"NATIVE_CHECKPOINT_GUID_UNVERIFIED: {name}")
        if assets[asset] != 1:
            raise ValueError(f"SAVE_GUID_AMBIGUOUS: {name}")
        session = native_guid(row.get("sessionGuid"))
        if row.get("cityName") != CITY_NAME or session is None or (city_session is not None and session != city_session):
            raise ValueError(f"SAVE_CITY_UNVERIFIED: {name}")
        city_session = session
        selected[key] = str(asset)

    return {
        "schema": 2,
        "mode": "same_root_three_saves_v1",
        "userDataPath": root,
        "citySessionGuid": str(city_session),
        **selected,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--saves", required=True, help="path to the saved native JSON inventory")
    args = parser.parse_args(argv)
    try:
        profile = make_profile(load_json(args.saves))
    except (OSError, UnicodeError, ValueError) as exc:
        print(json.dumps({"ok": False, "detail": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(profile, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
