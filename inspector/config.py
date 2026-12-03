"""Configuration, slicer auto-discovery, and feature thresholds."""

from __future__ import annotations

import os
import platform
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


def is_frozen_app() -> bool:
    return bool(getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"))


def _resolve_resource_root() -> Path:
    if is_frozen_app():
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent.parent


def _resolve_data_root() -> Path:
    env_data = os.environ.get("MFI_DATA_DIR")
    if env_data:
        return Path(env_data).expanduser().resolve()
    if is_frozen_app():
        sys_name = platform.system()
        if sys_name == "Darwin":
            base = Path.home() / "Library" / "Application Support" / "ModelFeatureInspector"
        elif sys_name == "Windows":
            base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ModelFeatureInspector"
        else:
            base = Path.home() / ".local" / "share" / "ModelFeatureInspector"
        base.mkdir(parents=True, exist_ok=True)
        return base
    return Path(__file__).resolve().parent.parent / "data"


PROJECT_ROOT = _resolve_resource_root()
DATA_DIR = _resolve_data_root()
JOBS_DIR = DATA_DIR / "jobs"
REVIEWS_DIR = DATA_DIR / "reviews"
CACHE_DIR = DATA_DIR / "cache"
PROFILES_DIR = PROJECT_ROOT / "profiles"
SAMPLES_DIR = PROJECT_ROOT / "samples"
WEB_DIR = PROJECT_ROOT / "web"


@dataclass
class SlicerDiscovery:
    name: str
    binary: Optional[Path]
    profiles_root: Optional[Path]
    vendor_dir: Optional[Path]


@dataclass
class FeatureThresholds:
    # F01 Overhang
    overhang_warn_deg: float = 50.0
    overhang_severe_deg: float = 65.0
    overhang_min_cluster_area_mm2: float = 8.0

    # F02 Floating island
    island_min_z_mm: float = 0.6
    island_cluster_dist_mm: float = 3.0

    # F03 Bridge span
    bridge_warn_mm: float = 10.0
    bridge_severe_mm: float = 25.0

    # F04 Thin wall & micro features
    nozzle_diameter_mm: float = 0.4
    thin_wall_warn_mm: float = 0.85
    micro_feature_mm: float = 0.50

    # F05 Narrow gap / clearance / print-in-place hinge
    narrow_gap_min_mm: float = 0.05
    narrow_gap_max_mm: float = 0.45

    # F06 Bed warp risk
    warp_aspect_ratio_warn: float = 4.0
    warp_span_warn_mm: float = 100.0
    sharp_corner_max_deg: float = 98.0

    # F07 Tall slender
    slender_ratio_warn: float = 6.0
    slender_ratio_severe: float = 12.0

    # F08 Shallow dome (stair-stepping)
    dome_min_slope_deg: float = 2.0
    dome_max_slope_deg: float = 22.0
    dome_min_area_mm2: float = 40.0

    # F09 Micro relief / embossed-debossed text
    relief_min_height_mm: float = 0.15
    relief_max_height_mm: float = 2.5

    # F10 Complex surface / porous
    short_edge_mm: float = 0.5
    complex_short_edge_ratio: float = 0.25

    # F11 Section jump (Benchy hull line / gloss shift)
    section_jump_ratio_warn: float = 1.0  # >=100% jump across <=3 layers
    layer_time_jump_ratio_warn: float = 1.0

    # F12 Small layer time tip
    small_layer_time_s: float = 6.0
    small_layer_min_consecutive: int = 5
    small_layer_max_radius_mm: float = 3.5

    # F13 Stringing travel / multicolor
    travel_cross_island_warn: int = 30
    travel_min_dist_mm: float = 4.0

    # F14 Smooth surface seam / vase
    smooth_area_min_mm2: float = 200.0


@dataclass
class AppConfig:
    bed_size_mm: tuple[float, float, float] = (270.0, 270.0, 270.0)
    layer_height_mm: float = 0.20
    slicer_timeout_s: int = 90
    max_slicer_workers: int = 2
    thresholds: FeatureThresholds = field(default_factory=FeatureThresholds)


def discover_slicer() -> SlicerDiscovery:
    """Auto-discover installed Snapmaker Orca / OrcaSlicer / BambuStudio CLI."""
    env_bin = os.environ.get("MFI_SLICER_BIN")
    if env_bin:
        p = Path(env_bin)
        if p.exists():
            res = p.parent.parent / "Resources" / "profiles"
            return SlicerDiscovery(
                name=p.stem,
                binary=p,
                profiles_root=res if res.exists() else None,
                vendor_dir=(res / "Snapmaker") if (res / "Snapmaker").exists() else None,
            )

    if platform.system() == "Windows":
        prog_files = [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
            Path(os.environ.get("LOCALAPPDATA", "")),
        ]
        win_candidates = [
            ("Snapmaker Orca", "Snapmaker Orca", ("snapmaker-orca.exe", "Snapmaker_Orca.exe", "Snapmaker Orca.exe"), "Snapmaker"),
            ("OrcaSlicer", "OrcaSlicer", ("orca-slicer.exe", "OrcaSlicer.exe"), "BBL"),
            ("BambuStudio", "Bambu Studio", ("bambu-studio.exe", "BambuStudio.exe"), "BBL"),
        ]
        for base in prog_files:
            if not str(base) or not base.exists():
                continue
            for name, folder, exes, vendor in win_candidates:
                app_dir = base / folder
                if not app_dir.exists():
                    continue
                for exe_name in exes:
                    binary = app_dir / exe_name
                    if binary.exists():
                        prof_root = app_dir / "resources" / "profiles"
                        vendor_dir = prof_root / vendor if prof_root.exists() else None
                        return SlicerDiscovery(
                            name=name,
                            binary=binary,
                            profiles_root=prof_root if prof_root.exists() else None,
                            vendor_dir=vendor_dir if (vendor_dir and vendor_dir.exists()) else None,
                        )

    candidates = [
        (
            "Snapmaker Orca",
            Path("/Applications/Snapmaker Orca.app/Contents/MacOS/Snapmaker_Orca"),
            Path("/Applications/Snapmaker Orca.app/Contents/Resources/profiles"),
            "Snapmaker",
        ),
        (
            "Snapmaker Orca 2",
            Path("/Applications/Snapmaker Orca 2.app/Contents/MacOS/Snapmaker_Orca"),
            Path("/Applications/Snapmaker Orca 2.app/Contents/Resources/profiles"),
            "Snapmaker",
        ),
        (
            "OrcaSlicer",
            Path("/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer"),
            Path("/Applications/OrcaSlicer.app/Contents/Resources/profiles"),
            "BBL",
        ),
        (
            "BambuStudio",
            Path("/Applications/BambuStudio.app/Contents/MacOS/BambuStudio"),
            Path("/Applications/BambuStudio.app/Contents/Resources/profiles"),
            "BBL",
        ),
    ]

    for name, binary, prof_root, vendor in candidates:
        if binary.exists():
            vendor_dir = prof_root / vendor if prof_root.exists() else None
            return SlicerDiscovery(
                name=name,
                binary=binary,
                profiles_root=prof_root if prof_root.exists() else None,
                vendor_dir=vendor_dir if (vendor_dir and vendor_dir.exists()) else None,
            )

    for cli_name in ("snapmaker-orca", "orca-slicer", "bambu-studio"):
        found = shutil.which(cli_name)
        if found:
            return SlicerDiscovery(name=cli_name, binary=Path(found), profiles_root=None, vendor_dir=None)

    return SlicerDiscovery(name="none", binary=None, profiles_root=None, vendor_dir=None)
