"""Generate synthetic multi-feature 3D benchmark STL samples for testing & demos."""

from __future__ import annotations

from pathlib import Path
import numpy as np
import trimesh


def build_benchmark_combo(out_path: Path) -> Path:
    """Create a single composite torture test containing multiple target features:
    - Large sharp-corner base plate (F06)
    - Long unsupported horizontal bridge (F03 + F01)
    - Floating island hanging knob (F02)
    - Ultra-thin 0.32mm wall fin that classic 0.4mm slicing swallows (F04)
    - Narrow 0.25mm tolerance gap slot (F05)
    - Sharp tall needle cone tip with tiny layer time (F12)
    - Cross-section jump shelf (F11)
    - Shallow spherical dome cap (F08)
    - Twin stringing towers for cross-island travel (F13)
    """
    parts = []

    # 1. Base plate (64 x 28 x 4 mm, sharp 90-deg corners)
    base = trimesh.creation.box(extents=[64.0, 28.0, 4.0])
    base.apply_translation([0.0, 0.0, 2.0])
    parts.append(base)

    # 2. Two bridge pillars + 28mm horizontal bridge span at Z=16..19
    p_left = trimesh.creation.box(extents=[8.0, 12.0, 16.0])
    p_left.apply_translation([-18.0, 0.0, 12.0])
    p_right = trimesh.creation.box(extents=[8.0, 12.0, 16.0])
    p_right.apply_translation([18.0, 0.0, 12.0])
    bridge = trimesh.creation.box(extents=[44.0, 10.0, 3.0])
    bridge.apply_translation([0.0, 0.0, 18.5])
    parts.extend([p_left, p_right, bridge])

    # 3. Floating island hanging downward from right side at Z=11 (no support underneath!)
    arm = trimesh.creation.box(extents=[12.0, 6.0, 3.0])
    arm.apply_translation([26.0, 0.0, 18.5])
    island_drop = trimesh.creation.box(extents=[5.0, 5.0, 8.0])
    island_drop.apply_translation([30.0, 0.0, 14.0])  # bottom face floating at Z=10.0!
    parts.extend([arm, island_drop])

    # 4. Ultra-thin wall fin (0.30 mm thick, 14 mm tall) — will trigger F04 & sliced-away diff!
    thin_fin = trimesh.creation.box(extents=[0.30, 12.0, 14.0])
    thin_fin.apply_translation([-27.0, 0.0, 11.0])
    parts.append(thin_fin)

    # 5. Narrow gap pair (two blocks separated by 0.25mm clearance slot) — triggers F05!
    g_a = trimesh.creation.box(extents=[6.0, 10.0, 10.0])
    g_a.apply_translation([-6.125, -8.5, 9.0])
    g_b = trimesh.creation.box(extents=[6.0, 10.0, 10.0])
    g_b.apply_translation([0.125, -8.5, 9.0])  # gap between -3.125 and -2.875 = 0.25mm!
    parts.extend([g_a, g_b])

    # 6. Sharp conical tip (tiny layer time at top) — triggers F12!
    cone = trimesh.creation.cone(radius=3.5, height=16.0, sections=24)
    cone.apply_translation([-18.0, 0.0, 20.0])
    parts.append(cone)

    # 7. Second isolated tall pin for cross-island travel — triggers F13!
    pin2 = trimesh.creation.cylinder(radius=2.2, height=15.0, sections=20)
    pin2.apply_translation([18.0, 0.0, 27.5])
    parts.append(pin2)

    # 8. Shallow dome cap on top of bridge center — triggers F08!
    dome = trimesh.creation.icosphere(subdivisions=3, radius=8.0)
    dome.apply_scale([1.0, 1.0, 0.35])  # flattened shallow dome (gentle top slope)
    dome.apply_translation([0.0, 0.0, 20.0])
    parts.append(dome)

    combo = trimesh.util.concatenate(parts)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    combo.export(str(out_path), file_type="stl")
    return out_path


def build_slender_tower(out_path: Path) -> Path:
    """Create a 16:1 slender cylinder to test F07_TALL_SLENDER & F14_SMOOTH_SEAM_VASE."""
    cyl = trimesh.creation.cylinder(radius=3.0, height=96.0, sections=48)
    cyl.apply_translation([0.0, 0.0, 48.0])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cyl.export(str(out_path), file_type="stl")
    return out_path


def build_multicolor_tiles(out_path: Path) -> Path:
    """Create a multi-part .3mf (4 tiles with recessed top micro-detail + multi-extruder metadata)
    to test .3mf loading, F13 multi-island travel + multicolor detection, and F06 sharp corners."""
    import zipfile

    scene = trimesh.Scene()
    offsets = [(-18.0, -14.0), (18.0, -14.0), (-18.0, 14.0), (18.0, 14.0)]
    for idx, (ox, oy) in enumerate(offsets):
        tile = trimesh.creation.box(extents=[22.0, 16.0, 10.0])
        tile.apply_translation([ox, oy, 5.0])
        scene.add_geometry(tile, node_name=f"tile_{idx+1}")
        # Small raised emblem on top of each tile
        emblem = trimesh.creation.cylinder(radius=2.5, height=1.2, sections=16)
        emblem.apply_translation([ox, oy, 10.6])
        scene.add_geometry(emblem, node_name=f"emblem_{idx+1}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    scene.export(str(out_path), file_type="3mf")

    # Inject Bambu/Orca-style multi-extruder model_settings.config metadata into the 3MF archive
    model_settings = """<?xml version="1.0" encoding="UTF-8"?>
<config>
  <object id="1">
    <metadata key="name" value="tile_1"/>
    <metadata key="extruder" value="1"/>
  </object>
  <object id="2">
    <metadata key="name" value="emblem_1"/>
    <metadata key="extruder" value="2"/>
  </object>
</config>
"""
    with zipfile.ZipFile(out_path, "a", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Metadata/model_settings.config", model_settings)

    return out_path


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    p1 = build_benchmark_combo(root / "benchmark_combo.stl")
    p2 = build_slender_tower(root / "slender_tower_16to1.stl")
    p3 = build_multicolor_tiles(root / "multicolor_tiles.3mf")
    print("Generated:", p1, p2, p3)
