"""Read Carto and InfoLoom exports for offline planning."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile


REFERENCE = "OFFLINE_REFERENCE_ONLY"
LOCAL = "CS2_GAME_XZ"
WGS84 = "OGC:CRS84"
CARTO_EXTENSIONS = {".geojson", ".json", ".gpkg"}
LAYERS = {
    "area": "areas", "district": "areas", "maptile": "areas",
    "building": "buildings", "network": "networks", "net": "networks",
    "road": "networks", "route": "routes", "poi": "poi",
    "zoning": "zoning",
}
FORMS = {"Normal": "ground", "Elevated": "elevated", "Tunnel": "tunnel"}
DEPTHS = {
    "Point": 0, "MultiPoint": 1, "LineString": 1, "MultiLineString": 2,
    "Polygon": 2, "MultiPolygon": 3,
}
WORKFORCE = (
    "total", "worker", "unemployed", "unemploymentRate", "employable",
    "outside", "underemployed", "homeless",
)
WORKPLACES = (
    "total", "service", "commercial", "leisure", "extractor", "industrial",
    "office", "employee", "open", "commuter",
)
EDUCATION = (
    "Uneducated", "PoorlyEducated", "Educated", "WellEducated", "HighlyEducated",
)


class ImportFailure(ValueError):
    """An input cannot be interpreted without guessing."""


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ImportFailure(f"{label}: expected a finite number")
    return float(value)


def _point(seq, label, sizes=(2,)):
    if not isinstance(seq, (list, tuple)) or len(seq) not in sizes:
        raise ImportFailure(f"{label}: expected coordinates of length {sizes}")
    return [_number(value, label) for value in seq]


def _provenance(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return {"file": str(path), "sha256": digest.hexdigest()}


def _inputs(supplied, extensions, accept):
    result = []
    for candidate in map(Path, supplied):
        if candidate.is_dir():
            files = sorted(p for p in candidate.rglob("*") if p.is_file()
                           and p.suffix.lower() in extensions and accept(p))
            if not files:
                raise ImportFailure(f"{candidate}: no supported exports found")
        elif candidate.is_file() and candidate.suffix.lower() in extensions:
            files = [candidate]
        else:
            raise ImportFailure(f"{candidate}: missing or unsupported export")
        for path in files:
            resolved = path.resolve()
            if resolved not in result:
                result.append(resolved)
    return result


def _layer(name):
    prefix = re.split(r"[_\s-]+", name.lstrip("\ufeff"), maxsplit=1)[0].lower()
    return LAYERS.get(prefix, "other")


def _dependency_error(module, exc):
    raise ImportFailure(f"missing optional dependency {module}; see docs/next-import.md") from exc


def _crs(value):
    try:
        from pyproj import CRS
        from pyproj.exceptions import CRSError
    except ImportError as exc:
        _dependency_error("pyproj", exc)
    try:
        return CRS.from_user_input(value)
    except CRSError as exc:
        raise ImportFailure(f"unrecognized source/working CRS: {value!r}") from exc


def _project(source, target):
    if source == target:
        return lambda x, y: (x, y)
    _crs(source)
    from pyproj import Transformer
    from pyproj.exceptions import ProjError
    try:
        transformer = Transformer.from_crs(source, target, always_xy=True, allow_ballpark=False)
    except ProjError as exc:
        raise ImportFailure(f"cannot transform {source!s} to {target!s}: {exc}") from exc

    def position(x, y):
        try:
            return transformer.transform(x, y, errcheck=True)
        except ProjError as exc:
            raise ImportFailure(f"coordinate transformation failed at [{x}, {y}]: {exc}") from exc
    return position


def _registration(config):
    if config is None:
        return None, None
    if not isinstance(config, dict):
        raise ImportFailure("registration: expected a JSON object")
    mode = config.get("mode")
    if mode == "geospatial":
        return None, None
    if mode == "game_local":
        axis = config.get("source_vertical_axis")
        if axis not in {"game_z", "opposite_game_z"}:
            raise ImportFailure("game_local: source_vertical_axis must be game_z or opposite_game_z")
        sign = 1 if axis == "game_z" else -1
        return (lambda x, y: (x, sign * y)), {
            "mode": mode, "source_vertical_axis": axis, "verification": "DECLARED_AXES",
        }
    if mode != "control_points":
        raise ImportFailure("registration: mode must be control_points, game_local or geospatial")
    crs = _crs(config.get("working_crs"))
    if not crs.is_projected or any(axis.unit_conversion_factor != 1 for axis in crs.axis_info[:2]):
        raise ImportFailure("control_points: working_crs must use projected metres")
    orientation = config.get("orientation")
    if orientation not in {"same_handedness", "opposite_handedness"}:
        raise ImportFailure("control_points: declare orientation as same_handedness or opposite_handedness")
    sign = 1 if orientation == "same_handedness" else -1
    tolerance = _number(config.get("max_error_m"), "control_points.max_error_m")
    entries = config.get("anchors")
    if tolerance <= 0 or not isinstance(entries, list) or len(entries) < 3:
        raise ImportFailure("control_points: at least 3 anchors and a positive max_error_m are required")
    if any(not isinstance(anchor, dict) for anchor in entries):
        raise ImportFailure("control_points: each anchor must be an object")
    sources = [_point(anchor.get("source"), "anchor.source") for anchor in entries]
    targets = [_point(anchor.get("game"), "anchor.game") for anchor in entries]
    u0 = math.fsum(p[0] for p in sources) / len(sources)
    v0 = math.fsum(p[1] for p in sources) / len(sources)
    x0 = math.fsum(p[0] for p in targets) / len(targets)
    z0 = math.fsum(p[1] for p in targets) / len(targets)
    us = [p[0] - u0 for p in sources]
    vs = [sign * (p[1] - v0) for p in sources]
    uu = math.fsum(u * u for u in us)
    vv = math.fsum(v * v for v in vs)
    uv = math.fsum(u * v for u, v in zip(us, vs))
    span = uu + vv
    if (len({tuple(p) for p in sources}) != len(sources)
            or len({tuple(p) for p in targets}) != len(targets)
            or uu * vv - uv * uv <= 1e-12 * span * span):
        raise ImportFailure("control_points: repeated, collinear or degenerate anchors")
    a = math.fsum(u * (x - x0) + v * (z - z0)
                  for u, v, (x, z) in zip(us, vs, targets)) / span
    b = math.fsum(u * (z - z0) - v * (x - x0)
                  for u, v, (x, z) in zip(us, vs, targets)) / span

    def game(x, y):
        u, v = x - u0, sign * (y - v0)
        return (x0 + a * u - b * v, z0 + b * u + a * v)

    residuals = [math.dist(game(*source), target) for source, target in zip(sources, targets)]
    if not math.hypot(a, b) or not all(math.isfinite(error) and error <= tolerance for error in residuals):
        raise ImportFailure(f"control_points: maximum residual {max(residuals):.4g} m exceeds {tolerance:g} m or fit scale is zero")
    return game, {
        "mode": mode, "working_crs": crs.to_string(), "orientation": orientation,
        "scale": math.hypot(a, b), "max_error_m": tolerance,
        "max_residual_m": max(residuals),
        "rms_residual_m": math.sqrt(math.fsum(error**2 for error in residuals) / len(residuals)),
        "residuals_m": residuals, "anchors": [{"source": p, "game": q} for p, q in zip(sources, targets)],
    }


def _geojson(path):
    source = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(source, dict) or source.get("type") != "FeatureCollection":
        raise ImportFailure("expected a GeoJSON FeatureCollection")
    if not isinstance(source.get("features"), list):
        raise ImportFailure("GeoJSON missing features array")
    crs = source.get("crs")
    if crs is not None:
        properties = crs.get("properties") if isinstance(crs, dict) else None
        crs = properties.get("name") if isinstance(properties, dict) and crs.get("type") == "name" else None
        if not isinstance(crs, str) or not crs:
            raise ImportFailure("unsupported legacy GeoJSON CRS declaration")
    yield path.stem, crs, source["features"]


def _geopackage(path):
    # GDAL reads the native GeoPackage schema and strips the GeoPackage binary header for WKB.
    try:
        from pyogrio import list_layers
        from pyogrio.raw import read
        from pyogrio.errors import DataLayerError, DataSourceError, FeatureError, GeometryError
        from shapely import from_wkb
        from shapely.errors import GEOSException
        from shapely.geometry import mapping
    except ImportError as exc:
        _dependency_error("pyogrio and Shapely >= 2", exc)
    try:
        layers = [name for name, kind in list_layers(path) if kind is not None]
        if not layers:
            raise ImportFailure("GeoPackage has no vector feature layers")
        for name in layers:
            meta, fids, wkb, columns = read(path, layer=name, return_fids=True, datetime_as_string=True)
            features = []
            for index, fid in enumerate(fids):
                geom = from_wkb(wkb[index])
                properties = {}
                for key, column in zip(meta["fields"], columns):
                    value = column[index]
                    if hasattr(value, "item"):
                        value = value.item()
                    properties[key] = None if isinstance(value, float) and math.isnan(value) else value
                features.append({
                    "type": "Feature", "id": int(fid),
                    "geometry": None if geom is None or geom.is_empty else mapping(geom),
                    "properties": properties,
                })
            yield name, meta["crs"], features
    except (DataLayerError, DataSourceError, FeatureError, GeometryError, GEOSException) as exc:
        raise ImportFailure(f"invalid or unsupported GeoPackage vector content: {exc}") from exc


def _equivalent(first, second):
    if first == second or {first.upper(), second.upper()} <= {WGS84, "EPSG:4326"}:
        return True
    return _crs(first).equals(_crs(second), ignore_axis_order=True)


def _source_crs(embedded, override, mode, gpkg):
    if mode == "game_local":
        if embedded is not None or override is not None:
            raise ImportFailure("game_local cannot reinterpret a declared geospatial CRS")
        return LOCAL, "user_axis_declaration"
    if override is not None and (not isinstance(override, str) or not override.strip()):
        raise ImportFailure("registration.source_crs must be a CRS string")
    if embedded and override and not _equivalent(embedded, override):
        raise ImportFailure("registration.source_crs conflicts with declared CRS")
    if embedded:
        return embedded, "file_metadata"
    if override:
        return override, "user_declaration"
    if gpkg:
        raise ImportFailure("undefined GeoPackage CRS; supply registration.source_crs or game_local axes")
    return WGS84, "rfc7946_default_unverified"


def _project_layer(source, target):
    if source == LOCAL:
        return lambda x, y: (x, y)
    # Carto geographic output always uses longitude then latitude.
    if _equivalent(source, WGS84):
        transform = _project(WGS84, target)

        def position(x, y):
            if not (-180 <= x <= 180 and -90 <= y <= 90):
                raise ImportFailure("invalid WGS84 longitude/latitude; check CRS or unprojected Carto axes")
            return transform(x, y)
        return position
    return _project(source, target)


def _geometry(geometry, position):
    if geometry is None:
        return None, set()
    if not isinstance(geometry, dict):
        raise ImportFailure("malformed geometry")
    elevations = set()

    def coordinates(values, depth):
        if depth > 0:
            if not isinstance(values, (list, tuple)) or not values:
                raise ImportFailure("empty or malformed geometry coordinates")
            return [coordinates(item, depth - 1) for item in values]
        x, y, *height = _point(values, "geometry coordinate", (2, 3))
        x, y = position(x, y)
        elevations.add(bool(height))
        return [_number(x, "converted x"), _number(y, "converted y"), *height]

    kind = geometry.get("type")
    if kind == "GeometryCollection":
        parts = geometry.get("geometries")
        if not isinstance(parts, (list, tuple)) or any(part is None for part in parts):
            raise ImportFailure("malformed geometry collection")
        geometries = []
        for part in parts:
            converted, part_elevations = _geometry(part, position)
            geometries.append(converted)
            elevations.update(part_elevations)
        return {"type": kind, "geometries": geometries}, elevations
    if kind not in DEPTHS:
        raise ImportFailure(f"unsupported geometry type {kind!r}")
    result = coordinates(geometry.get("coordinates"), DEPTHS[kind])
    lines = [result] if kind == "LineString" else result if kind == "MultiLineString" else []
    polygons = [result] if kind == "Polygon" else result if kind == "MultiPolygon" else []
    if any(len(line) < 2 for line in lines):
        raise ImportFailure("line has fewer than two positions")
    if any(len(ring) < 4 or ring[0] != ring[-1] for polygon in polygons for ring in polygon):
        raise ImportFailure("polygon ring is open or has fewer than four positions")
    return {"type": kind, "coordinates": result}, elevations


def _carto(path, config, align, registration, date, source_index):
    package = path.suffix.lower() == ".gpkg"
    mode = registration["mode"] if registration else None
    result = []
    layers = []
    for name, embedded, records in (_geopackage(path) if package else _geojson(path)):
        source, basis = _source_crs(embedded, config.get("source_crs"), mode, package)
        target = registration.get("working_crs", WGS84) if registration else WGS84
        project = _project_layer(source, target)
        layer = _layer(name)

        def position(x, y):
            px, py = project(x, y)
            return align(px, py) if align else (px, py)

        forms = Counter()
        missing = Counter()
        z_states = set()
        for index, feature in enumerate(records, 1):
            try:
                if not isinstance(feature, dict) or feature.get("type") != "Feature":
                    raise ImportFailure("expected a Feature")
                properties = feature.get("properties")
                if properties is None:
                    properties = {}
                if not isinstance(properties, dict):
                    raise ImportFailure("feature properties must be an object or null")
                geometry, elevations = _geometry(feature.get("geometry"), position)
                z_states.update(elevations)
                output = dict(properties)
                output.setdefault("layer", layer)
                output.setdefault("source_layer", name)
                if geometry is None:
                    missing["geometry"] += 1
                if layer == "networks":
                    form = properties.get("Form", properties.get("form"))
                    vertical = FORMS.get(form, "unknown") if isinstance(form, str) else "unknown"
                    output["vertical_layer"] = vertical
                    forms[vertical] += 1
                result_feature = {
                    "type": "Feature", "geometry": geometry, "properties": output,
                    "layer": layer, "source_layer": name, "source_index": source_index,
                }
                if isinstance(properties.get("Name"), str):
                    result_feature["name"] = properties["Name"]
                if "id" in feature:
                    result_feature["id"] = feature["id"]
                result.append(result_feature)
            except ImportFailure as exc:
                raise ImportFailure(f"{name} feature {index}: {exc}") from exc
        if records and True not in z_states:
            missing["vertex_elevation"] += 1
        layers.append({
            "name": name, "layer": layer, "feature_count": len(records),
            "source_crs": source, "source_crs_basis": basis,
            "vertical_layers": dict(forms),
            "vertex_elevation": ("mixed" if len(z_states) == 2 else
                                 "present" if True in z_states else "missing"),
            "missing": dict(missing),
        })
    return result, {**_provenance(path), "format": "GeoPackage" if package else "GeoJSON",
                    "declared_export_date": date, "layers": layers}


def _numeric_csv(raw, field):
    raw = raw.strip()
    if not raw:
        return None
    if field == "unemploymentRate":
        if not re.fullmatch(r"[0-9]+(?:[.,][0-9]+)?", raw):
            raise ImportFailure(f"invalid {field} {raw!r}")
        result = float(raw.replace(",", "."))
        if not 0 <= result <= 100:
            raise ImportFailure(f"{field} outside 0–100 percent")
        return result
    if not re.fullmatch(r"-?[0-9]+", raw):
        raise ImportFailure(f"invalid {field} count {raw!r}")
    return int(raw)


def _csv_type(path, header):
    name = path.stem.lower().split("_", 1)[0]
    if {"grouping", "label", "total"} <= set(header):
        return "demographics", "label", ("total",)
    if "level" not in header:
        raise ImportFailure("unrecognized InfoLoom 3 header")
    if name in {"workforce", "workplaces"}:
        return (name, "level", WORKFORCE if name == "workforce" else WORKPLACES)
    if "unemploymentRate" in header or "worker" in header:
        return "workforce", "level", WORKFORCE
    if "employee" in header or "open" in header:
        return "workplaces", "level", WORKPLACES
    raise ImportFailure("cannot distinguish workforce and workplaces CSV from the available headers")


def _filename_time(path):
    match = re.fullmatch(r"(?:workforce|workplaces|demographics)(?:_(.+))?_(\d{8}_\d{6})",
                         path.stem, flags=re.IGNORECASE)
    if not match:
        return None, None
    try:
        return match[1], datetime.strptime(match[2], "%Y%m%d_%H%M%S").isoformat()
    except ValueError:
        return match[1], None


def _infoloom(path, scope):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = [column.strip() for column in next(reader, [])]
        if not header or not all(header) or len(set(header)) != len(header):
            raise ImportFailure("empty or duplicate InfoLoom header")
        kind, label, fields = _csv_type(path, header)
        offset = header.index("unemploymentRate") if "unemploymentRate" in header else None
        rows = {}
        for values in reader:
            if not values:
                continue
            # Exporter interpolates F2 in the game's culture without CSV quoting.
            if (kind == "workforce" and offset is not None and len(values) == len(header) + 1
                    and re.fullmatch(r"[0-9]{1,3}", values[offset])
                    and re.fullmatch(r"[0-9]{2}", values[offset + 1])):
                values[offset:offset + 2] = [",".join(values[offset:offset + 2])]
            if len(values) != len(header):
                raise ImportFailure(f"CSV line {reader.line_num}: expected {len(header)} columns, got {len(values)}")
            record = dict(zip(header, values))
            if kind == "demographics" and record["grouping"] != "totals":
                continue
            key = record[label].strip()
            if not key or key in rows:
                raise ImportFailure(f"CSV line {reader.line_num}: empty or duplicate row label {key!r}")
            if kind == "workplaces" and not re.fullmatch(r"-?\d+", key):
                raise ImportFailure(f"CSV line {reader.line_num}: invalid workplace level {key!r}")
            rows[key] = {field: _numeric_csv(record.get(field, ""), field) for field in fields}
    total_key = {"workforce": "Totals", "workplaces": "-1"}.get(kind)
    totals = rows.get(total_key)
    missing = [field for field in fields if field not in header]
    if total_key is not None and totals is None:
        missing.append("total_row")
    if totals is not None:
        missing.extend(f"total.{field}" for field in fields if field in header and totals[field] is None)
    breakdown = {}
    if kind != "demographics":
        levels = EDUCATION if kind == "workforce" else tuple(map(str, range(len(EDUCATION))))
        breakdown = {education: rows[key] for education, key in zip(EDUCATION, levels) if key in rows}
        missing.extend(f"education.{name}" for name in EDUCATION if name not in breakdown)
    city, timestamp = _filename_time(path)
    if timestamp is None:
        missing.append("source_timestamp")
    if scope is None:
        missing.append("scope")
    units = {}
    if kind == "workforce":
        units = {field: "percent" if field == "unemploymentRate" else "persons" for field in fields}
    if kind == "workplaces":
        units = {field: "persons" if field in {"employee", "commuter"} else "positions" for field in fields}
    return {**_provenance(path), "dataset": kind, "format": "CSV",
            "city_from_filename": city, "filename_timestamp": timestamp,
            "timestamp_basis": "game_or_fallback_wall_clock" if timestamp else None,
            "scope": scope, "units": units, "totals": totals, "education": breakdown,
            "provider_counts": rows.get("-2") if kind == "workplaces" else None,
            "provider_count_unit": "providers" if kind == "workplaces" and "-2" in rows else None,
            "demographic_workers": rows.get("Workers", {}).get("total") if kind == "demographics" else None,
            "demographic_worker_unit": "persons" if kind == "demographics" else None,
            "missing": missing}


def build_import(carto_paths=(), infoloom_paths=(), *, registration=None,
                 carto_date=None, infoloom_scope=None):
    """Return normalized features and source-level evidence without merging samples."""
    if infoloom_scope is not None and (not isinstance(infoloom_scope, str) or not infoloom_scope.strip()):
        raise ImportFailure("InfoLoom scope must be a nonempty declared scope")
    carto_files = _inputs(carto_paths, CARTO_EXTENSIONS, lambda p: p.suffix.lower() != ".json"
                          or _layer(p.stem) != "other")
    info_files = _inputs(infoloom_paths, {".csv"}, lambda p: p.stem.lower().split("_", 1)[0]
                         in {"workforce", "workplaces", "demographics"})
    if not (carto_files or info_files):
        raise ImportFailure("provide at least one Carto or InfoLoom export")
    if registration is not None and not carto_files:
        raise ImportFailure("registration requires a Carto export")
    align, fit = _registration(registration)
    features, spatial_sources, employment = [], [], []
    for index, path in enumerate(carto_files):
        try:
            local_features, source = _carto(path, registration or {}, align, fit, carto_date, index)
        except (ImportFailure, OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ImportFailure(f"{path}: {exc}") from exc
        features.extend(local_features)
        spatial_sources.append(source)
    for path in info_files:
        try:
            employment.append(_infoloom(path, infoloom_scope))
        except (ImportFailure, OSError, UnicodeError, csv.Error) as exc:
            raise ImportFailure(f"{path}: {exc}") from exc
    return {
        "summary": {
            "evidence_class": REFERENCE, "same_frame_verified": False,
            "geometry_frame": (LOCAL if fit else WGS84) if carto_files else None,
            "geometry_axes": (["x", "z", "elevation"] if fit else ["longitude", "latitude", "elevation"])
                             if carto_files else None,
            "horizontal_unit": ("m" if fit else "degree") if carto_files else None,
            "elevation_unit": "m_from_source_when_available" if carto_files else None,
            "vertical_datum_verified": False,
            "feature_count": len(features), "registration": fit,
            "spatial_sources": spatial_sources, "employment": employment,
            "missing": (["carto_export_date"] if carto_files and not carto_date else [])
                       + ["save_identity", "native_frame_alignment"],
        },
        "features": features,
    }


def _write_new_json(path, value):
    # Publish completed bytes exclusively so an error does not leave a truncated result.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".next-import-", delete=False) as stream:
        staged = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.close()
            os.link(staged, path)
        finally:
            stream.close()
            staged.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--carto", action="append", default=[], metavar="FILE_OR_DIR")
    parser.add_argument("--infoloom", action="append", default=[], metavar="FILE_OR_DIR")
    parser.add_argument("--registration", type=Path, help="JSON file with coordinate/CRS declarations")
    parser.add_argument("--carto-date", help="declared source export date, if known")
    parser.add_argument("--infoloom-scope", help="declared export scope (city or named district)")
    parser.add_argument("--output", type=Path, help="new file for summary and features, or stdout")
    args = parser.parse_args(argv)
    try:
        registration = (json.loads(args.registration.read_text(encoding="utf-8-sig"))
                        if args.registration else None)
        result = build_import(args.carto, args.infoloom, registration=registration,
                              carto_date=args.carto_date, infoloom_scope=args.infoloom_scope)
        if args.output:
            _write_new_json(args.output, result)
        else:
            json.dump(result, sys.stdout, ensure_ascii=True, allow_nan=False)
            sys.stdout.write("\n")
    except (ImportFailure, ValueError, OSError) as exc:
        parser.exit(2, f"next_import: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
