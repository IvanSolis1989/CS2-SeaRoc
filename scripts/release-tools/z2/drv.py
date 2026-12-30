"""Shared work-order lock and readback helpers for the release entry points."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import bridge_guard  # noqa: E402
import plan_executor as pe  # noqa: E402
import work_order_lock  # noqa: E402


def readings(token):
    bridge = pe._Bridge(bridge_guard.WRITER_ROLE, token, None)
    result = pe._city_readings(bridge)
    labor = bridge.read("/city/labor")
    population = result["population_with_move_in"] or result["population"]
    result["per1000"] = tuple(
        round(result[key] / population * 1000, 1)
        if population and result[key] is not None else None
        for key in ("driving_vehicles", "stopped_vehicles")
    )
    result["labor"] = {key: value for key, value in labor.items() if not isinstance(value, list)}
    result["queues"] = result["queues"][:10]
    return result, bridge


def take(order, *, traffic_test=False):
    record = work_order_lock.acquire(
        save_id=order["save_id"], run_id=order["run_id"], wo_id=order["wo_id"],
        synthetic=order["synthetic"], revision=order["revision"],
        lock_path=bridge_guard.DEFAULT_LOCK_PATH, **({"traffic_test": True} if traffic_test else {}),
    )
    return record["token"]


def drop(token):
    work_order_lock.release(token, lock_path=bridge_guard.DEFAULT_LOCK_PATH)
