"""Channel A (Fast): 3D Mesh Geometry Feature Extractor.

Extracts process-critical geometric features directly from the bed-normalized
triangle mesh in ~0.3–2.0s:
  - F01_OVERHANG: Overhang angle grading & connected clusters
  - F02_FLOATING_ISLAND: Exact local Z-minima basins above bed
  - F04_THIN_WALL_LOSS: Inward SDF raycast local wall thickness
  - F05_NARROW_GAP: Outward opposing-normal raycast for clearance/hinge gaps
  - F06_BED_WARP_RISK: First-layer footprint OBB aspect ratio & sharp corners
  - F07_TALL_SLENDER: Height-to-base ratio & CoM tipping stability
  - F08_SHALLOW_DOME: Upward shallow-slope stair-stepping regions
  - F09_MICRO_RELIEF: Planar-base embossed/debossed micro-relief (text/logos)
  - F10_COMPLEX_DETAIL: High-curvature / short-edge micro-detail & porous check
  - F14_SMOOTH_SEAM_VASE: Large smooth seam-sensitive faces & vase-mode topology check
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

import numpy as np
import trimesh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
from shapely.geometry import MultiPolygon, Polygon
from shapely.ops import unary_union

from .config import FeatureThresholds
from .normalizer import NormalizedModel
from .schema import CameraHint, FEATURE_CATALOG, FeatureItem, RenderSpec


def _make_camera_hint(bbox: List[List[float]], dist_scale: float = 2.4) -> CameraHint:
    bmin = np.array(bbox[0], dtype=float)
    bmax = np.array(bbox[1], dtype=float)
    center = (bmin + bmax) / 2.0
    diag = float(np.linalg.norm(bmax - bmin))
    dist = max(diag * dist_scale, 28.0)
    eye = center + np.array([0.65, -0.75, 0.55]) * dist
    eye[2] = max(eye[2], 8.0)
    return CameraHint(
        eye=[round(float(x), 2) for x in eye],
        target=[round(float(x), 2) for x in center],
    )


def _faces_bbox(mesh: trimesh.Trimesh, face_ids: np.ndarray, pad: float = 0.4) -> List[List[float]]:
    verts = mesh.vertices[mesh.faces[face_ids].reshape(-1)]
    bmin = verts.min(axis=0) - pad
    bmax = verts.max(axis=0) + pad
    bmin[2] = max(0.0, bmin[2])
    return [
        [round(float(x), 2) for x in bmin],
        [round(float(x), 2) for x in bmax],
    ]


def _points_bbox(pts: np.ndarray, pad: float = 1.2) -> List[List[float]]:
    bmin = pts.min(axis=0) - pad
    bmax = pts.max(axis=0) + pad
    bmin[2] = max(0.0, bmin[2])
    return [
        [round(float(x), 2) for x in bmin],
        [round(float(x), 2) for x in bmax],
    ]


def _cluster_faces_by_adjacency(
    mesh: trimesh.Trimesh, selected_faces: np.ndarray
) -> List[np.ndarray]:
    """Cluster a subset of face indices into connected mesh components."""
    if len(selected_faces) == 0:
        return []
    n_sel = len(selected_faces)
    face_to_local = np.full(len(mesh.faces), -1, dtype=np.int32)
    face_to_local[selected_faces] = np.arange(n_sel, dtype=np.int32)

    adj = mesh.face_adjacency
    if len(adj) == 0:
        return [selected_faces]
    u = face_to_local[adj[:, 0]]
    v = face_to_local[adj[:, 1]]
    mask = (u >= 0) & (v >= 0)
    u, v = u[mask], v[mask]

    if len(u) == 0:
        return [np.array([f], dtype=np.int32) for f in selected_faces]

    graph = coo_matrix(
        (np.ones(len(u) * 2, dtype=np.int8), (np.concatenate([u, v]), np.concatenate([v, u]))),
        shape=(n_sel, n_sel),
    )
    n_comp, labels = connected_components(graph, directed=False)
    clusters: List[np.ndarray] = []
    for c in range(n_comp):
        clusters.append(selected_faces[labels == c])
    return clusters


def _cluster_points_spatial(pts: np.ndarray, radius: float) -> List[np.ndarray]:
    """Fast radius-graph spatial clustering using cKDTree + connected_components."""
    n = len(pts)
    if n == 0:
        return []
    if n == 1:
        return [np.array([0], dtype=np.int32)]
    tree = cKDTree(pts)
    pairs = tree.query_pairs(r=radius, output_type="ndarray")
    if len(pairs) == 0:
        return [np.array([i], dtype=np.int32) for i in range(n)]
    u, v = pairs[:, 0], pairs[:, 1]
    graph = coo_matrix(
        (np.ones(len(u) * 2, dtype=np.int8), (np.concatenate([u, v]), np.concatenate([v, u]))),
        shape=(n, n),
    )
    n_comp, labels = connected_components(graph, directed=False)
    return [np.where(labels == c)[0] for c in range(n_comp)]


def _cap_indices(indices: np.ndarray, max_count: int = 30000) -> List[int]:
    if len(indices) <= max_count:
        return [int(x) for x in indices]
    step = max(1, len(indices) // max_count)
    return [int(x) for x in indices[::step][:max_count]]


def _build_item(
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
        source="fast_mesh",
        severity=severity,  # type: ignore[arg-type]
        summary=summary,
        advice=meta["advice"],
        metrics=metrics,
        render=render,
    )


def _detect_overhangs(mesh: trimesh.Trimesh, th: FeatureThresholds) -> Optional[FeatureItem]:
    normals = mesh.face_normals
    areas = mesh.area_faces
    face_z_min = mesh.vertices[mesh.faces, 2].min(axis=1)

    # Downward facing faces not resting on build plate
    down_mask = (normals[:, 2] < -1e-4) & (face_z_min > 0.35)
    if not np.any(down_mask):
        return None

    angles = np.zeros(len(mesh.faces), dtype=np.float64)
    angles[down_mask] = np.degrees(np.arcsin(np.clip(-normals[down_mask, 2], 0.0, 1.0)))

    warn_faces = np.where(angles >= th.overhang_warn_deg)[0]
    if len(warn_faces) == 0:
        return None

    clusters = _cluster_faces_by_adjacency(mesh, warn_faces)
    valid_clusters = []
    for cl in clusters:
        cl_area = float(areas[cl].sum())
        if cl_area >= th.overhang_min_cluster_area_mm2:
            valid_clusters.append((cl_area, float(angles[cl].max()), cl))

    if not valid_clusters:
        return None

    valid_clusters.sort(key=lambda x: (x[1] >= th.overhang_severe_deg, x[0]), reverse=True)
    all_faces = np.concatenate([c[2] for c in valid_clusters])
    max_angle = max(c[1] for c in valid_clusters)
    area_50 = float(areas[all_faces].sum())
    area_65 = float(areas[all_faces[angles[all_faces] >= th.overhang_severe_deg]].sum())
    area_ratio = area_50 / max(float(mesh.area), 1e-6)

    top_bboxes = [_faces_bbox(mesh, c[2]) for c in valid_clusters[:8]]
    severity = "P0" if (max_angle >= 70.0 and area_65 >= 15.0) else ("P1" if max_angle >= th.overhang_severe_deg else "P2")

    return _build_item(
        feat_id="feat_f01_overhang",
        feat_type="F01_OVERHANG",
        severity=severity,
        summary=f"最大悬垂角 {max_angle:.1f}°，>{th.overhang_warn_deg:.0f}° 区域共 {len(valid_clusters)} 处（{area_50:.1f} mm²，占比 {area_ratio*100:.1f}%）",
        metrics={
            "max_overhang_deg": round(max_angle, 1),
            "area_above_warn_mm2": round(area_50, 2),
            "area_above_severe_mm2": round(area_65, 2),
            "area_ratio_pct": round(area_ratio * 100.0, 2),
            "cluster_count": len(valid_clusters),
        },
        render=RenderSpec(
            primitive="face_highlight_and_bbox",
            color=FEATURE_CATALOG["F01_OVERHANG"]["color"],
            bbox=top_bboxes[0],
            bboxes=top_bboxes,
            face_indices=_cap_indices(all_faces),
            camera_hint=_make_camera_hint(top_bboxes[0]),
        ),
    )


def _detect_floating_islands(mesh: trimesh.Trimesh, th: FeatureThresholds) -> Optional[FeatureItem]:
    """Exact local Z-minima basin detection (handles both pointed tips & flat undersides)."""
    verts = mesh.vertices
    n_verts = len(verts)
    if n_verts == 0:
        return None

    edges = mesh.edges_unique
    if len(edges) == 0:
        return None

    u = edges[:, 0]
    v = edges[:, 1]
    zu = verts[u, 2]
    zv = verts[v, 2]

    # Build components of vertices connected by nearly-horizontal edges (|dz| < 0.05mm)
    flat_mask = np.abs(zu - zv) < 0.05
    fu, fv = u[flat_mask], v[flat_mask]
    if len(fu) > 0:
        graph = coo_matrix(
            (np.ones(len(fu) * 2, dtype=np.int8), (np.concatenate([fu, fv]), np.concatenate([fv, fu]))),
            shape=(n_verts, n_verts),
        )
        n_comp, comp_ids = connected_components(graph, directed=False)
    else:
        n_comp = n_verts
        comp_ids = np.arange(n_verts, dtype=np.int32)

    # A component is NOT a local Z-minimum if any non-flat edge leads to a strictly lower vertex
    has_lower_neighbor = np.zeros(n_comp, dtype=bool)
    non_flat = ~flat_mask
    nfu, nfv = u[non_flat], v[non_flat]
    nfzu, nfzv = zu[non_flat], zv[non_flat]

    u_higher = nfzu > nfzv + 0.02
    v_higher = nfzv > nfzu + 0.02
    has_lower_neighbor[comp_ids[nfu[u_higher]]] = True
    has_lower_neighbor[comp_ids[nfv[v_higher]]] = True

    # Component min Z
    comp_min_z = np.full(n_comp, np.inf, dtype=np.float64)
    np.minimum.at(comp_min_z, comp_ids, verts[:, 2])

    island_comps = np.where((~has_lower_neighbor) & (comp_min_z >= th.island_min_z_mm))[0]
    if len(island_comps) == 0:
        return None

    # Map each island component to its lowest representative point & face set
    island_vert_mask = np.isin(comp_ids, island_comps)
    island_verts = np.where(island_vert_mask)[0]
    if len(island_verts) == 0:
        return None

    # Representative point per component, filtering out stacked sub-parts resting on solid geometry below
    comp_points = []
    for cid in island_comps:
        c_verts = np.where(comp_ids == cid)[0]
        pts = verts[c_verts]
        center = pts.mean(axis=0)
        center[2] = pts[:, 2].min()
        comp_points.append((center, c_verts))

    # Downward raycast filter: if there is a solid face immediately below (<0.35mm) the basin,
    # it's a resting contact interface between sub-parts, not a mid-air floating island!
    if comp_points:
        origins = np.array([[p[0][0], p[0][1], p[0][2] - 0.03] for p in comp_points], dtype=np.float64)
        dirs = np.tile(np.array([[0.0, 0.0, -1.0]]), (len(origins), 1))
        try:
            locs, idx_ray, idx_tri = mesh.ray.intersects_location(
                ray_origins=origins, ray_directions=dirs, multiple_hits=False
            )
            resting = np.zeros(len(comp_points), dtype=bool)
            if len(idx_ray) > 0:
                dists = np.linalg.norm(locs - origins[idx_ray], axis=1)
                # Touching solid surface directly beneath (within 0.35mm) OR inside solid (ray hits downward-facing ceiling)
                hit_nz = mesh.face_normals[idx_tri, 2]
                is_supported = (dists <= 0.35) | (hit_nz < -0.1)
                resting[idx_ray[is_supported]] = True
            comp_points = [p for i, p in enumerate(comp_points) if not resting[i]]
        except Exception:
            pass

    if not comp_points:
        return None

    # Merge nearby basins spatially (within island_cluster_dist_mm)
    centers = np.array([p[0] for p in comp_points])
    spatial_groups = _cluster_points_spatial(centers, radius=th.island_cluster_dist_mm)

    bboxes: List[List[List[float]]] = []
    pins: List[List[float]] = []
    island_z_list: List[float] = []
    for grp in spatial_groups:
        grp_verts = np.concatenate([comp_points[idx][1] for idx in grp])
        grp_pts = verts[grp_verts]
        min_z = float(grp_pts[:, 2].min())
        pin = grp_pts.mean(axis=0)
        pin[2] = min_z
        pins.append([round(float(x), 2) for x in pin])
        bboxes.append(_points_bbox(grp_pts, pad=1.8))
        island_z_list.append(round(min_z, 2))

    # Sort by lowest Z (earliest printing failure)
    order = np.argsort(island_z_list)
    bboxes = [bboxes[i] for i in order[:15]]
    pins = [pins[i] for i in order[:15]]
    island_z_list = [island_z_list[i] for i in order[:15]]

    # Collect faces incident to island vertices for visual emphasis
    incident_faces = np.where(np.any(island_vert_mask[mesh.faces], axis=1))[0]

    return _build_item(
        feat_id="feat_f02_floating_island",
        feat_type="F02_FLOATING_ISLAND",
        severity="P0",
        summary=f"检测到 {len(spatial_groups)} 处无支撑悬垂孤岛，最低起始高度 Z={island_z_list[0]:.2f} mm（漏加支撑必打空气）",
        metrics={
            "island_count": len(spatial_groups),
            "lowest_z_mm": island_z_list[0],
            "island_z_levels_mm": island_z_list[:10],
        },
        render=RenderSpec(
            primitive="bbox_and_pin",
            color=FEATURE_CATALOG["F02_FLOATING_ISLAND"]["color"],
            bbox=bboxes[0],
            bboxes=bboxes,
            pin_points=pins,
            face_indices=_cap_indices(incident_faces, 15000),
            camera_hint=_make_camera_hint(bboxes[0], dist_scale=3.2),
        ),
    )


def _sample_faces_stratified(mesh: trimesh.Trimesh, max_samples: int = 2400) -> np.ndarray:
    """Stratified sampling: include smallest-area faces + uniform spatial coverage."""
    n = len(mesh.faces)
    if n <= max_samples:
        return np.arange(n, dtype=np.int32)
    rng = np.random.default_rng(42)
    half = max_samples // 2
    # Half uniform across faces, half weighted toward small-detail faces
    uniform_idx = rng.choice(n, size=half, replace=False)
    areas = mesh.area_faces
    small_order = np.argsort(areas)[: min(n, half * 3)]
    small_idx = rng.choice(small_order, size=min(half, len(small_order)), replace=False)
    return np.unique(np.concatenate([uniform_idx, small_idx])).astype(np.int32)


def _detect_thin_walls_and_narrow_gaps(
    mesh: trimesh.Trimesh, th: FeatureThresholds
) -> Tuple[Optional[FeatureItem], Optional[FeatureItem]]:
    """Use bidirectional raycasting from face centroids:
    - Inward ray (-normal) -> local wall thickness (F04_THIN_WALL_LOSS)
    - Outward ray (+normal) hitting opposing wall -> narrow gap / clearance (F05_NARROW_GAP)
    """
    sample_ids = _sample_faces_stratified(mesh, max_samples=2200)
    if len(sample_ids) == 0:
        return None, None

    centroids = mesh.triangles_center[sample_ids]
    normals = mesh.face_normals[sample_ids]
    eps = 1e-3

    # --- 1. Inward raycast -> wall thickness ---
    in_origins = centroids - normals * eps
    in_dirs = -normals

    thin_item: Optional[FeatureItem] = None
    try:
        locs, idx_ray, idx_tri = mesh.ray.intersects_location(
            ray_origins=in_origins,
            ray_directions=in_dirs,
            multiple_hits=False,
        )
        if len(idx_ray) > 0:
            dists = np.linalg.norm(locs - in_origins[idx_ray], axis=1)
            hit_normals = mesh.face_normals[idx_tri]
            ray_normals = normals[idx_ray]
            # Opposing inner wall has dot(n_origin, n_hit) < -0.25
            opposing = np.sum(hit_normals * ray_normals, axis=1) < -0.25
            valid = opposing & (dists > 0.02) & (dists <= th.thin_wall_warn_mm)
            if np.any(valid):
                thin_dists = dists[valid]
                thin_face_ids = sample_ids[idx_ray[valid]]
                thin_pts = centroids[idx_ray[valid]]

                min_t = float(thin_dists.min())
                p10_t = float(np.percentile(thin_dists, 10))
                micro_count = int(np.sum(thin_dists <= th.micro_feature_mm))
                thin_ratio = float(len(thin_dists)) / max(len(idx_ray), 1)

                groups = _cluster_points_spatial(thin_pts, radius=4.0)
                groups.sort(key=lambda g: len(g), reverse=True)
                bboxes = [_points_bbox(thin_pts[g], pad=1.2) for g in groups[:8]]

                # Expand face_indices by 1-ring adjacency for clearer highlighting
                thin_set = np.unique(thin_face_ids)
                severity = "P0" if min_t <= th.nozzle_diameter_mm * 1.05 else ("P1" if min_t <= 0.65 else "P2")
                thin_item = _build_item(
                    feat_id="feat_f04_thin_wall",
                    feat_type="F04_THIN_WALL_LOSS",
                    severity=severity,
                    summary=f"最薄局部壁厚 {min_t:.2f} mm（喷嘴 {th.nozzle_diameter_mm} mm），检测到 {len(groups)} 处薄壳/微小特征区（<{th.micro_feature_mm}mm 采样点 {micro_count} 处）",
                    metrics={
                        "min_thickness_mm": round(min_t, 3),
                        "p10_thickness_mm": round(p10_t, 3),
                        "thin_sample_ratio_pct": round(thin_ratio * 100.0, 1),
                        "micro_feature_hits": micro_count,
                        "cluster_count": len(groups),
                    },
                    render=RenderSpec(
                        primitive="face_highlight_and_bbox",
                        color=FEATURE_CATALOG["F04_THIN_WALL_LOSS"]["color"],
                        bbox=bboxes[0],
                        bboxes=bboxes,
                        face_indices=_cap_indices(thin_set),
                        camera_hint=_make_camera_hint(bboxes[0]),
                    ),
                )
    except Exception:
        thin_item = None

    # --- 2. Outward raycast -> narrow clearance gaps (hinges / tolerance holes) ---
    out_origins = centroids + normals * eps
    out_dirs = normals

    gap_item: Optional[FeatureItem] = None
    try:
        locs, idx_ray, idx_tri = mesh.ray.intersects_location(
            ray_origins=out_origins,
            ray_directions=out_dirs,
            multiple_hits=False,
        )
        if len(idx_ray) > 0:
            dists = np.linalg.norm(locs - out_origins[idx_ray], axis=1)
            hit_normals = mesh.face_normals[idx_tri]
            ray_normals = normals[idx_ray]
            # Faces directly facing each other across an air gap
            opposing = np.sum(hit_normals * ray_normals, axis=1) < -0.45
            valid = opposing & (dists >= th.narrow_gap_min_mm) & (dists <= th.narrow_gap_max_mm)
            if np.sum(valid) >= 2:
                gap_dists = dists[valid]
                gap_pts = (out_origins[idx_ray[valid]] + locs[valid]) / 2.0
                gap_faces = np.unique(np.concatenate([sample_ids[idx_ray[valid]], idx_tri[valid]]))

                groups = _cluster_points_spatial(gap_pts, radius=3.5)
                groups.sort(key=lambda g: len(g), reverse=True)
                bboxes = [_points_bbox(gap_pts[g], pad=1.2) for g in groups[:10]]
                pins = [[round(float(x), 2) for x in gap_pts[g].mean(axis=0)] for g in groups[:10]]

                min_gap = float(gap_dists.min())
                med_gap = float(np.median(gap_dists))
                severity = "P0" if min_gap <= 0.22 else "P1"

                gap_item = _build_item(
                    feat_id="feat_f05_narrow_gap",
                    feat_type="F05_NARROW_GAP",
                    severity=severity,
                    summary=f"检测到 {len(groups)} 处窄间隙/配合缝，最小间隙 {min_gap:.2f} mm（中位数 {med_gap:.2f} mm），存在自熔粘连风险",
                    metrics={
                        "min_gap_mm": round(min_gap, 3),
                        "median_gap_mm": round(med_gap, 3),
                        "gap_cluster_count": len(groups),
                        "gap_hit_count": int(len(gap_dists)),
                    },
                    render=RenderSpec(
                        primitive="bbox_and_pin",
                        color=FEATURE_CATALOG["F05_NARROW_GAP"]["color"],
                        bbox=bboxes[0],
                        bboxes=bboxes,
                        pin_points=pins,
                        face_indices=_cap_indices(gap_faces),
                        camera_hint=_make_camera_hint(bboxes[0]),
                    ),
                )
    except Exception:
        gap_item = None

    return thin_item, gap_item


def _extract_2d_footprint(mesh: trimesh.Trimesh, z_height: float = 0.25) -> Optional[Polygon | MultiPolygon]:
    """Slice mesh near the build plate and return shapely 2D footprint."""
    try:
        section = mesh.section(plane_origin=[0.0, 0.0, z_height], plane_normal=[0.0, 0.0, 1.0])
        if section is None:
            return None
        planar, to_3d = section.to_2D()
        # Recover exact XY world coordinates from 3D section entities instead of planar local frame
        polys = []
        for path_pts in section.discrete:
            if len(path_pts) >= 3:
                xy = path_pts[:, :2]
                poly = Polygon(xy)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if poly.area > 0.5:
                    polys.append(poly)
        if not polys:
            return None
        merged = unary_union(polys)
        return merged if not merged.is_empty else None
    except Exception:
        return None


def _detect_bed_warp_and_slender(
    mesh: trimesh.Trimesh, th: FeatureThresholds
) -> Tuple[Optional[FeatureItem], Optional[FeatureItem]]:
    """Detect F06_BED_WARP_RISK (base aspect ratio / sharp corners) & F07_TALL_SLENDER."""
    bmin, bmax = mesh.bounds
    dims = bmax - bmin
    height = float(dims[2])

    footprint = _extract_2d_footprint(mesh, z_height=min(0.25, max(0.05, height * 0.05)))
    if footprint is None or footprint.area < 0.5:
        # Fallback to vertices near Z=0
        low_verts = mesh.vertices[mesh.vertices[:, 2] <= 0.4, :2]
        if len(low_verts) >= 3:
            footprint = Polygon(low_verts).convex_hull
        else:
            return None, None

    hull = footprint.convex_hull
    mrr = hull.minimum_rotated_rectangle
    if not isinstance(mrr, Polygon):
        return None, None

    coords = np.array(mrr.exterior.coords)[:-1]
    e1 = float(np.linalg.norm(coords[1] - coords[0]))
    e2 = float(np.linalg.norm(coords[2] - coords[1]))
    base_len = max(e1, e2, 1e-3)
    base_wid = max(min(e1, e2), 1e-3)
    aspect_ratio = base_len / base_wid
    diag_span = math.hypot(base_len, base_wid)
    base_area = float(footprint.area)

    # Detect sharp convex corners on outer polygons
    sharp_corners: List[List[float]] = []
    poly_list = list(footprint.geoms) if isinstance(footprint, MultiPolygon) else [footprint]
    for poly in poly_list:
        simp = poly.simplify(0.45, preserve_topology=True)
        if not isinstance(simp, Polygon):
            continue
        pts = np.array(simp.exterior.coords)[:-1]
        m = len(pts)
        if m < 3:
            continue
        for i in range(m):
            p_prev = pts[(i - 1) % m]
            p_curr = pts[i]
            p_next = pts[(i + 1) % m]
            v1 = p_prev - p_curr
            v2 = p_next - p_curr
            n1, n2 = np.linalg.norm(v1), np.linalg.norm(v2)
            if n1 < 3.0 or n2 < 3.0:
                continue
            cos_ang = np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0)
            ang_deg = math.degrees(math.acos(cos_ang))
            # Check convex corner (CCW exterior -> cross(v2, v1) > 0)
            cross = v2[0] * v1[1] - v2[1] * v1[0]
            if cross > 0 and ang_deg <= th.sharp_corner_max_deg:
                sharp_corners.append([round(float(p_curr[0]), 2), round(float(p_curr[1]), 2), 0.25])

    obb_polyline = [[round(float(p[0]), 2), round(float(p[1]), 2), 0.25] for p in mrr.exterior.coords]

    warp_item: Optional[FeatureItem] = None
    has_warp_risk = (
        aspect_ratio >= th.warp_aspect_ratio_warn
        or base_len >= th.warp_span_warn_mm
        or (len(sharp_corners) >= 2 and base_len >= 55.0)
    )
    if has_warp_risk:
        severity = "P1" if (aspect_ratio >= 6.0 or base_len >= 130.0 or (len(sharp_corners) >= 4 and base_len >= 80.0)) else "P2"
        obb_bbox = [
            [round(float(coords[:, 0].min()), 2), round(float(coords[:, 1].min()), 2), 0.0],
            [round(float(coords[:, 0].max()), 2), round(float(coords[:, 1].max()), 2), min(5.0, height)],
        ]
        warp_item = _build_item(
            feat_id="feat_f06_bed_warp",
            feat_type="F06_BED_WARP_RISK",
            severity=severity,
            summary=f"底面长宽比 {aspect_ratio:.1f}:1（跨度 {base_len:.1f}×{base_wid:.1f} mm），检测到 {len(sharp_corners)} 处底面锐角/直角尖角",
            metrics={
                "base_length_mm": round(base_len, 2),
                "base_width_mm": round(base_wid, 2),
                "aspect_ratio": round(aspect_ratio, 2),
                "diagonal_span_mm": round(diag_span, 2),
                "first_layer_area_mm2": round(base_area, 2),
                "sharp_corner_count": len(sharp_corners),
            },
            render=RenderSpec(
                primitive="corners_and_obb",
                color=FEATURE_CATALOG["F06_BED_WARP_RISK"]["color"],
                bbox=obb_bbox,
                pin_points=sharp_corners[:20],
                polylines=[obb_polyline],
                camera_hint=_make_camera_hint(obb_bbox, dist_scale=1.8),
            ),
        )

    # --- F07 Tall & Slender ---
    slender_ratio = height / base_wid
    com = mesh.center_mass if mesh.is_watertight else mesh.centroid
    from shapely.geometry import Point
    com_pt = Point(float(com[0]), float(com[1]))
    com_inside = hull.contains(com_pt)
    com_margin = float(hull.exterior.distance(com_pt)) if com_inside else -float(hull.distance(com_pt))
    footprint_ratio = base_area / max(float(dims[0] * dims[1]), 1e-3)

    slender_item: Optional[FeatureItem] = None
    if slender_ratio >= th.slender_ratio_warn or not com_inside or (height >= 40.0 and footprint_ratio < 0.15):
        severity = "P0" if (slender_ratio >= th.slender_ratio_severe or not com_inside) else "P1"
        full_bbox = [
            [round(float(x), 2) for x in bmin],
            [round(float(x), 2) for x in bmax],
        ]
        plumb_line = [
            [round(float(com[0]), 2), round(float(com[1]), 2), round(float(com[2]), 2)],
            [round(float(com[0]), 2), round(float(com[1]), 2), 0.0],
        ]
        slender_item = _build_item(
            feat_id="feat_f07_tall_slender",
            feat_type="F07_TALL_SLENDER",
            severity=severity,
            summary=f"高宽比 {slender_ratio:.1f}:1（高 {height:.1f} mm / 底宽 {base_wid:.1f} mm），重心投影{'在底面内' if com_inside else '偏出底面！'}（边距 {com_margin:.1f} mm）",
            metrics={
                "height_mm": round(height, 2),
                "base_min_width_mm": round(base_wid, 2),
                "slender_ratio": round(slender_ratio, 2),
                "com_inside_base": bool(com_inside),
                "com_margin_mm": round(com_margin, 2),
                "base_footprint_ratio_pct": round(footprint_ratio * 100.0, 1),
            },
            render=RenderSpec(
                primitive="slender_guide",
                color=FEATURE_CATALOG["F07_TALL_SLENDER"]["color"],
                bbox=full_bbox,
                polylines=[plumb_line, obb_polyline],
                pin_points=[[round(float(com[0]), 2), round(float(com[1]), 2), round(float(com[2]), 2)]],
                camera_hint=_make_camera_hint(full_bbox, dist_scale=1.9),
            ),
        )

    return warp_item, slender_item


def _detect_shallow_dome(mesh: trimesh.Trimesh, th: FeatureThresholds) -> Optional[FeatureItem]:
    """Detect upward shallow-slope surfaces prone to stair-stepping (F08)."""
    normals = mesh.face_normals
    areas = mesh.area_faces
    face_z = mesh.triangles_center[:, 2]

    up_mask = (normals[:, 2] > 0.0) & (face_z > 1.0)
    if not np.any(up_mask):
        return None

    slope_deg = np.full(len(mesh.faces), 90.0, dtype=np.float64)
    slope_deg[up_mask] = np.degrees(np.arccos(np.clip(normals[up_mask, 2], 0.0, 1.0)))

    dome_faces = np.where((slope_deg >= th.dome_min_slope_deg) & (slope_deg <= th.dome_max_slope_deg))[0]
    if len(dome_faces) == 0:
        return None

    clusters = _cluster_faces_by_adjacency(mesh, dome_faces)
    valid = [(float(areas[c].sum()), c) for c in clusters if float(areas[c].sum()) >= th.dome_min_area_mm2]
    if not valid:
        return None

    valid.sort(key=lambda x: x[0], reverse=True)
    all_faces = np.concatenate([v[1] for v in valid])
    total_area = sum(v[0] for v in valid)
    bboxes = [_faces_bbox(mesh, v[1]) for v in valid[:6]]
    severity = "P1" if total_area >= 200.0 else "P2"

    return _build_item(
        feat_id="feat_f08_shallow_dome",
        feat_type="F08_SHALLOW_DOME",
        severity=severity,
        summary=f"检测到 {len(valid)} 处浅斜面穹顶（倾角 {th.dome_min_slope_deg:.0f}°~{th.dome_max_slope_deg:.0f}°，面积 {total_area:.1f} mm²），常规层高易出明显等高线台阶",
        metrics={
            "shallow_area_mm2": round(total_area, 2),
            "cluster_count": len(valid),
            "slope_range_deg": [th.dome_min_slope_deg, th.dome_max_slope_deg],
        },
        render=RenderSpec(
            primitive="face_highlight_and_bbox",
            color=FEATURE_CATALOG["F08_SHALLOW_DOME"]["color"],
            bbox=bboxes[0],
            bboxes=bboxes,
            face_indices=_cap_indices(all_faces),
            camera_hint=_make_camera_hint(bboxes[0]),
        ),
    )


def _detect_micro_relief(mesh: trimesh.Trimesh, th: FeatureThresholds) -> Optional[FeatureItem]:
    """Detect embossed/debossed text or fine micro-relief sitting on top horizontal planes (F09)."""
    normals = mesh.face_normals
    areas = mesh.area_faces
    centers = mesh.triangles_center

    top_flat = np.where((normals[:, 2] > 0.985) & (centers[:, 2] > 1.0))[0]
    if len(top_flat) < 10:
        return None

    # Bin top flat faces by Z (0.2mm bins) to find major plateau planes
    z_vals = centers[top_flat, 2]
    z_bins = np.round(z_vals / 0.2) * 0.2
    unique_z, inv = np.unique(z_bins, return_inverse=True)
    bin_areas = np.zeros(len(unique_z), dtype=np.float64)
    np.add.at(bin_areas, inv, areas[top_flat])

    major_planes = unique_z[bin_areas >= 80.0]
    if len(major_planes) == 0:
        return None

    # Look for dense small-area step/top faces within [z0 - 2.5, z0 + 2.5] excluding the plateau itself
    edge_lens = mesh.edges_unique_length
    face_small = areas < 1.2
    relief_candidates = []
    for zp in major_planes:
        near_band = (
            face_small
            & (centers[:, 2] >= zp - th.relief_max_height_mm)
            & (centers[:, 2] <= zp + th.relief_max_height_mm)
            & (np.abs(centers[:, 2] - zp) >= th.relief_min_height_mm * 0.5)
        )
        idx = np.where(near_band)[0]
        if len(idx) >= 35:
            relief_candidates.append(idx)

    if not relief_candidates:
        return None

    all_relief = np.unique(np.concatenate(relief_candidates))
    pts = centers[all_relief]
    groups = _cluster_points_spatial(pts, radius=4.5)
    valid_groups = [g for g in groups if len(g) >= 25]
    if not valid_groups:
        return None

    valid_groups.sort(key=lambda g: len(g), reverse=True)
    bboxes = [_points_bbox(pts[g], pad=1.0) for g in valid_groups[:6]]
    kept_faces = np.concatenate([all_relief[g] for g in valid_groups[:6]])

    return _build_item(
        feat_id="feat_f09_micro_relief",
        feat_type="F09_MICRO_RELIEF",
        severity="P1",
        summary=f"检测到 {len(valid_groups)} 处顶面浅浮雕/凹凸精细特征区（共 {len(kept_faces)} 个微面片），注意关闭熨烫防止抹平",
        metrics={
            "relief_zone_count": len(valid_groups),
            "micro_face_count": int(len(kept_faces)),
        },
        render=RenderSpec(
            primitive="face_highlight_and_bbox",
            color=FEATURE_CATALOG["F09_MICRO_RELIEF"]["color"],
            bbox=bboxes[0],
            bboxes=bboxes,
            face_indices=_cap_indices(kept_faces),
            camera_hint=_make_camera_hint(bboxes[0]),
        ),
    )


def _detect_complex_detail(mesh: trimesh.Trimesh, th: FeatureThresholds) -> Optional[FeatureItem]:
    """Detect dense micro-texture / high-curvature short edges / porous lattice (F10)."""
    edge_lens = mesh.edges_unique_length
    if len(edge_lens) == 0:
        return None
    short_ratio = float(np.mean(edge_lens < th.short_edge_mm))
    adj_angles = mesh.face_adjacency_angles
    high_curv_ratio = float(np.mean(adj_angles > math.radians(25.0))) if len(adj_angles) > 0 else 0.0

    # Topological genus for watertight mesh (porous/lattice indicator)
    genus = 0
    if mesh.is_watertight:
        euler = int(mesh.euler_number)
        genus = max(0, (2 - euler) // 2)

    if short_ratio < th.complex_short_edge_ratio and genus < 5:
        return None

    # Locate faces with small area & sharp neighbor curvature
    areas = mesh.area_faces
    high_curv_faces = np.zeros(len(mesh.faces), dtype=bool)
    if len(adj_angles) > 0:
        sharp_pairs = mesh.face_adjacency[adj_angles > math.radians(30.0)]
        if len(sharp_pairs) > 0:
            high_curv_faces[sharp_pairs.reshape(-1)] = True

    detail_faces = np.where(high_curv_faces & (areas < 0.8))[0]
    if len(detail_faces) < 40 and genus < 5:
        return None

    if len(detail_faces) >= 40:
        pts = mesh.triangles_center[detail_faces]
        # Subsample for fast spatial clustering if huge
        sub = np.arange(0, len(pts), max(1, len(pts) // 2000))
        groups = _cluster_points_spatial(pts[sub], radius=6.0)
        groups.sort(key=lambda g: len(g), reverse=True)
        bboxes = [_points_bbox(pts[sub[g]], pad=1.0) for g in groups[:5]]
    else:
        bmin, bmax = mesh.bounds
        bboxes = [[[round(float(x), 2) for x in bmin], [round(float(x), 2) for x in bmax]]]

    severity = "P1" if (genus >= 10 or (short_ratio >= 0.45 and high_curv_ratio >= 0.25)) else "P2"
    return _build_item(
        feat_id="feat_f10_complex_detail",
        feat_type="F10_COMPLEX_DETAIL",
        severity=severity,
        summary=f"短边占比 {short_ratio*100:.1f}%（<{th.short_edge_mm}mm）、高曲率边占比 {high_curv_ratio*100:.1f}%，拓扑孔洞数(Genus)={genus}",
        metrics={
            "short_edge_ratio_pct": round(short_ratio * 100.0, 1),
            "high_curvature_ratio_pct": round(high_curv_ratio * 100.0, 1),
            "topological_genus": genus,
            "detail_face_count": int(len(detail_faces)),
        },
        render=RenderSpec(
            primitive="face_highlight_and_bbox",
            color=FEATURE_CATALOG["F10_COMPLEX_DETAIL"]["color"],
            bbox=bboxes[0],
            bboxes=bboxes,
            face_indices=_cap_indices(detail_faces, 25000) if len(detail_faces) > 0 else None,
            camera_hint=_make_camera_hint(bboxes[0]),
        ),
    )


def _detect_smooth_and_vase(mesh: trimesh.Trimesh, th: FeatureThresholds) -> Optional[FeatureItem]:
    """Detect large smooth seam-exposed side surfaces & vase-mode topology compatibility (F14)."""
    normals = mesh.face_normals
    areas = mesh.area_faces
    bmin, bmax = mesh.bounds
    height = float(bmax[2] - bmin[2])

    # Check vase-mode compatibility by slicing at 10 heights
    vase_compatible = False
    if height >= 12.0:
        zs = np.linspace(height * 0.12, height * 0.88, 10)
        single_loop_ok = 0
        for z in zs:
            try:
                sec = mesh.section(plane_origin=[0.0, 0.0, float(z)], plane_normal=[0.0, 0.0, 1.0])
                if sec is not None and len(sec.discrete) == 1:
                    single_loop_ok += 1
            except Exception:
                pass
        vase_compatible = single_loop_ok == len(zs)

    # Identify smooth side faces (low dihedral angle between adjacent side faces)
    side_mask = np.abs(normals[:, 2]) < 0.65
    sharp_face = np.zeros(len(mesh.faces), dtype=bool)
    if len(mesh.face_adjacency_angles) > 0:
        adj = mesh.face_adjacency
        both_side = side_mask[adj[:, 0]] & side_mask[adj[:, 1]]
        sharp_pairs = adj[both_side & (mesh.face_adjacency_angles > math.radians(22.0))]
        if len(sharp_pairs) > 0:
            sharp_face[sharp_pairs.reshape(-1)] = True

    smooth_side = np.where(side_mask & (~sharp_face))[0]
    smooth_area = float(areas[smooth_side].sum()) if len(smooth_side) > 0 else 0.0
    side_total = float(areas[side_mask].sum()) if np.any(side_mask) else 1.0
    smooth_ratio = smooth_area / max(side_total, 1e-3)

    if smooth_area < th.smooth_area_min_mm2 and not vase_compatible:
        return None
    if smooth_ratio < 0.45 and not vase_compatible:
        return None

    bbox = _faces_bbox(mesh, smooth_side) if len(smooth_side) > 0 else [
        [round(float(x), 2) for x in bmin],
        [round(float(x), 2) for x in bmax],
    ]
    vase_text = "；拓扑满足单连通螺旋花瓶模式" if vase_compatible else ""
    return _build_item(
        feat_id="feat_f14_smooth_vase",
        feat_type="F14_SMOOTH_SEAM_VASE",
        severity="INFO" if not vase_compatible else "P2",
        summary=f"光滑侧曲面面积 {smooth_area:.1f} mm²（占侧面 {smooth_ratio*100:.0f}%，无锐棱藏缝）{vase_text}",
        metrics={
            "smooth_side_area_mm2": round(smooth_area, 2),
            "smooth_side_ratio_pct": round(smooth_ratio * 100.0, 1),
            "vase_mode_compatible": vase_compatible,
        },
        render=RenderSpec(
            primitive="face_highlight",
            color=FEATURE_CATALOG["F14_SMOOTH_SEAM_VASE"]["color"],
            bbox=bbox,
            face_indices=_cap_indices(smooth_side, 25000) if len(smooth_side) > 0 else None,
            camera_hint=_make_camera_hint(bbox, dist_scale=1.9),
        ),
    )


def analyze_mesh(normalized: NormalizedModel, thresholds: FeatureThresholds) -> List[FeatureItem]:
    """Run all Fast Channel A geometric detectors on the normalized mesh."""
    mesh = normalized.mesh
    features: List[FeatureItem] = []

    overhang = _detect_overhangs(mesh, thresholds)
    if overhang:
        features.append(overhang)

    island = _detect_floating_islands(mesh, thresholds)
    if island:
        features.append(island)

    thin_wall, narrow_gap = _detect_thin_walls_and_narrow_gaps(mesh, thresholds)
    if thin_wall:
        features.append(thin_wall)
    if narrow_gap:
        features.append(narrow_gap)

    warp, slender = _detect_bed_warp_and_slender(mesh, thresholds)
    if warp:
        features.append(warp)
    if slender:
        features.append(slender)

    dome = _detect_shallow_dome(mesh, thresholds)
    if dome:
        features.append(dome)

    relief = _detect_micro_relief(mesh, thresholds)
    if relief:
        features.append(relief)

    complex_det = _detect_complex_detail(mesh, thresholds)
    if complex_det:
        features.append(complex_det)

    smooth_vase = _detect_smooth_and_vase(mesh, thresholds)
    if smooth_vase:
        features.append(smooth_vase)

    return features
