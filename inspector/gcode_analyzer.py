"""Channel B (Deep): Structured G-code Analyzer & Mesh-vs-Gcode Diff Engine.

Parses Snapmaker Orca / OrcaSlicer / BambuStudio G-code comments and toolpaths to extract:
  - F03_BRIDGE_SPAN: Exact unsupported bridge segments & max span length
  - F11_SECTION_JUMP: Layer-to-layer extrusion volume / layer-time sharp transitions
  - F12_SMALL_LAYER_TIME: Contiguous small-layer-time tip regions
  - F13_STRINGING_TRAVEL: Cross-island retracted travel bundles & multicolor toolchanges
  - Hybrid upgrade for F04_THIN_WALL_LOSS: Mesh vs G-code spatial diff detecting sliced-away walls
  - Hybrid upgrade for F14_SMOOTH_SEAM_VASE: Actual outer-wall Z-seam trajectory points
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy.spatial import cKDTree

from .config import FeatureThresholds
from .mesh_analyzer import _cluster_points_spatial, _make_camera_hint, _points_bbox
from .normalizer import NormalizedModel
from .schema import FEATURE_CATALOG, FeatureItem, RenderSpec


_COORD_RE = re.compile(r"([XYZEF])(-?(?:\d+(?:\.\d*)?|\.\d+))")


@dataclass
class LayerStats:
    index: int
    z: float
    height: float = 0.2
    extruded_e: float = 0.0
    print_time_s: float = 0.0
    toolchanges: int = 0
    cross_travels: int = 0
    bridge_len_mm: float = 0.0
    overhang_len_mm: float = 0.0
    xy_min: List[float] = field(default_factory=lambda: [math.inf, math.inf])
    xy_max: List[float] = field(default_factory=lambda: [-math.inf, -math.inf])

    def add_xy(self, x: float, y: float) -> None:
        if x < self.xy_min[0]:
            self.xy_min[0] = x
        if y < self.xy_min[1]:
            self.xy_min[1] = y
        if x > self.xy_max[0]:
            self.xy_max[0] = x
        if y > self.xy_max[1]:
            self.xy_max[1] = y


@dataclass
class GCodeAnalysisOutput:
    features: List[FeatureItem]
    layer_count: int
    estimated_print_time_s: float
    toolchanges: int
    seam_points: List[List[float]]
    missing_thin_bboxes: List[List[List[float]]]
    missing_thin_point_count: int
    layer_profile: List[Dict[str, float]] = field(default_factory=list)


def _parse_gcode(gcode_path: Path, th: FeatureThresholds) -> Tuple[
    List[LayerStats],
    List[Tuple[List[float], List[float], float]],  # bridge segments (p0, p1, len)
    List[Tuple[List[float], List[float], float]],  # cross-island travel segments
    List[List[float]],                             # extruded sample points for Mesh diff
    List[List[float]],                             # Z-seam outer wall loop start points
    int,                                           # total toolchanges
]:
    layers: List[LayerStats] = []
    curr_layer: Optional[LayerStats] = None

    x = y = z = 0.0
    e = 0.0
    f_mm_min = 3600.0
    abs_xyz = True
    abs_e = False  # Orca/Bambu defaults to M83 relative extrusion
    curr_type = ""
    prev_type = ""
    retracted = False
    current_tool = -1
    total_toolchanges = 0
    in_model_body = False

    bridge_segs: List[Tuple[List[float], List[float], float]] = []
    travel_segs: List[Tuple[List[float], List[float], float]] = []
    extruded_pts: List[List[float]] = []
    seam_pts: List[List[float]] = []

    skip_types = {"skirt", "brim", "prime tower", "wipe tower", "support", "support interface", "custom"}
    move_counter = 0

    with gcode_path.open("r", encoding="utf-8", errors="ignore") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue

            if line.startswith(";"):
                if line.startswith(";LAYER_CHANGE"):
                    in_model_body = True
                    curr_layer = LayerStats(index=len(layers), z=z)
                    layers.append(curr_layer)
                elif line.startswith(";Z:"):
                    try:
                        z = float(line[3:].strip())
                        if curr_layer is not None:
                            curr_layer.z = z
                    except ValueError:
                        pass
                elif line.startswith(";HEIGHT:"):
                    try:
                        h = float(line[8:].strip())
                        if curr_layer is not None:
                            curr_layer.height = h
                    except ValueError:
                        pass
                elif line.startswith(";TYPE:"):
                    prev_type = curr_type
                    curr_type = line[6:].strip().lower()
                continue

            # Strip inline comments
            if ";" in line:
                line = line.split(";", 1)[0].strip()
            if not line:
                continue

            cmd = line.split(None, 1)[0]
            if cmd == "M82":
                abs_e = True
                continue
            elif cmd == "M83":
                abs_e = False
                continue
            elif cmd == "G90":
                abs_xyz = True
                continue
            elif cmd == "G91":
                abs_xyz = False
                continue
            elif cmd == "G92":
                for axis, val_s in _COORD_RE.findall(line[3:]):
                    val = float(val_s)
                    if axis == "E":
                        e = val
                    elif axis == "X":
                        x = val
                    elif axis == "Y":
                        y = val
                    elif axis == "Z":
                        z = val
                continue
            elif cmd.startswith("T") and cmd[1:].isdigit():
                t_id = int(cmd[1:])
                if in_model_body and current_tool != -1 and t_id != current_tool:
                    total_toolchanges += 1
                    if curr_layer is not None:
                        curr_layer.toolchanges += 1
                current_tool = t_id
                continue

            if cmd not in ("G0", "G1"):
                continue

            nx, ny, nz = x, y, z
            ne = e
            has_e = False
            has_xy = False

            for axis, val_s in _COORD_RE.findall(line[2:]):
                val = float(val_s)
                if axis == "X":
                    nx = val if abs_xyz else x + val
                    has_xy = True
                elif axis == "Y":
                    ny = val if abs_xyz else y + val
                    has_xy = True
                elif axis == "Z":
                    nz = val if abs_xyz else z + val
                elif axis == "E":
                    has_e = True
                    ne = val if abs_e else e + val
                elif axis == "F":
                    if val > 0:
                        f_mm_min = val

            de = (ne - e) if has_e else 0.0
            dx, dy, dz = nx - x, ny - y, nz - z
            dist = math.sqrt(dx * dx + dy * dy + dz * dz)

            if has_e and de < -0.05:
                retracted = True

            if curr_layer is not None and in_model_body:
                speed_mm_s = max(f_mm_min / 60.0, 1.0)
                # Include modest kinematic accel overhead (~1.18x) for realistic layer time
                dt = (dist / speed_mm_s) * 1.18 if dist > 0 else 0.0
                curr_layer.print_time_s += dt

                is_model_feature = curr_type not in skip_types

                if de > 1e-6 and has_xy:
                    if is_model_feature:
                        curr_layer.extruded_e += de
                        curr_layer.add_xy(x, y)
                        curr_layer.add_xy(nx, ny)

                        # Record Z-seam when outer wall starts right after a non-extruding move or type switch
                        if curr_type == "outer wall" and (retracted or prev_type != "outer wall"):
                            seam_pts.append([round(x, 2), round(y, 2), round(nz, 2)])
                            prev_type = "outer wall"

                        # Sample extruded points for Mesh-vs-Gcode thin-wall diff
                        move_counter += 1
                        if curr_type in ("outer wall", "inner wall", "thin wall", "gap infill", "bridge", "overhang wall"):
                            if dist >= 0.4 or (move_counter % 2 == 0):
                                extruded_pts.append([(x + nx) * 0.5, (y + ny) * 0.5, nz])
                                if dist > 2.5:
                                    steps = min(int(dist // 1.5), 12)
                                    for s in range(1, steps):
                                        t = s / steps
                                        extruded_pts.append([x + dx * t, y + dy * t, nz])

                        if curr_type == "bridge":
                            curr_layer.bridge_len_mm += dist
                            bridge_segs.append(([round(x, 2), round(y, 2), round(nz, 2)],
                                                [round(nx, 2), round(ny, 2), round(nz, 2)], dist))
                        elif "overhang" in curr_type:
                            curr_layer.overhang_len_mm += dist

                    retracted = False

                elif de <= 1e-6 and has_xy and dist >= th.travel_min_dist_mm and curr_layer.z >= 0.4:
                    if is_model_feature and (retracted or dist >= 8.0):
                        curr_layer.cross_travels += 1
                        travel_segs.append(([round(x, 2), round(y, 2), round(nz, 2)],
                                            [round(nx, 2), round(ny, 2), round(nz, 2)], dist))

            x, y, z, e = nx, ny, nz, ne

    return layers, bridge_segs, travel_segs, extruded_pts, seam_pts, total_toolchanges


def _build_deep_item(
    feat_id: str,
    feat_type: str,
    severity: str,
    summary: str,
    metrics: Dict,
    render: RenderSpec,
) -> FeatureItem:
    meta = FEATURE_CATALOG[feat_type]
    return FeatureItem(
        id=feat_id,
        type=feat_type,
        label=meta["label"],
        mapped_scoring_items=meta["scoring_items"],
        source="deep_slice",
        severity=severity,  # type: ignore[arg-type]
        summary=summary,
        advice=meta["advice"],
        metrics=metrics,
        render=render,
    )


def _analyze_bridges(
    bridge_segs: List[Tuple[List[float], List[float], float]],
    th: FeatureThresholds,
) -> Optional[FeatureItem]:
    if not bridge_segs:
        return None

    # Filter out tiny micro-segments and measure max single stroke + spatial clusters
    long_segs = [s for s in bridge_segs if s[2] >= 3.0]
    if not long_segs:
        return None

    max_span = max(s[2] for s in long_segs)
    if max_span < th.bridge_warn_mm and len(long_segs) < 10:
        return None

    mids = np.array([[(s[0][0] + s[1][0]) / 2.0, (s[0][1] + s[1][1]) / 2.0, s[0][2]] for s in long_segs])
    groups = _cluster_points_spatial(mids, radius=5.0)
    groups.sort(key=lambda g: max(long_segs[i][2] for i in g), reverse=True)

    bboxes = []
    polylines = []
    for g in groups[:8]:
        pts = []
        for idx in g:
            pts.append(long_segs[idx][0])
            pts.append(long_segs[idx][1])
        bboxes.append(_points_bbox(np.array(pts), pad=1.0))

    # Keep up to 220 longest bridge segments for crisp rendering
    sorted_segs = sorted(long_segs, key=lambda s: s[2], reverse=True)[:220]
    polylines = [[s[0], s[1]] for s in sorted_segs]

    severity = "P0" if max_span >= th.bridge_severe_mm else ("P1" if max_span >= th.bridge_warn_mm else "P2")
    return _build_deep_item(
        feat_id="feat_f03_bridge_span",
        feat_type="F03_BRIDGE_SPAN",
        severity=severity,
        summary=f"切片检测到 {len(groups)} 处无支撑桥接区域，最大单段跨距 {max_span:.1f} mm（共 {len(long_segs)} 条桥接路径）",
        metrics={
            "max_bridge_span_mm": round(max_span, 2),
            "bridge_cluster_count": len(groups),
            "bridge_segment_count": len(long_segs),
        },
        render=RenderSpec(
            primitive="span_lines",
            color=FEATURE_CATALOG["F03_BRIDGE_SPAN"]["color"],
            bbox=bboxes[0],
            bboxes=bboxes,
            polylines=polylines,
            camera_hint=_make_camera_hint(bboxes[0], dist_scale=2.6),
        ),
    )


def _analyze_section_jumps(
    layers: List[LayerStats],
    model_bbox: Tuple[List[float], List[float]],
    th: FeatureThresholds,
) -> Optional[FeatureItem]:
    """Detect sudden jumps in per-layer extrusion volume / layer time (F11)."""
    valid = [ly for ly in layers if ly.z >= 1.2 and ly.extruded_e > 0.05]
    if len(valid) < 8:
        return None

    e_arr = np.array([ly.extruded_e for ly in valid], dtype=np.float64)
    t_arr = np.array([ly.print_time_s for ly in valid], dtype=np.float64)
    z_arr = np.array([ly.z for ly in valid], dtype=np.float64)

    jumps: List[Tuple[float, float, float, float, float]] = []  # (score, z, pct, t_before, t_after)
    for i in range(2, len(valid) - 2):
        prev_e = float(np.median(e_arr[i - 2:i]))
        next_e = float(np.median(e_arr[i + 1:i + 3]))
        prev_t = float(np.median(t_arr[i - 2:i]))
        next_t = float(np.median(t_arr[i + 1:i + 3]))
        if max(prev_e, next_e) < 1.5:
            continue
        ratio_e = max(next_e / max(prev_e, 1e-4), prev_e / max(next_e, 1e-4))
        ratio_t = max(next_t / max(prev_t, 0.2), prev_t / max(next_t, 0.2))
        if (ratio_e - 1.0) >= th.section_jump_ratio_warn or (ratio_t - 1.0) >= th.layer_time_jump_ratio_warn:
            pct = (next_e - prev_e) / max(prev_e, 1e-4) * 100.0
            jumps.append((max(ratio_e, ratio_t), float(z_arr[i]), pct, prev_t, next_t))

    if not jumps:
        return None

    # Non-maximum suppression within 2.5mm Z window
    jumps.sort(key=lambda x: x[0], reverse=True)
    selected: List[Tuple[float, float, float, float, float]] = []
    for jp in jumps:
        if all(abs(jp[1] - s[1]) >= 2.5 for s in selected):
            selected.append(jp)
        if len(selected) >= 5:
            break

    z_ranges = [[round(s[1] - 0.35, 2), round(s[1] + 0.35, 2)] for s in selected]
    top = selected[0]
    bmin, bmax = model_bbox
    band_bbox = [[bmin[0], bmin[1], z_ranges[0][0]], [bmax[0], bmax[1], z_ranges[0][1]]]
    severity = "P1" if top[0] >= 2.5 else "P2"

    return _build_deep_item(
        feat_id="feat_f11_section_jump",
        feat_type="F11_SECTION_JUMP",
        severity=severity,
        summary=f"检测到 {len(selected)} 处截面/层时间突变高度，最显著在 Z={top[1]:.1f} mm（挤出变化 {top[2]:+.0f}%，层时间 {top[3]:.1f}s → {top[4]:.1f}s）",
        metrics={
            "jump_count": len(selected),
            "primary_z_mm": round(top[1], 2),
            "primary_change_pct": round(top[2], 1),
            "layer_time_before_s": round(top[3], 1),
            "layer_time_after_s": round(top[4], 1),
            "all_jump_z_mm": [round(s[1], 2) for s in selected],
        },
        render=RenderSpec(
            primitive="z_band",
            color=FEATURE_CATALOG["F11_SECTION_JUMP"]["color"],
            bbox=band_bbox,
            z_ranges=z_ranges,
            camera_hint=_make_camera_hint(band_bbox, dist_scale=1.9),
        ),
    )


def _analyze_small_layer_time(
    layers: List[LayerStats],
    th: FeatureThresholds,
) -> Optional[FeatureItem]:
    """Detect contiguous small-layer-time tips prone to overheating/melting (F12)."""
    runs: List[List[LayerStats]] = []
    curr_run: List[LayerStats] = []

    for ly in layers:
        if ly.z < 1.5 or ly.extruded_e <= 1e-4:
            if len(curr_run) >= th.small_layer_min_consecutive:
                runs.append(curr_run)
            curr_run = []
            continue

        span_x = ly.xy_max[0] - ly.xy_min[0] if ly.xy_max[0] > ly.xy_min[0] else 0.0
        span_y = ly.xy_max[1] - ly.xy_min[1] if ly.xy_max[1] > ly.xy_min[1] else 0.0
        radius = max(span_x, span_y) * 0.5

        if ly.print_time_s <= th.small_layer_time_s and (
            ly.extruded_e <= 15.0 or radius <= th.small_layer_max_radius_mm * 2.2
        ):
            curr_run.append(ly)
        else:
            if len(curr_run) >= th.small_layer_min_consecutive:
                runs.append(curr_run)
            curr_run = []

    if len(curr_run) >= th.small_layer_min_consecutive:
        runs.append(curr_run)

    if not runs:
        return None

    runs.sort(key=lambda r: min(x.print_time_s for x in r))
    bboxes = []
    pins = []
    for r in runs[:5]:
        xmin = min(x.xy_min[0] for x in r)
        ymin = min(x.xy_min[1] for x in r)
        xmax = max(x.xy_max[0] for x in r)
        ymax = max(x.xy_max[1] for x in r)
        zmin = min(x.z for x in r)
        zmax = max(x.z for x in r)
        bboxes.append([
            [round(xmin - 1.5, 2), round(ymin - 1.5, 2), round(zmin - 0.3, 2)],
            [round(xmax + 1.5, 2), round(ymax + 1.5, 2), round(zmax + 0.5, 2)],
        ])
        pins.append([round((xmin + xmax) / 2.0, 2), round((ymin + ymax) / 2.0, 2), round(zmax, 2)])

    min_t = min(x.print_time_s for r in runs for x in r)
    total_layers = sum(len(r) for r in runs)
    severity = "P0" if min_t < 2.5 else "P1"

    return _build_deep_item(
        feat_id="feat_f12_small_layer_time",
        feat_type="F12_SMALL_LAYER_TIME",
        severity=severity,
        summary=f"检测到 {len(runs)} 处极小层时间尖端（共 {total_layers} 层 <{th.small_layer_time_s:.0f}s，最短 {min_t:.2f} s/层），存在热熔塌陷风险",
        metrics={
            "min_layer_time_s": round(min_t, 2),
            "affected_layer_count": total_layers,
            "tip_region_count": len(runs),
        },
        render=RenderSpec(
            primitive="bbox_and_pin",
            color=FEATURE_CATALOG["F12_SMALL_LAYER_TIME"]["color"],
            bbox=bboxes[0],
            bboxes=bboxes,
            pin_points=pins,
            camera_hint=_make_camera_hint(bboxes[0], dist_scale=3.0),
        ),
    )


def _analyze_stringing_and_multicolor(
    travel_segs: List[Tuple[List[float], List[float], float]],
    total_toolchanges: int,
    is_multicolor_3mf: bool,
    th: FeatureThresholds,
) -> Optional[FeatureItem]:
    count = len(travel_segs)
    if count < th.travel_cross_island_warn and total_toolchanges == 0 and not is_multicolor_3mf:
        return None

    # Sample up to 350 representative travel polylines evenly across Z
    if count > 0:
        step = max(1, count // 350)
        sampled = travel_segs[::step][:350]
        polylines = [[s[0], s[1]] for s in sampled]
        pts = np.array([p for seg in polylines for p in seg])
        bbox = _points_bbox(pts, pad=1.0)
        max_dist = max(s[2] for s in travel_segs)
        avg_dist = sum(s[2] for s in travel_segs) / count
    else:
        polylines = []
        bbox = None
        max_dist = 0.0
        avg_dist = 0.0

    severity = "P1" if (count >= 120 or total_toolchanges >= 10) else "P2"
    mc_text = f"；多色换料 {total_toolchanges} 次" if (total_toolchanges > 0 or is_multicolor_3mf) else ""

    return _build_deep_item(
        feat_id="feat_f13_stringing_travel",
        feat_type="F13_STRINGING_TRAVEL",
        severity=severity,
        summary=f"检测到 {count} 次跨岛空移（平均跨距 {avg_dist:.1f} mm，最大 {max_dist:.1f} mm）{mc_text}",
        metrics={
            "cross_island_travel_count": count,
            "avg_travel_dist_mm": round(avg_dist, 2),
            "max_travel_dist_mm": round(max_dist, 2),
            "toolchange_count": total_toolchanges,
            "is_multicolor_3mf": is_multicolor_3mf,
        },
        render=RenderSpec(
            primitive="polylines",
            color=FEATURE_CATALOG["F13_STRINGING_TRAVEL"]["color"],
            bbox=bbox,
            polylines=polylines,
            camera_hint=_make_camera_hint(bbox, dist_scale=1.9) if bbox else None,
        ),
    )


def _detect_sliced_away_geometry(
    normalized: NormalizedModel,
    extruded_pts: List[List[float]],
    th: FeatureThresholds,
) -> Tuple[List[List[List[float]]], int]:
    """Compare original mesh surface samples against actual G-code extruded points
    to flag thin walls / micro-pins swallowed by slicing!"""
    if len(extruded_pts) < 20:
        return [], 0

    mesh = normalized.mesh
    # Sample surface points uniformly on mesh above Z=0.5mm
    pts, _ = trimesh_sample_surface(mesh, count=3000)
    mask = pts[:, 2] >= 0.5
    pts = pts[mask]
    if len(pts) == 0:
        return [], 0

    tree = cKDTree(np.array(extruded_pts, dtype=np.float64))
    dists, _ = tree.query(pts, k=1)

    # Tolerance accounts for layer height + half line width + sampling stride
    miss_thresh = max(1.35, th.nozzle_diameter_mm * 3.0)
    missed_pts = pts[dists > miss_thresh]
    if len(missed_pts) < 6:
        return [], 0

    groups = _cluster_points_spatial(missed_pts, radius=3.5)
    valid_groups = [g for g in groups if len(g) >= 4]
    if not valid_groups:
        return [], 0

    valid_groups.sort(key=lambda g: len(g), reverse=True)
    bboxes = [_points_bbox(missed_pts[g], pad=1.2) for g in valid_groups[:6]]
    total_missed = sum(len(g) for g in valid_groups)
    return bboxes, total_missed


def trimesh_sample_surface(mesh, count: int = 3000):
    rng = np.random.default_rng(123)
    # Deterministic area-weighted sampling
    areas = mesh.area_faces
    probs = areas / max(float(areas.sum()), 1e-9)
    face_idx = rng.choice(len(mesh.faces), size=count, replace=True, p=probs)
    tris = mesh.triangles[face_idx]
    r1 = np.sqrt(rng.random(count))[:, None]
    r2 = rng.random(count)[:, None]
    pts = (1 - r1) * tris[:, 0] + (r1 * (1 - r2)) * tris[:, 1] + (r1 * r2) * tris[:, 2]
    return pts, face_idx


def analyze_gcode(
    gcode_path: Path,
    normalized: NormalizedModel,
    thresholds: FeatureThresholds,
) -> GCodeAnalysisOutput:
    """Parse G-code and produce Channel B & Hybrid verification features."""
    layers, bridge_segs, travel_segs, extruded_pts, seam_pts, total_tc = _parse_gcode(gcode_path, thresholds)

    features: List[FeatureItem] = []

    bridge = _analyze_bridges(bridge_segs, thresholds)
    if bridge:
        features.append(bridge)

    jump = _analyze_section_jumps(layers, (normalized.info.bbox_min, normalized.info.bbox_max), thresholds)
    if jump:
        features.append(jump)

    tip = _analyze_small_layer_time(layers, thresholds)
    if tip:
        features.append(tip)

    travel = _analyze_stringing_and_multicolor(travel_segs, total_tc, normalized.info.is_multicolor_3mf, thresholds)
    if travel:
        features.append(travel)

    missing_bboxes, missing_count = _detect_sliced_away_geometry(normalized, extruded_pts, thresholds)

    est_time = float(sum(ly.print_time_s for ly in layers))

    # Subsample Z-seam points for lightweight overlay
    if len(seam_pts) > 500:
        step = max(1, len(seam_pts) // 500)
        seam_pts = seam_pts[::step][:500]

    # Build downsampled per-layer telemetry curve (<= 160 points) for UI sparkline
    non_empty_layers = [ly for ly in layers if ly.extruded_e > 1e-4]
    step_l = max(1, len(non_empty_layers) // 160)
    layer_profile = [
        {
            "z": round(ly.z, 2),
            "time_s": round(ly.print_time_s, 2),
            "extruded_e": round(ly.extruded_e, 2),
            "travels": ly.cross_travels,
        }
        for ly in non_empty_layers[::step_l]
    ]

    return GCodeAnalysisOutput(
        features=features,
        layer_count=len(layers),
        estimated_print_time_s=round(est_time, 1),
        toolchanges=total_tc,
        seam_points=seam_pts,
        missing_thin_bboxes=missing_bboxes,
        missing_thin_point_count=missing_count,
        layer_profile=layer_profile,
    )
