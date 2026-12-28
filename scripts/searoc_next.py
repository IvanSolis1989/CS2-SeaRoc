"""Generate the SeaRoc Next offline workbench from local files."""
from __future__ import annotations

import argparse
import base64
from hashlib import sha256
from html import escape
import json
from math import isfinite
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
import time
from urllib.parse import urlsplit

SCRIPTS = Path(__file__).resolve().parent
UI = SCRIPTS / "next_ui"
CATALOG = SCRIPTS.parent / "docs" / "next" / "mod-catalog.json"
MOD_REFRESH_SECONDS = 120
PLACEMAKER_PREVIEWS = {"west-gate-street": "西门沿街体块", "waterfront-block": "临港街坊体块",
                       "east-hill-row": "东山排屋体块"}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_END = b"\x00\x00\x00\x00IEND\xaeB\x60\x82"

SCENES = {"west-gate": "西门停车楼前场", "waterfront": "临港公共水岸", "east-hill": "东山坡地学区"}
VARIANTS = {"formal": "规整轴线", "clustered": "街坊组团", "natural": "自然地景"}
MOD_PROFILES = {"current": "当前配置", "production": "生产", "data": "数据", "art": "美术", "traffic": "交通"}
LANE_USES = {"sidewalk": "步道", "parking": "停车", "general": "车道", "bike": "骑行",
             "transit": "公交", "freight": "货运", "median": "中分带", "tram_shared": "混行轨道"}
DIRECTIONS = {"forward": "→", "backward": "←", "none": ""}
VALUE_LABELS = {"none": "无", "left": "左侧", "right": "右侧", "both": "双侧",
                "asphalt": "沥青", "carry": "设计承载", "from_to": "以道路起点至终点为准",
                "basic": "基础", "decoration": "装饰", "SOURCE_REFERENCE": "来源参考",
                "DECLARED_AXES": "按声明坐标轴", "RECOMMENDATION_ONLY": "建议配置",
                "READ": "已读取", "UNAVAILABLE": "不可用", "partial": "部分", "complete": "完整",
                "UNOBSERVABLE_MANUAL_CHECK": "缺实测，待人工核对", "DESIGN_ONLY": "仅设计",
                "DESIGN_DIFFERS": "读回与设计不符", "DESIGN_MATCH": "设计与读回一致",
                "TOPOLOGY_CHANGED_OR_UNBOUND": "拓扑已改变或未绑定", "CATALOGUE_SUGGESTION": "目录建议",
                "PREFAB_WIDTH_READ": "已读宽度", "geometry": "几何",
                "networks": "路网", "buildings": "建筑", "routes": "路线", "areas": "区域"}
ORIGIN_LABELS = {
    "场景": "概念图纸", "道路": "设计参考", "运营": "用户提供的本地结果",
    "导入": "用户提供的本地结果", "MOD": "资料目录", "组合": "用户提供的本地结果",
    "体块": "Placemaker 离线概念模型",
}
FIELD_LABELS = {
    "name": "名称", "kind": "类型", "type": "类型", "status": "状态", "purpose": "适用场合",
    "width_m": "宽度（米）", "total_width_m": "总宽（米）", "direction": "方向",
    "purpose_cn": "用途", "role": "用途", "x": "X", "z": "Z", "rotation": "朝向",
    "material": "材料", "reason": "依据", "surface": "地表", "feature_count": "要素数",
    "source": "来源", "layer": "图层", "frame": "帧", "revision": "修订",
    "utility": "管线", "utilities": "管线", "dependency": "依赖", "dependencies": "依赖",
    "advisory": "提示", "evidence": "证据", "lanes": "车道", "slots": "断面槽位",
    "sidewalks": "步道", "median": "中分带", "notes": "说明", "native_supported": "原生支持",
    "input_count": "输入条数", "output_count": "输出条数", "rejected_count": "拒绝条数",
    "counts_by_type": "按类型统计", "features": "要素", "unrecognized": "未识别",
    "basic": "基础图层", "decoration": "装饰图层", "suppressed": "保护面排除",
    "code": "事件代码",
    "id": "编号", "serves": "通行组", "green_s": "绿灯（秒）", "clearance_s": "清空（秒）",
    "use": "用途", "files": "文件", "phase_findings": "相位发现", "turn": "转向",
    "walking": "步行", "cycling": "骑行", "parking": "停车", "trees": "行道树",
    "utilities_intent": "管线设计", "zones_off": "关闭路侧划区", "side_reference": "左右参照",
    "native_alternative": "原生备选", "road_builder_matches": "路型对照", "prefab": "预制件",
    "differences": "需区分", "reported_width_m": "原生读回宽度（米）",
    "water": "给水", "sewage": "污水", "electricity": "电力",
    "same_frame_verified": "同帧已核", "geometry_frame": "坐标系", "geometry_axes": "坐标轴",
    "evidence_class": "证据类型", "horizontal_unit": "平面单位", "elevation_unit": "高程单位",
    "registration": "坐标配准", "spatial_sources": "图层来源", "employment": "就业来源", "missing": "缺项",
    "configured_enabled": "配置启用", "cached_packages": "缓存包", "log_reported": "日志见到",
    "local_packages": "本地包", "catalog_candidates": "目录候选", "issues": "问题",
    "owner": "经办", "object": "对象", "completeness": "完整性", "sources": "依据",
}
PLACEMENT_NEXT = {
    "native_candidate": "原生候选", "manual_only": "仅供人工处理", "drawing_only": "仅图纸",
    "visual_only": "仅图纸", "design_only": "仅图纸", "native": "原生候选",
}


def h(value):
    return escape(str(value), quote=True)


def json_object(path):
    with path.open(encoding="utf-8-sig") as file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} 需要 JSON 对象")
    return data


def object_rows(data, key, name):
    rows = data.get(key)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"{name} 中的 {key} 需要对象数组")
    return rows


def catalog_rows(path):
    with path.open(encoding="utf-8-sig") as file:
        rows = json.load(file)
    return object_rows({"mods": rows} if isinstance(rows, list) else rows, "mods", path.name)


def load_scenes(root):
    result = {}
    for scene in SCENES:
        variants = {}
        for variant in VARIANTS:
            stem = root / f"{scene}-{variant}"
            json_path = stem.with_suffix(".json")
            svg_path = stem.with_suffix(".svg")
            if not (json_path.exists() or svg_path.exists()):
                continue
            data = json_object(json_path)
            if data.get("scene") != scene or data.get("variant") != variant:
                raise ValueError(f"{json_path.name} 的场景或方案编号与文件名不符")
            object_rows(data, "placements", json_path.name)
            data["image"] = base64.b64encode(svg_path.read_bytes()).decode("ascii")
            variants[variant] = data
        if variants:
            result[scene] = variants
    if not result:
        raise ValueError("场景目录中没有可识别的 JSON 与 SVG 图纸组合")
    return result


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def call_module(module, *arguments, capture=False):
    return subprocess.run([sys.executable, "-X", "utf8", str(SCRIPTS / module),
                           *map(str, arguments)], cwd=SCRIPTS.parent, check=True,
                          capture_output=capture, encoding="utf-8")


def run_demo(out, catalog):
    samples = out / "sample-inputs"
    samples.mkdir(parents=True, exist_ok=True)
    write_json(samples / "audit_summary_demo.json", {
        "save_id": "searoc-next-demo", "run_id": "demo-001", "synthetic": True, "revision": 1,
        "identity_ok": True, "pipeline_ok": True, "coverage_complete": True, "sample_or_full": "full",
        "clock": {"load": ["demo-load", 1], "frame": 1000}, "population": 8200,
        "traffic_readings": {"deadlocks": 0, "bottlenecks": 2, "low_flow_queues": 1},
        "steps": {"city_systems": {"health_findings": {"critical": [
            {"code": "DEATHCARE_BACKLOG", "title": "殡葬任务积压（示例）",
             "detail": "西部代表点的处置量和实际派车时间待核。"}
        ]}}},
    })
    features = [
        ("Road_demo.geojson", "DEMO-R1", "西门原街道", "LineString", [[0, 0], [180, 0]]),
        ("Building_demo.geojson", "DEMO-B1", "停车楼轮廓", "Polygon",
         [[[48, 20], [100, 20], [100, 68], [48, 68], [48, 20]]]),
        ("Route_demo.geojson", "DEMO-P1", "前场步行连线", "LineString", [[50, 0], [62, 20]]),
    ]
    carto_args = []
    for name, key, label, geometry, coordinates in features:
        path = samples / name
        write_json(path, {
            "type": "FeatureCollection",
            "features": [{"type": "Feature", "id": key, "properties": {"name": label},
                          "geometry": {"type": geometry, "coordinates": coordinates}}],
        })
        carto_args.extend(("--carto", path))
    write_json(samples / "registration.json", {"mode": "game_local", "source_vertical_axis": "game_z"})
    with TemporaryDirectory(prefix="searoc-next-") as temporary:
        stage = Path(temporary)
        call_module("next_scene.py", "--demo", "--out", stage / "scenes")
        call_module("next_streets.py", "--demo", "--out", stage / "streets.json")
        call_module("next_import.py", *carto_args,
                    "--registration", samples / "registration.json", "--output", stage / "import-demo.json")
        result = call_module("next_ops.py", "--audit-dir", samples, "--orders-dir", stage / "no-orders",
                             "--approval-dir", stage / "no-approvals", "--decisions", stage / "no-decisions",
                             capture=True)
        ops = json.loads(result.stdout)
        write_json(out / "ops-demo.json", ops)
        shutil.copytree(stage / "scenes", out / "scenes", dirs_exist_ok=True)
        for name in ("streets.json", "import-demo.json"):
            shutil.copyfile(stage / name, out / name)
    write_json(out / "mod-catalog.json", catalog)
    return ops, json_object(out / "import-demo.json")

def display(value):
    if value is None:
        return "未提供"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, dict):
        return " · ".join(f"{FIELD_LABELS.get(key, key)} {display(val)}" for key, val in value.items())
    if isinstance(value, list):
        return " / ".join(display(item) for item in value)
    if isinstance(value, str):
        return VALUE_LABELS.get(value, value)
    return str(value)


def key_values(data):
    return "".join(
        f'<div><dt>{h(FIELD_LABELS.get(key, key))}</dt><dd>{h(display(value))}</dd></div>'
        for key, value in data.items()
    )


def empty(message):
    return f'<div class="empty">{h(message)}</div>'


def button(label, attr, value, pressed=False):
    return f'<button type="button" {attr}="{h(value)}" aria-pressed="{str(pressed).lower()}">{h(label)}</button>'


def gallery_bytes(root, name, limit):
    path = root / name
    if path.resolve() != path:
        raise ValueError(f"Placemaker 文件不能是链接：{name}")
    with path.open("rb") as file:
        data = file.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Placemaker 文件超过大小限制：{name}")
    return data


def load_gallery(root):
    root = root.resolve()
    manifest = json.loads(gallery_bytes(root, "gallery.json", 64 * 1024).decode("utf-8-sig"))
    if (not isinstance(manifest, dict) or manifest.get("generator") != "Placemaker"
            or manifest.get("status") != "OFFLINE_DESIGN_ONLY"):
        raise ValueError("gallery.json 需要 Placemaker 离线概念图库")
    samples = object_rows(manifest, "samples", "gallery.json")
    if len(samples) != len(PLACEMAKER_PREVIEWS):
        raise ValueError("gallery.json 需要西门、临港和东山三组概念图")
    gallery = {}
    for sample in samples:
        key = sample.get("id")
        if not isinstance(key, str) or key not in PLACEMAKER_PREVIEWS or key in gallery:
            raise ValueError("gallery.json 的概念图编号不符或重复")
        files, digests = sample.get("files"), sample.get("sha256")
        expected = key + ".png"
        if not isinstance(files, dict) or files.get("preview") != expected or not isinstance(digests, dict):
            raise ValueError(f"gallery.json 的预览文件或哈希缺失：{key}")
        raw = gallery_bytes(root, expected, 4 * 1024 * 1024)
        if (len(raw) < 45 or not raw.startswith(PNG_SIGNATURE + b"\x00\x00\x00\rIHDR")
                or not raw.endswith(PNG_END) or sha256(raw).hexdigest() != digests.get("preview")):
            raise ValueError(f"Placemaker 预览不是匹配哈希的 PNG：{expected}")
        size = [int.from_bytes(raw[start:start + 4], "big") for start in (16, 20)]
        if any(not 0 < dimension <= 2048 for dimension in size) or sample.get("preview_px") != size:
            raise ValueError(f"Placemaker 图像尺寸与清单不符或超限：{expected}")
        gallery[key] = {"image": base64.b64encode(raw).decode("ascii"), "size": size,
                        "form": sample.get("form"), "style": sample.get("style"), "boxes": sample.get("boxes")}
    return gallery


def massing_gallery(gallery):
    if not gallery:
        return ""
    cards = []
    for key, title in PLACEMAKER_PREVIEWS.items():
        sample = gallery[key]
        width, height = sample["size"]
        caption = h(display({name: sample[value] for name, value in
                             (("体块", "boxes"), ("形式", "form"), ("风格", "style")) if sample[value] is not None}))
        cards.append(f'<figure class="drawing massing-card"><img src="data:image/png;base64,{sample["image"]}"'
                     f' width="{width}" height="{height}" alt="{title} · Placemaker 概念模型">'
                     f'<figcaption><h3>{title}</h3><p class="muted">{caption}</p></figcaption></figure>')
    return ('<div class="massing-set"><h3>Placemaker 概念体块</h3>'
            '<p class="muted">离线生成的设计模型，不代表实机现状。</p>'
            f'<div class="card-grid">{"".join(cards)}</div></div>')


def scene_card(data, variant, active):
    summary = data.get("placement_summary")
    metrics = (summary if isinstance(summary, dict) else
               {"点位": len(data["placements"]), "点位说明": summary} if summary is not None else
               {"点位": len(data["placements"])})
    metrics = {PLACEMENT_NEXT.get(key, key): val for key, val in metrics.items()}
    titles = ("编号", "点位", "图层", "交付层级", "沿街里程（米）", "离街偏移（米）")
    table = ''.join(f'<th scope="col">{h(title)}</th>' for title in titles)
    entries = []
    for point in data["placements"]:
        relative = point.get("relative")
        relative = relative if isinstance(relative, dict) else {}
        columns = (point.get("id"), point.get("label", point.get("name")),
                   point.get("layer", point.get("kind")), point.get("tier", point.get("status")),
                   relative.get("chainage_m"), relative.get("setback_m"))
        entries.append('<tr>' + ''.join(f'<td>{h(display(value))}</td>' for value in columns) + '</tr>')
    rows = "".join(entries)
    details = (
        f'<details><summary>点位明细 · {len(entries)} 项</summary>'
        f'<div class="table-wrap"><table><thead><tr>{table}</tr></thead><tbody>{rows}</tbody></table></div>'
        '</details>' if entries else ''
    )
    title = data.get("title") or VARIANTS[variant]
    visibility = "" if active else " hidden"
    return f"""
<figure class="drawing" data-variant="{variant}"{visibility}>
  <div class="drawing-canvas" tabindex="0" aria-label="{h(title)}，可滚动查看放大图">
    <img alt="{h(title)}" width="1080" height="720" draggable="false" src="data:image/svg+xml;base64,{data['image']}">
  </div>
  <figcaption><div class="caption-label">{h(data.get("variant_label", VARIANTS[variant]))}</div><h3>{h(title)}</h3>
    <dl class="metrics">{key_values(metrics)}</dl>{details}
  </figcaption>
</figure>"""


def scene_gallery(scenes):
    if not scenes:
        return empty("未载入场景。使用 --scenes 指定图纸目录。")
    region_buttons = "".join(button(SCENES[scene], 'data-choose-scene', scene, index == 0)
                             for index, scene in enumerate(scenes))
    panels = []
    for scene_index, (scene, variants) in enumerate(scenes.items()):
        choices = ''.join(button(VARIANTS[variant], 'data-choose-variant', variant, index == 0)
                          for index, variant in enumerate(variants))
        figures = ''.join(scene_card(data, variant, index == 0)
                          for index, (variant, data) in enumerate(variants.items()))
        visibility = "" if scene_index == 0 else " hidden"
        panels.append(f"""
<div class="scene-panel" data-scene="{scene}"{visibility}>
  <div class="sheet-toolbar">
    <div class="segmented" role="group" aria-label="方案">{choices}</div>
    <div class="view-settings">
      <button type="button" data-compare aria-pressed="false" {'disabled' if len(variants) < 2 else ''}>并排对比</button>
      <div class="zoom" role="group" aria-label="图纸缩放">
        <button type="button" data-zoom="-1" aria-label="缩小图纸">−</button>
        <button type="button" data-zoom="0" aria-label="重置图纸缩放">100%</button>
        <button type="button" data-zoom="1" aria-label="放大图纸">+</button>
      </div>
    </div>
  </div>
  <div class="drawing-grid">{figures}</div>
</div>""")
    return f'<div class="region-tabs" role="group" aria-label="街区">{region_buttons}</div>{"".join(panels)}'


def lane_diagram(slots):
    if not isinstance(slots, list):
        return ""
    pieces = []
    for slot in slots:
        if not isinstance(slot, dict):
            return ""
        kind, direction, width = slot.get("use"), slot.get("direction"), slot.get("width_m")
        if type(width) not in (int, float) or not 0 < width <= 1000 or not isfinite(width):
            return ""
        kind = str(kind)
        label = LANE_USES.get(kind, display(kind))
        tone = kind if kind in LANE_USES else "other"
        arrow = DIRECTIONS.get(str(direction), "")
        pieces.append(f'<div class="lane lane-{tone}" style="flex-grow:{width}" title="{h(label)} {width:g} 米">'
                      f'<b>{h(arrow or label)}</b><span>{width:g}m</span></div>')
    return f'<div class="cross-section" aria-label="从左到右的断面槽位">{"".join(pieces)}</div>' if pieces else ""


def junction_card(data):
    junction = data.get("junction_design")
    if not isinstance(junction, dict) or not junction:
        return ""
    readback = junction.get("readback")
    status = readback.get("status") if isinstance(readback, dict) else None
    fields = (
        ("车辆轨迹", junction.get("traffic_lane_intent")),
        ("过街轨迹", junction.get("pedestrian_intent")),
        ("信号相位", junction.get("tle_phase_intent")),
        ("相位发现", junction.get("phase_findings")),
        ("遗漏通行组", junction.get("unserved_movements")),
    )
    metrics = {label: len(rows) for label, rows in fields if isinstance(rows, list)}
    metrics["读回状态"] = status
    phases = junction.get("tle_phase_intent")
    rows = []
    for phase in phases if isinstance(phases, list) else []:
        if isinstance(phase, dict):
            cells = ''.join(f'<td>{h(display(phase.get(key)))}</td>' for key in ("id", "serves", "green_s", "clearance_s"))
            rows.append(f"<tr>{cells}</tr>")
    table = (f'<div class="table-wrap"><table><thead><tr><th scope="col">相位</th>'
             f'<th scope="col">通行组</th><th scope="col">绿灯（秒）</th><th scope="col">清空（秒）</th>'
             f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div>') if rows else ""
    return f'<details class="mod-report road-junction"><summary>路口车道与信号配合</summary><dl class="metrics">{key_values(metrics)}</dl>{table}</details>'


def street_cards(data):
    if data is None:
        return empty("未载入道路路谱。使用 --streets 指定结果文件。")
    profiles = object_rows(data, "profiles", "--streets")
    if not profiles:
        return empty("道路路谱没有断面记录。") + junction_card(data)
    cards = []
    for profile in profiles:
        name = profile.get("name") or "未命名断面"
        chart = lane_diagram(profile.get("slots_left_to_right"))
        fields = {key: value for key, value in profile.items()
                  if key not in {"id", "name", "slots_left_to_right", "road_builder_matches"}}
        matches = profile.get("road_builder_matches")
        compare = ""
        if isinstance(matches, list) and matches:
            options = []
            for match in matches:
                if isinstance(match, dict):
                    cols = {key: match[key] for key in ("status", "differences") if key in match}
                    options.append(f"<dt>{h(match.get('name') or match.get('id') or '未命名')}</dt><dd>{h(display(cols))}</dd>")
            if options:
                compare = f'<details><summary>Road Builder 路型对照</summary><dl>{"".join(options)}</dl></details>'
        cards.append(f'<article class="card street-card"><h3>{h(name)}</h3>{chart}<dl>{key_values(fields)}</dl>{compare}</article>')
    local = ""
    if "road_builder_found" in data:
        if data["road_builder_found"]:
            counts = {key: len(data.get(name, [])) for key, name in
                      (("已读道路配置", "road_builder_catalogue"), ("排除的非道路配置", "excluded_configs"),
                       ("未能解析", "road_builder_errors"))}
            local = f'<dl class="metrics import-summary">{key_values(counts)}</dl>'
        else:
            local = empty("未找到本机 Road Builder 配置。下列为参考断面。")
    return local + f'<div class="card-grid">{"".join(cards)}</div>' + junction_card(data)

def is_recovered(event):
    return (str(event.get("status", "")).casefold() in {"resolved", "recovered"}
            or str(event.get("change", "")).casefold() == "recovered")


def unbound_evidence(data):
    rows = data.get("unbound_details")
    if not isinstance(rows, list) or not rows:
        return ""
    labels = {"DETAIL_FRAME_MISSING": "详情欠缺采样帧", "DETAIL_NEWER_THAN_SUMMARY": "详情晚于摘要",
              "REVISION_OR_RUN_MISMATCH": "修订或运行不符", "LOAD_MISMATCH": "载入不符",
              "FRAME_MISMATCH": "采样帧不符"}
    items = []
    for row in rows:
        if isinstance(row, dict):
            source = Path(str(row.get("source") or "未注明来源")).name
            status = str(row.get("binding_status") or "未注明原因")
            count = display(row.get("listed_count"))
            items.append(f'<div><dt>{h(source)}</dt><dd>{h(labels.get(status, status))} · {h(count)} 条</dd></div>')
    return f'<details><summary>专科详情待绑定清单</summary><dl>{"".join(items)}</dl></details>' if items else ""


def ops_cards(data):
    if data is None:
        return empty("未载入运营结果。使用 --ops 指定结果文件。")
    events = object_rows(data, "events", "--ops")
    cards = []
    for event in events:
        recovered = is_recovered(event)
        severity = str(event.get("severity") or "未标级")
        tone, label = {
            "attention": ("amber", "关注"), "high": ("red", "高"), "critical": ("red", "紧急"),
            "warning": ("amber", "警示"), "warn": ("amber", "警示"), "info": ("green", "信息"),
            "urgent": ("red", "紧急"),
            "watch": ("green", "观察"), "low": ("green", "低"), "medium": ("amber", "中"),
        }.get(severity.lower(), ("neutral", severity))
        if recovered:
            tone, label = "green", "已恢复"
        elif event.get("status") == "diagnostic":
            tone, label = "neutral", "待核证据"
        title = event.get("title") or event.get("kind") or "未命名事件"
        if title == "DEATHCARE_BACKLOG":
            title = "殡葬任务积压"
        detail = event.get("detail") or event.get("evidence") or "本条未附细节。"
        action = None if recovered else event.get("action") or event.get("next_action")
        follow_up = f'<div class="event-action"><b>建议行动</b><p>{h(display(action))}</p></div>' if action else ""
        meta = {key: event[key] for key in ("object", "owner", "completeness", "code") if key in event}
        supporting = f'<details><summary>事件依据</summary><dl>{key_values(meta)}</dl></details>' if meta else ""
        evidence = unbound_evidence(data) if event.get("status") == "diagnostic" else ""
        cards.append(f'<article class="card event {tone}"><span class="signal">{h(label)}</span>'
                     f'<h3>{h(title)}</h3><p>{h(display(detail))}</p>{follow_up}{supporting}{evidence}</article>')
    errors = data.get("input_errors")
    diagnostics = ""
    if isinstance(errors, dict) and errors:
        rows = {Path(name).name: reason for name, reason in errors.items()}
        diagnostics = f'<details class="mod-report"><summary>{len(errors)} 项来源未能读入</summary><dl>{key_values(rows)}</dl></details>'
    return diagnostics + (f'<div class="card-grid">{"".join(cards)}</div>' if cards else empty("本次运营结果没有事件。"))

def import_report(data):
    if data is None:
        return empty("未载入导入结果。使用 --import-result 指定结果文件。")
    summary = data.get("summary")
    if not isinstance(summary, dict):
        raise ValueError("--import-result 中的 summary 需要 JSON 对象")
    features = object_rows(data, "features", "--import-result")
    rows = []
    for feature in features[:24]:
        geometry = feature.get("geometry")
        properties = feature.get("properties")
        props = properties if isinstance(properties, dict) else {}
        columns = (
            feature.get("id", props.get("id")),
            feature.get("name", props.get("name")),
            feature.get("kind", feature.get("layer", props.get("layer", props.get("kind")))),
            geometry.get("type") if isinstance(geometry, dict) else feature.get("geometry_type"),
        )
        rows.append('<tr>' + ''.join(f'<td>{h(display(value))}</td>' for value in columns) + '</tr>')
    note = f'<p class="muted">共 {len(features)} 条要素，预览前 {len(rows)} 条。完整要素见输入 JSON。</p>'
    if not rows:
        return f'<dl class="metrics import-summary">{key_values(summary)}</dl>{empty("本次导入结果没有要素。")}'
    return f"""<dl class="metrics import-summary">{key_values(summary)}</dl>{note}
      <div class="table-wrap"><table><thead><tr><th scope="col">编号</th><th scope="col">名称</th>
      <th scope="col">图层或类型</th><th scope="col">几何</th></tr></thead>
      <tbody>{"".join(rows)}</tbody></table></div>"""


def source_link(value, label):
    if not isinstance(value, str) or any(ord(char) <= 32 for char in value):
        return ""
    try:
        parsed = urlsplit(value)
        valid = parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username
    except ValueError:
        return ""
    if not valid:
        return ""
    return f'<a href="{h(value)}" target="_blank" rel="noopener noreferrer">{h(label)} ↗</a>'


def mod_catalog(rows):
    if not rows:
        return empty("此目录没有 MOD 条目。")
    filters = []
    for key, label in (("domain", "专业域"), ("priority", "优先级")):
        values = sorted({str(row[key]) for row in rows if row.get(key)})
        options = ''.join(f'<option value="{h(value)}">{h(value)}</option>' for value in values)
        filters.append(f'<label>{label}<select data-mod-filter="{key}"><option value="">全部</option>{options}</select></label>')
    cards = []
    for row in rows:
        domain, priority = row.get("domain", ""), row.get("priority", "")
        mode = f" · {row['mode']}" if row.get("mode") else ""
        links = source_link(row.get("url"), "原始资料") + source_link(row.get("more"), "技术依据")
        cards.append(f"""<article class="card mod-card" data-mod data-domain="{h(domain)}" data-priority="{h(priority)}">
        <div class="caption-label">{h(priority)} · {h(domain)}{h(mode)}</div>
        <h3>{h(row.get('name', '未命名'))}</h3>
        <p class="muted mod-version">{h(row.get('version', ''))}</p>
        <p>{h(row.get('use', ''))}</p><p class="mod-risk">{h(row.get('risk', ''))}</p>
        <div class="links">{links}</div></article>""")
    return f"""<div class="filterbar">{"".join(filters)}
      <label class="search">查找 MOD<input type="search" data-mod-search placeholder="名称、用途或关键词"></label>
      <button type="button" data-mod-reset>清除筛选</button>
      <output data-mod-count aria-live="polite">{len(rows)} / {len(rows)} 项</output></div>
      <div class="card-grid mods">{"".join(cards)}</div>"""


def mod_combinations(data):
    if data is None:
        return ""
    if data.get("kind") != "searoc_next_mod_inventory" or data.get("schema_version") != 1:
        raise ValueError("--mods 需要 next_mods.py inventory 生成的第 1 版清单")
    mods = object_rows(data, "mods", "--mods")
    summary, profiles, playset = (data.get(key) for key in ("summary", "profiles", "playset"))
    if not all(isinstance(value, dict) for value in (summary, profiles, playset)):
        raise ValueError("--mods 缺少 summary、profiles 或 playset 结果")
    names = {row["key"]: row.get("name") or row["key"] for row in mods if isinstance(row.get("key"), str)}
    cards = []
    for key, label in MOD_PROFILES.items():
        profile = profiles.get(key)
        if not isinstance(profile, dict) or not isinstance(profile.get("mods"), list):
            continue
        chips = ''.join(f'<li>{h(names.get(mod_id, mod_id))}</li>' for mod_id in profile["mods"]
                        if isinstance(mod_id, str))
        note = h(display(profile.get("status")))
        detail = (f'<ul class="mod-pills">{chips}</ul>' if chips else '<p class="muted">无关联项</p>')
        if profile.get("select_at_most_one_signal_alternative") is True:
            detail += '<p class="muted">信号方案互斥，只择一套。</p>'
        cards.append(f'<article class="card"><div class="caption-label">{note}</div><h3>{label}</h3>{detail}</article>')
    title = h(playset.get("name") or "未提供名称")
    return f"""<details class="mod-report" open><summary>本地 MOD 组合 · {title}</summary>
      <dl class="metrics">{key_values(summary)}</dl><div class="mod-profiles">{"".join(cards)}</div></details>"""

def section(name, title, description, body):
    return f"""<section id="{name}" class="work-section" aria-labelledby="{name}-title">
      <div class="section-title"><h2 id="{name}-title">{title}</h2><p>{description}</p></div>{body}</section>"""


def build_page(scenes, streets, ops, imported, catalog, mods, sources, *, demo, local=False, gallery=None):
    scene_count = sum(len(variants) for variants in scenes.values())
    road_count = len(streets["profiles"]) if streets is not None else None
    event_count = len(ops["events"]) if ops is not None else None
    labels = (("设计图纸", scene_count if scenes else None, "studio"),
              ("道路断面", road_count, "streets"), ("运营事件", event_count, "ops"),
              ("MOD 目录", len(catalog), "catalog"))
    nav = (
        ("studio", "图纸中心"), ("streets", "道路路谱"), ("ops", "运营事件"),
        ("catalog", "MOD 目录"), ("imports", "数据导入"), ("sources", "本页数据"),
    )
    nav_html = "".join(f'<a href="#{target}">{label}</a>' for target, label in nav)
    overview = "".join(f'<a href="#{target}"><span>{label}</span><strong>{value if value is not None else "—"}</strong></a>'
                       for label, value, target in labels)
    origins = {f"{key} · {'演示' if demo and key != 'MOD' else '来源'}": f"{value} · {('演示示例' if key in {'运营', '导入'} else ORIGIN_LABELS[key]) if demo else ORIGIN_LABELS[key]}"
               for key, value in sources.items()}
    status = "演示工作台" if demo else "本机工作台" if local else "本地文件工作台"
    notice = ("街景、路谱、运营和导入使用演示样本。MOD 资料可点链接查阅。"
              if demo else "结果来自所选本地文件。各文件的观察时间和观测口径见原结果。")
    sections = (
        section("studio", "图纸中心", "切换街区，比较方案或放大同尺图纸。", scene_gallery(scenes) + massing_gallery(gallery)),
        section("streets", "道路路谱", "查看断面、通行组织和设计依赖。", street_cards(streets)),
        section("ops", "运营事件", "把观察事实和建议行动留在同一张卡上。", ops_cards(ops)),
        section("catalog", "MOD 目录", "按专业域和优先级查看资料、适用范围和风险。", mod_combinations(mods) + mod_catalog(catalog)),
        section("imports", "数据导入", "查看离线导入的摘要和代表要素。", import_report(imported)),
        section("sources", "本页数据", "本工作台只读展示本地成果。", f'<dl class="origins">{key_values(origins)}</dl>'),
    )
    css = (UI / "style.css").read_text(encoding="utf-8-sig")
    js = (UI / "workbench.js").read_text(encoding="utf-8-sig")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
  <meta name="color-scheme" content="light">
  <title>SeaRoc Next · 城市工作台</title>
  <style>{css}</style>
</head>
<body>
<a class="skip" href="#studio">跳到图纸中心</a>
<header class="masthead">
  <div class="mast-inner">
    <a class="brand" href="#"><span class="mark" aria-hidden="true"><i></i><i></i><i></i></span>SeaRoc Next</a>
    <div class="session"><span class="session-dot"></span>{status} <span aria-hidden="true">/</span> 离线</div>
  </div>
</header>
<div class="hero">
  <div class="hero-inner"><div><h1>城市工作台</h1><p>{notice}</p></div><div class="overview">{overview}</div></div>
</div>
<nav aria-label="工作区"><div>{nav_html}</div></nav>
<main id="content">{"".join(sections)}</main>
<footer class="page-footer"><span>SeaRoc Next</span><a href="#content">返回工作区 ↑</a></footer>
<script>{js}</script>
</body>
</html>"""


def file_stamp(path):
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def signatures(paths):
    return tuple((path, file_stamp(path)) for path in sorted(set(paths)))


def write_page(path, html):
    """Replace only a complete page in the requested output directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    content = html.encode("utf-8")
    if path.exists() and path.read_bytes() == content:
        return False
    staged = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".searoc-next-", suffix=".tmp", delete=False) as stream:
            staged = Path(stream.name)
            stream.write(content)
        staged.replace(path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    return True


class LocalWorkbench:
    """Reuse producers for the local dashboard and keep publication state in memory."""

    def __init__(self, args):
        from next_mods import DEFAULT_USER_DIR
        from next_ops import Feed
        self.args = args
        self.out = args.out.resolve() / "index.html"
        self.user = (args.user_dir or DEFAULT_USER_DIR).resolve()
        root = args.logs_dir.resolve()
        self.road_path = (args.road_builder or self.user / "ModsData" / "RoadBuilder").resolve()
        self.feed = Feed(argparse.Namespace(audit_dir=root / "snapshot", approval_dir=root / "plans",
                                            orders_dir=root / "work-orders", decisions=root / "pending-decisions.json"))
        self.order_events = {}
        self.unbound_notice = None
        self.recovered = {}
        self.cache = {}
        self.dirty = False
        self.mods_catalog_stamp = None
        self.last_mod_probe = -float("inf")

    def input_ops(self):
        source = self.feed.options
        return signatures([*source.audit_dir.glob("audit_summary*.json"),
                           *source.approval_dir.glob("*.approval.json"),
                           *source.orders_dir.glob("*.json"), source.decisions])

    def read_ops(self):
        # The feed reports audit changes and new receipt events. The page keeps
        # the current audit cards and current receipt alerts across unrelated writes.
        from next_ops import SEVERITIES
        payload = self.feed.poll(watch=True)
        active_orders = self.feed.order_signals
        for event in payload["events"]:
            if event.get("status") == "diagnostic" and tuple(event["scope"]) == ("diagnostic", "unbound_details"):
                self.unbound_notice = event
                continue
            key = tuple(event["scope"]), event["code"], event["object"]
            if key in active_orders:
                self.order_events[key] = event
            if is_recovered(event):
                self.recovered[key] = event
            else:
                self.recovered.pop(key, None)
        while len(self.recovered) > 8:
            del self.recovered[next(iter(self.recovered))]
        self.order_events = {key: value for key, value in self.order_events.items() if key in active_orders}
        payload["events"] = sorted([*self.feed.active.values(), *self.order_events.values()],
                                   key=lambda event: (-SEVERITIES[event["severity"]], event["object"], event["code"]))
        payload["events"].extend(reversed(self.recovered.values()))
        if not payload.get("unbound_details"):
            self.unbound_notice = None
        if self.unbound_notice is not None:
            payload["events"].append(self.unbound_notice)
        return payload

    def mod_stamps(self):
        from next_mods import ARTIFACTS, LOG_FILES, METADATA_SOURCES, PACKAGE_DIRS, PLAYSET, allowed_path
        paths = [self.args.mod_catalog, *(self.user / name for name in (PLAYSET, *METADATA_SOURCES, *LOG_FILES))]
        for relative in (*PACKAGE_DIRS, "Mods"):
            base = self.user / relative
            if not allowed_path(self.user, base):
                continue
            paths.append(base)
            for directory, children, files in os.walk(base):
                folder = Path(directory)
                children[:] = [name for name in children
                               if not name.startswith(".") and allowed_path(self.user, folder / name)]
                paths.extend(folder / name for name in files
                             if Path(name).suffix.casefold() in ARTIFACTS
                             and allowed_path(self.user, folder / name))
        return signatures(paths)

    def read_mods(self):
        from next_mods import inventory
        return inventory(self.user, self.args.mod_catalog)

    def road_stamps(self):
        return signatures([self.road_path, *self.road_path.glob("*.json")])

    def read_roads(self):
        from next_streets import PROFILES, catalogue, read_catalogue
        present = self.road_path.exists()
        configs, errors, excluded = read_catalogue(self.road_path) if present else ([], [], [])
        return {"profiles": catalogue(PROFILES, configs, {}), "road_builder_catalogue": configs,
                "road_builder_errors": errors, "excluded_configs": excluded, "road_builder_found": present}

    def refresh(self, key, stamp, reader):
        old = self.cache.get(key)
        if old is None or old[0] != stamp:
            self.cache[key] = stamp, reader()
            self.dirty = True

    def update(self, now):
        catalog_stamp = file_stamp(self.args.mod_catalog)
        self.refresh("catalog", catalog_stamp, lambda: catalog_rows(self.args.mod_catalog))
        if self.mods_catalog_stamp != catalog_stamp or now - self.last_mod_probe >= MOD_REFRESH_SECONDS:
            self.refresh("mods", self.mod_stamps(), self.read_mods)
            self.last_mod_probe, self.mods_catalog_stamp = now, catalog_stamp
        self.refresh("ops", self.input_ops(), self.read_ops)
        self.refresh("streets", self.road_stamps(), self.read_roads)
        scenes, imported = self.args.scenes, self.args.import_result
        sources = {"MOD": self.args.mod_catalog.name, "组合": "本机 MOD 配置、缓存和日志",
                   "运营": "现有审计摘要、工单和待拍板记录", "道路": "已保存的 Road Builder 配置"}
        if scenes:
            sources["场景"] = scenes.name
            patterns = [scenes / f"{scene}-{variant}.{extension}"
                        for scene in SCENES for variant in VARIANTS for extension in ("json", "svg")]
            self.refresh("scenes", signatures(patterns), lambda: load_scenes(scenes))
        if self.args.gallery:
            root = self.args.gallery
            sources["体块"] = root.name
            previews = [root / f"{key}.png" for key in PLACEMAKER_PREVIEWS]
            self.refresh("gallery", signatures([root / "gallery.json", *previews]), lambda: load_gallery(root))
        if imported:
            sources["导入"] = imported.name
            self.refresh("import", file_stamp(imported), lambda: json_object(imported))
        self.refresh("ui", signatures([UI / "style.css", UI / "workbench.js"]), lambda: None)
        if not self.dirty and self.out.exists():
            return False
        data = {key: self.cache.get(key, (None, None))[1]
                for key in ("scenes", "streets", "ops", "import", "catalog", "mods", "gallery")}
        html = build_page(data["scenes"] or {}, data["streets"], data["ops"], data["import"],
                          data["catalog"], data["mods"], sources, demo=False, local=True, gallery=data["gallery"])
        published = write_page(self.out, html)
        self.dirty = False
        return published

    def run(self):
        self.update(time.monotonic())
        print(self.out, flush=True)
        if not self.args.watch:
            return 0
        last_error = None
        try:
            while True:
                time.sleep(self.args.interval)
                try:
                    if self.update(time.monotonic()):
                        print(f"已更新 {self.out}", flush=True)
                    last_error = None
                except (ValueError, OSError) as exc:
                    message = str(exc)
                    if message != last_error:
                        print(f"本次更新失败，保留上一次页面：{message}", file=sys.stderr, flush=True)
                    last_error = message
        except KeyboardInterrupt:
            return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="生成 SeaRoc Next 单文件离线城市工作台")
    parser.add_argument("--out", type=Path, required=True, metavar="DIR", help="输出目录，生成 index.html")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="生成三街区九图、路谱、运营和导入演示")
    mode.add_argument("--local", action="store_true", help="汇总本机已存审计、MOD 与 Road Builder 配置")
    parser.add_argument("--watch", action="store_true", help="配合 --local 按本地文件变化更新页面")
    parser.add_argument("--interval", type=float, metavar="SECONDS", help="运营和路谱的轮询间隔，默认 5 秒")
    parser.add_argument("--logs-dir", type=Path, metavar="DIR", help="覆盖本机日志根目录，仅 --local")
    parser.add_argument("--user-dir", type=Path, metavar="DIR", help="覆盖本机游戏资料根目录，仅 --local")
    parser.add_argument("--road-builder", type=Path, metavar="FILE_OR_DIR", help="覆盖 Road Builder 配置位置，仅 --local")
    parser.add_argument("--scenes", type=Path, metavar="DIR", help="现有场景 SVG/JSON 目录")
    parser.add_argument("--gallery", type=Path, metavar="DIR", help="可选 Placemaker 概念图库，含 gallery.json 和三张 PNG")
    parser.add_argument("--streets", type=Path, metavar="FILE", help="路谱 JSON")
    parser.add_argument("--ops", type=Path, metavar="FILE", help="运营事件 JSON")
    parser.add_argument("--import-result", type=Path, metavar="FILE", help="导入结果 JSON")
    parser.add_argument("--mod-catalog", type=Path, metavar="FILE", default=CATALOG, help="带来源的 MOD 目录 JSON")
    parser.add_argument("--mods", type=Path, metavar="FILE", help="额外展示本地 MOD 组合分析 JSON")
    args = parser.parse_args(argv)
    if args.demo and any((args.scenes, args.streets, args.ops, args.import_result, args.mods)):
        parser.error("--demo 与本地结果输入须分别生成")
    if not args.local and (args.watch or any(value is not None for value in (args.interval, args.logs_dir, args.user_dir, args.road_builder))):
        parser.error("--watch、--interval 和本机来源参数仅配合 --local 使用")
    if args.local and any((args.streets, args.ops, args.mods)):
        parser.error("--local 自动汇总路谱、运营和 MOD；既有结果文件请分别使用文件模式")
    if args.interval is not None and (not args.watch or not isfinite(args.interval) or args.interval <= 0):
        parser.error("--interval 需要 --watch 和一个有限正数")
    args.interval = 5.0 if args.interval is None else args.interval
    args.logs_dir = args.logs_dir or SCRIPTS.parent / "logs"
    out = args.out.resolve()
    try:
        if args.local:
            return LocalWorkbench(args).run()
        sources = {"MOD": args.mod_catalog.name}
        catalog = catalog_rows(args.mod_catalog)
        mods = json_object(args.mods) if args.mods else None
        if args.demo:
            out.mkdir(parents=True, exist_ok=True)
            ops, imported = run_demo(out, catalog)
            args.scenes, args.streets = out / "scenes", out / "streets.json"
            sources.update({"运营": "ops-demo.json", "导入": "import-demo.json", "MOD": "mod-catalog.json"})
        else:
            ops = json_object(args.ops) if args.ops else None
            imported = json_object(args.import_result) if args.import_result else None
            for label, file in (("运营", args.ops), ("导入", args.import_result), ("组合", args.mods)):
                if file is not None:
                    sources[label] = file.name
        scenes = load_scenes(args.scenes) if args.scenes else {}
        streets = json_object(args.streets) if args.streets else None
        for label, file in (("场景", args.scenes), ("道路", args.streets)):
            if file is not None:
                sources[label] = file.name
        if streets is not None:
            object_rows(streets, "profiles", "--streets")
        if ops is not None:
            object_rows(ops, "events", "--ops")
        gallery = load_gallery(args.gallery) if args.gallery else None
        if args.gallery:
            sources["体块"] = args.gallery.name
        html = build_page(scenes, streets, ops, imported, catalog, mods, sources, demo=args.demo, gallery=gallery)
        write_page(out / "index.html", html)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"离线工作台生成失败：{exc}\n")
    print(out / "index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
