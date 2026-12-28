#!/usr/bin/env python3
"""Run the pinned Placemaker generator for offline building studies."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import zlib

VERSION = "2.0.5"
# Published Generator runtime files, excluding docs and game assets. Copy each
# verified byte sequence into a fresh directory to avoid package resolution shadowing.
RUNTIME = {
    "build.js": (13359, "cbc3c736651bcfeba9ceee4f5565f8fd8389c58073600ca7c13d6314f8a05641"),
    "designs.json": (39294, "07ac1e7b8d79c894530d32bef48d54d1b1df8c177c5fbe8c233e08b414a69c9d"),
    "links.js": (7033, "5d41d4263224eb800f88a44b00eaf8261e68c9f11cf1d04b0d120ae52f0b4576"),
    "massing.js": (1985, "e72723a02a5552c23d9fdf66ccd5f16f9b8b64fdbe53c7cfd5f8558c0a0f37ce"),
    "plot.js": (11243, "714ea703b50eebf461f3a515a9026b1dedcb923efd3795afe684642e461d856a"),
    "studio.js": (1099934, "45adff44b4ac07f6d2710cb70802099fb5daa1dd43285e198af6d1cc08ae2ac6"),
    "lib/atlas.js": (21529, "7fb4c078b9d0102c48011d21fc50a43693577d641ae95b590222d8fba3579d92"),
    "lib/mesh.js": (10508, "81104db63f1d5331aad1ec1237aa6c750eea7999888bee5669e45f6764262be9"),
    "lib/package.js": (5096, "09bee719e6a7a8fdbdbb3992cc8b471d7ed2e246d4eb6181e0045253d9f317d6"),
    "lib/render.js": (7076, "6811709055b1640e81fe046796b91c669286ceca5910f273de470be8ec2f3caa"),
    "lowrise/index.js": (98739, "d61e8f061f198286b17e7f51b03c893ae0780067b0e4b53dd4a44a32787ebbc7"),
    "lowrise/parts.js": (23115, "cc116618e3149b7478f6f600eaa7efb0bc468d75d804ef6ab64d992f9ce6003e"),
    "lowrise/site.js": (7635, "3ddd4bf915dae86ad34cfc28dff68ec30bc5a078fe5919629f0869e17b705020"),
    "lowrise/socal.js": (66264, "0259cbc85bc8c33ddd3ae4a8514ee02ca6cd7b96bb23e0b2ec826408dac7ab40"),
}
LOWRISE = {"rowhouse", "house", "smallblock", "shophouse"}
TALL = {"tower", "slab"}
USES = {"residential", "hotel", "mixed", "office", "commercial"}
SIDES = {"street", "corner", "open", "party"}
ROOFS = {"flat", "pitched", "hipped"}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_REQUEST = 8192


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _distinct_object(items):
    result = {}
    for key, item in items:
        if key in result:
            raise ValueError(f"JSON 字段重复：{key}")
        result[key] = item
    return result


def _load_request(path: Path) -> dict:
    with path.open("rb") as file:
        data = file.read(MAX_REQUEST + 1)
    if len(data) > MAX_REQUEST:
        raise ValueError("输入 JSON 大于 8 KiB")
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_distinct_object)


def _fields(value, label, allowed):
    if not isinstance(value, dict):
        raise ValueError(f"{label} 必须为对象")
    if extra := value.keys() - allowed:
        raise ValueError(f"{label} 含未支持字段：{', '.join(sorted(extra))}")


def _number(value, label, low, high, *, integer=False):
    kinds = {int} if integer else {int, float}
    if type(value) not in kinds or not (low <= value <= high):
        raise ValueError(f"{label} 必须在 {low} 至 {high} 之间{'且为整数' if integer else ''}")
    return value


def validate_request(value: dict, catalog: dict) -> dict:
    """Return a fixed request shape with bounded numeric values and published asset styles."""
    _fields(value, "请求", {"plot", "style", "seed", "view"})
    p = value.get("plot")
    _fields(p, "plot", {"form", "width", "depth", "floors", "floorHeight", "sides", "use", "roof"})
    form = p.get("form")
    if not isinstance(form, str) or form not in LOWRISE | TALL:
        raise ValueError("plot.form 只接受建筑 rowhouse、house、smallblock、shophouse、tower、slab")
    tall = form in TALL
    plot = {
        "form": form,
        "width": _number(p.get("width"), "plot.width", 18 if tall else 8, 80),
        "depth": _number(p.get("depth"), "plot.depth", 12 if tall else 8, 72),
        "floors": _number(p.get("floors"), "plot.floors", 1, 32 if tall else 8, integer=True),
    }
    sides = p.get("sides", ["street", "open", "open", "open"])
    if not isinstance(sides, list) or len(sides) != 4 or any(not isinstance(x, str) or x not in SIDES for x in sides):
        raise ValueError("plot.sides 依次为前、右、后、左四项，用 street、corner、open 或 party")
    plot["sides"] = sides
    use = p.get("use", "mixed" if form == "shophouse" else "residential")
    if not isinstance(use, str) or use not in USES:
        raise ValueError("plot.use 未识别")
    plot["use"] = use
    if not tall:
        plot["floorHeight"] = _number(p.get("floorHeight", 3.1), "plot.floorHeight", 2.6, 4.5)
        if "roof" in p:
            roof = p["roof"]
            if not isinstance(roof, str) or roof not in ROOFS:
                raise ValueError("plot.roof 只接受 flat、pitched 或 hipped")
            plot["roof"] = roof
    elif p.keys() & {"floorHeight", "roof"}:
        raise ValueError("高层采用生成器自身楼层与屋顶规则")
    styles = set(catalog["studio"]) if tall else {item["id"] for item in catalog["lowrise"]}
    style = value.get("style", catalog["defaults"][form])
    if not isinstance(style, str) or style not in styles:
        raise ValueError(f"style 不属于 {form} 的随包目录")
    v = value.get("view", {})
    _fields(v, "view", {"width", "height", "azimuth", "elevation", "level"})
    view = {
        "width": _number(v.get("width", 768), "view.width", 128, 1024, integer=True),
        "height": _number(v.get("height", 576), "view.height", 128, 768, integer=True),
        "azimuth": _number(v.get("azimuth", 35), "view.azimuth", -180, 360),
        "elevation": _number(v.get("elevation", 30), "view.elevation", 10, 70),
        "level": _number(v.get("level", 0), "view.level", 0, 2, integer=True),
    }
    return {"plot": plot, "style": style, "seed": _number(value.get("seed", 7), "seed", 0, 2**32 - 1, integer=True),
            "view": view}


def _stage_generator(package: Path, isolated: Path) -> dict:
    generator = package / "Generator"
    for rel, (size, expected) in RUNTIME.items():
        source = generator / rel
        try:
            with source.open("rb") as file:
                data = file.read(size + 1)
        except OSError as exc:
            raise ValueError(f"Placemaker {VERSION} 离线生成器缺少 {rel}") from exc
        if len(data) != size or _digest(data) != expected:
            raise ValueError(f"Placemaker {VERSION} 发布件字节不匹配：{rel}")
        target = isolated / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (isolated / "package.json").write_text('{"type":"commonjs"}', encoding="utf-8")
    return json.loads((isolated / "designs.json").read_bytes())


def _node_executable(package: Path) -> Path:
    candidates = []
    if os.name == "nt":
        if root := os.environ.get("ProgramFiles"):
            candidates.append(Path(root) / "nodejs" / "node.exe")
        search = os.environ.get("PATH", "").split(os.pathsep)
        candidates.extend(Path(x) / "node.exe" for x in search if x and Path(x).is_absolute())
    else:
        candidates.extend(Path(x) / "node" for x in os.defpath.split(os.pathsep))
    for candidate in candidates:
        node = candidate.resolve()
        if node.is_file() and node.parent != Path.cwd() and package not in node.parents:
            return node
    raise ValueError("未找到现有 Node 24 运行时")


def _run_generator(node: Path, isolated: Path, mode: str, request: dict) -> bytes:
    if mode not in {"massing", "preview"}:
        raise ValueError("只允许 massing 和 preview")
    encoded = base64.b64encode(_json_bytes(request)).decode("ascii")
    filtered_env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP") if key in os.environ}
    # No shell, injected NODE_OPTIONS, writes, child runtimes, addons or workers.
    argv = [str(node), "--permission", "--allow-fs-read=" + (isolated / "*").as_posix(),
            "--max-old-space-size=640", str(isolated / "build.js"), "--" + mode, encoded]
    result = subprocess.run(argv, cwd=isolated, env=filtered_env, capture_output=True,
                            timeout=45, check=False, shell=False)
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()[-800:]
        raise ValueError(f"官方 Placemaker {mode} 退出 {result.returncode}：{detail}")
    return result.stdout


def _massing(raw: bytes) -> dict:
    value = json.loads(raw)
    if not isinstance(value, dict) or not isinstance(value.get("boxes"), list) or not 1 <= len(value["boxes"]) <= 32:
        raise ValueError("官方体块结果缺 boxes")
    if type(value.get("ms")) not in {int, float} or not math.isfinite(value["ms"]) or value["ms"] < 0:
        raise ValueError("官方体块结果缺有效 ms")
    for box in value["boxes"]:
        if not isinstance(box, dict):
            raise ValueError("官方体块项结构无效")
        for k in ("x", "z", "w", "d", "h"):
            if type(box.get(k)) not in {int, float} or not math.isfinite(box[k]) or (k in {"w", "d", "h"} and box[k] <= 0):
                raise ValueError(f"官方体块尺寸无效：{k}")
    return value


def _check_png(data: bytes, width: int, height: int) -> None:
    if not data.startswith(PNG_SIGNATURE) or len(data) > 5_000_000:
        raise ValueError("官方预览没有返回合理大小的 PNG")
    start, saw_pixels = len(PNG_SIGNATURE), False
    while start + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, start)
        end = start + 12 + length
        if end > len(data) or zlib.crc32(data[start + 4:end - 4]) != int.from_bytes(data[end - 4:end], "big"):
            raise ValueError("PNG 块缺失或校验失败")
        if start == len(PNG_SIGNATURE):
            if kind != b"IHDR" or length != 13 or struct.unpack_from(">II", data, start + 8) != (width, height):
                raise ValueError("官方预览尺寸与请求不一致")
        if kind == b"IDAT":
            saw_pixels = saw_pixels or length > 0
        if kind == b"IEND" and length == 0 and saw_pixels and end == len(data):
            return
        start = end
    raise ValueError("官方 PNG 缺像素或结束块")


def _sample(form, style, width, depth, floors, seed, sides) -> dict:
    return {"plot": {"form": form, "width": width, "depth": depth, "floors": floors, "sides": sides},
            "style": style, "seed": seed}


DEMO = {
    "west-gate-street": _sample("shophouse", "main-street", 24, 14, 3, 13, ["street", "party", "open", "corner"]),
    "waterfront-block": _sample("smallblock", "brick-block", 40, 21, 4, 23, ["street", "corner", "open", "open"]),
    "east-hill-row": _sample("rowhouse", "nordic", 30, 12, 3, 37, ["street", "open", "open", "party"]),
}


def generate(package: Path, out: Path, requests: dict) -> None:
    package, out = package.resolve(strict=True), out.resolve()
    if package in (out, *out.parents) or out.exists():
        raise ValueError("输出必须是供应商包外的新目录")
    if not requests or any(not isinstance(stem, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", stem)
                           for stem in requests):
        raise ValueError("样片 ID 只接受 ASCII 小写字母、数字和连字符")
    files, samples = {}, []
    with tempfile.TemporaryDirectory(prefix="searoc-placemaker-") as staging:
        isolated = Path(staging)
        catalog = _stage_generator(package, isolated)
        node = _node_executable(package)
        for stem, request in requests.items():
            actual = validate_request(request, catalog)
            json_data = _json_bytes(actual)
            massing_raw = _run_generator(node, isolated, "massing", actual)
            massing = _massing(massing_raw)
            png = _run_generator(node, isolated, "preview", actual)
            _check_png(png, actual["view"]["width"], actual["view"]["height"])
            names = {"request": stem + ".request.json", "massing": stem + ".massing.json", "preview": stem + ".png"}
            files.update({names["request"]: json_data, names["massing"]: massing_raw + b"\n", names["preview"]: png})
            samples.append({"id": stem, "files": names, "style": actual["style"], "form": actual["plot"]["form"],
                            "boxes": len(massing["boxes"]), "preview_px": [actual["view"]["width"], actual["view"]["height"]],
                            "sha256": {kind: _digest(files[name]) for kind, name in names.items()}})
    files["gallery.json"] = _json_bytes({
        "status": "OFFLINE_DESIGN_ONLY", "generator": "Placemaker", "version": VERSION, "samples": samples,
        "coordinate_system": "local metres / Y up / front +Z", "generator_sha256": RUNTIME["build.js"][1],
    })
    out.mkdir(exist_ok=False)
    for name, data in files.items():
        with (out / name).open("xb") as file:
            file.write(data)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--package-root", type=Path, required=True, help="官方解包根，其中含 Generator/")
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--input", type=Path, help="包含 plot/style/seed/view 的本地 JSON")
    selection.add_argument("--demo", action="store_true", help="出三种街区外观示例")
    parser.add_argument("--out", type=Path, required=True, help="供应商包外、尚不存在的结果目录")
    args = parser.parse_args(argv)
    try:
        requests = DEMO if args.demo else {"concept": _load_request(args.input)}
        generate(args.package_root, args.out, requests)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        parser.exit(2, f"next_placemaker: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
