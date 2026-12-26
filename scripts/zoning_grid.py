"""全城分区格的空间索引，供一次核对内逐框查询。"""

import math
from collections import defaultdict
from typing import Any

BIN_M = 64


class Grid:
    """全城分区格按 64 m 一块分好，逐框只看附近的格子。"""

    def __init__(self, data: dict[str, Any], *, validate: bool = False) -> None:
        self.data = data
        if validate:
            cells, names = data.get("cells"), data.get("zones")
            if not isinstance(cells, list) or not isinstance(names, list) or any(not isinstance(name, str) for name in names):
                raise ValueError("格子回执缺少有效的 cells 或 zones 数组")
            count = data.get("count")
            if type(count) is not int or count != len(cells):
                raise ValueError(f"格子总数 {count!r} 与实际返回的 {len(cells)} 格不符")
        self.names = data["zones"]
        self.bins: dict[tuple[int, int], list[Any]] = defaultdict(list)
        for index, cell in enumerate(data["cells"]):
            if validate and not self._valid(cell):
                raise ValueError(f"格子回执的第 {index + 1} 格字段无效")
            self.bins[int(cell[0] // BIN_M), int(cell[1] // BIN_M)].append(cell)

    def _valid(self, cell: Any) -> bool:
        if not isinstance(cell, list) or len(cell) != 4:
            return False
        x, z, zone, occupied = cell
        return (all(type(value) is int or type(value) is float and math.isfinite(value) for value in (x, z))
                and type(zone) is int and -1 <= zone < len(self.names) and type(occupied) in (bool, int) and occupied in (0, 1))

    def around(self, rect: Any) -> dict[str, Any]:
        x0, z0, x1, z1 = rect
        return {"zones": self.names, "cells": [cell for i in range(int(x0 // BIN_M), int(x1 // BIN_M) + 1)
                                               for j in range(int(z0 // BIN_M), int(z1 // BIN_M) + 1) for cell in self.bins.get((i, j), ())]}

    def inside(self, rect: Any) -> list[Any]:
        x0, z0, x1, z1 = rect
        return [cell for cell in self.around(rect)["cells"] if x0 <= cell[0] <= x1 and z0 <= cell[1] <= z1]
