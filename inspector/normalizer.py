"""Model loading (STL/3MF/OBJ) and unified Bed Coordinate Normalization."""

from __future__ import annotations

import hashlib
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple
from xml.etree import ElementTree as ET

import numpy as np
import trimesh

from .schema import BedTransform, ModelInfo


@dataclass
class NormalizedModel:
    mesh: trimesh.Trimesh
    stl_path: Path
    info: ModelInfo
    source_path: Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _detect_3mf_multicolor(path: Path) -> bool:
    """Detect whether a 3MF contains multi-extruder / paint-color attributes."""
    if path.suffix.lower() != ".3mf":
        return False
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            for name in names:
                low = name.lower()
                if low.endswith(".model"):
                    data = zf.read(name)
                    if b"paint_color" in data or b"mmu_segmentation" in data or b"extruder" in data:
                        return True
                if "model_settings.config" in low:
                    data = zf.read(name).decode("utf-8", errors="ignore")
                    if 'key="extruder"' in data:
                        # check if more than 1 distinct extruder value exists
                        try:
                            root = ET.fromstring(data)
                            extruders = {
                                el.attrib.get("value")
                                for el in root.iter("metadata")
                                if el.attrib.get("key") == "extruder"
                            }
                            if len(extruders) > 1:
                                return True
                        except Exception:
                            pass
    except Exception:
        return False
    return False


def load_and_normalize(
    input_path: Path,
    output_dir: Path,
    job_id: str,
    bed_size_mm: Tuple[float, float, float] = (270.0, 270.0, 270.0),
) -> NormalizedModel:
    """Load STL/3MF/OBJ, drop to Z=0, center on build plate, and save binary STL.

    Why binary STL for both Slicer CLI and Three.js?
    - Exact Z-up millimeter coordinates with zero glTF Y-up swizzling.
    - Triangle order is preserved 1-to-1 so `face_indices` highlight the exact
      triangles in Three.js without re-indexing drift.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    file_hash = sha256_file(input_path)
    is_multicolor = _detect_3mf_multicolor(input_path)

    loaded = trimesh.load(str(input_path), force=None)
    submesh_count = 1

    if isinstance(loaded, trimesh.Scene):
        geoms = [
            g for g in loaded.dump(concatenate=False)
            if isinstance(g, trimesh.Trimesh) and len(g.faces) > 0
        ]
        if not geoms:
            raise ValueError(f"Model contains no valid triangle meshes: {input_path.name}")
        submesh_count = len(geoms)
        mesh = trimesh.util.concatenate(geoms) if len(geoms) > 1 else geoms[0]
    elif isinstance(loaded, trimesh.Trimesh):
        mesh = loaded.copy()
    else:
        raise ValueError(f"Unsupported geometry type from {input_path.name}: {type(loaded)}")

    if len(mesh.faces) == 0:
        raise ValueError(f"Empty mesh: {input_path.name}")

    # Clean degenerate faces without scrambling topology unnecessarily
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.remove_unreferenced_vertices()

    bounds = mesh.bounds  # [[minx, miny, minz], [maxx, maxy, maxz]]
    center_xy = (bounds[0, :2] + bounds[1, :2]) / 2.0
    target_xy = np.array([bed_size_mm[0] / 2.0, bed_size_mm[1] / 2.0], dtype=np.float64)

    tx = float(target_xy[0] - center_xy[0])
    ty = float(target_xy[1] - center_xy[1])
    tz = float(-bounds[0, 2])  # Drop to Z=0

    mesh.apply_translation([tx, ty, tz])

    # Export canonical binary STL so slicer CLI & Three.js share identical coordinates and face order
    stl_path = output_dir / "normalized.stl"
    mesh.export(str(stl_path), file_type="stl")

    # Reload or keep exact bounds after float32 STL quantization for bit-exact consistency
    new_bounds = mesh.bounds
    dims = (new_bounds[1] - new_bounds[0]).tolist()

    vol = float(abs(mesh.volume)) if mesh.is_watertight else 0.0

    info = ModelInfo(
        filename=input_path.name,
        sha256=file_hash,
        normalized_stl_url=f"/api/jobs/{job_id}/normalized.stl",
        triangle_count=int(len(mesh.faces)),
        vertex_count=int(len(mesh.vertices)),
        submesh_count=submesh_count,
        is_watertight=bool(mesh.is_watertight),
        is_multicolor_3mf=is_multicolor,
        volume_mm3=round(vol, 2),
        surface_area_mm2=round(float(mesh.area), 2),
        bed_transform=BedTransform(tx=round(tx, 4), ty=round(ty, 4), tz=round(tz, 4), bed_size=list(bed_size_mm)),
        bbox_min=[round(float(v), 3) for v in new_bounds[0]],
        bbox_max=[round(float(v), 3) for v in new_bounds[1]],
        dimensions_mm=[round(float(v), 3) for v in dims],
    )

    return NormalizedModel(
        mesh=mesh,
        stl_path=stl_path,
        info=info,
        source_path=input_path,
    )
