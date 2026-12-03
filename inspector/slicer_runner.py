"""Channel B (Deep): Headless Slicer CLI Wrapper (Snapmaker Orca / OrcaSlicer / BambuStudio).

Uses pinned, versioned baseline profiles stored in `profiles/` so every inspected model
is evaluated under an identical ruler (0.4mm nozzle, 0.20mm layer height, no support,
no arc fitting), with `--arrange 0 --orient 0` keeping coordinates bit-aligned to
`normalized.stl`.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import PROFILES_DIR, SlicerDiscovery, discover_slicer


@dataclass
class FlattenedProfiles:
    profile_id: str
    machine_json: Path
    process_json: Path
    filament_json: Path
    bed_size_mm: Tuple[float, float, float]


@dataclass
class SliceResult:
    ok: bool
    engine: str
    profile_id: str
    elapsed_ms: int
    gcode_path: Optional[Path] = None
    slice_info_xml: Optional[str] = None
    stdout: str = ""
    stderr: str = ""
    error: Optional[str] = None


def _parse_bed_size(machine_cfg: Dict[str, Any]) -> Tuple[float, float, float]:
    area = machine_cfg.get("printable_area")
    height = float(machine_cfg.get("printable_height", 270.0))
    if isinstance(area, list) and area:
        xs, ys = [], []
        for pt in area:
            if isinstance(pt, str) and "x" in pt:
                x_s, y_s = pt.split("x", 1)
                xs.append(float(x_s))
                ys.append(float(y_s))
        if xs and ys:
            return (max(xs) - min(xs), max(ys) - min(ys), height)
    return (270.0, 270.0, height)


def prepare_baseline_profiles(
    discovery: SlicerDiscovery,
    material: str = "PLA",
) -> Optional[FlattenedProfiles]:
    """Return pinned, version-controlled baseline profile JSONs."""
    m_path = PROFILES_DIR / "baseline_machine.json"
    p_path = PROFILES_DIR / "baseline_process.json"
    mat = material.upper()
    f_path = PROFILES_DIR / (
        "baseline_filament_tpu.json" if mat == "TPU" else "baseline_filament_pla.json"
    )
    if not (m_path.exists() and p_path.exists() and f_path.exists()):
        return None

    m_cfg = json.loads(m_path.read_text(encoding="utf-8-sig"))
    bed_size = _parse_bed_size(m_cfg)
    return FlattenedProfiles(
        profile_id=f"MFI_Baseline_0.4_0.20lh_{mat}_v1",
        machine_json=m_path,
        process_json=p_path,
        filament_json=f_path,
        bed_size_mm=bed_size,
    )


def run_headless_slice(
    model_path: Path,
    work_dir: Path,
    timeout_s: int = 90,
    material: str = "PLA",
    discovery: Optional[SlicerDiscovery] = None,
) -> SliceResult:
    """Invoke Snapmaker Orca / OrcaSlicer / BambuStudio CLI headlessly and locate plate_1.gcode."""
    t0 = time.perf_counter()
    disc = discovery or discover_slicer()
    if not disc.binary or not disc.binary.exists():
        return SliceResult(
            ok=False,
            engine="none",
            profile_id="none",
            elapsed_ms=0,
            error="No supported slicer binary found (Snapmaker Orca / OrcaSlicer / BambuStudio).",
        )

    work_dir.mkdir(parents=True, exist_ok=True)
    profiles = prepare_baseline_profiles(disc, material=material)

    cmd: List[str] = []
    if platform.system() == "Linux" and not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
        cmd.extend(["xvfb-run", "-a"])

    # Omit --export-3mf so slicer writes plate_1.gcode directly without OpenGL thumbnail shader overhead
    cmd.extend([
        str(disc.binary),
        "--slice", "0",
        "--arrange", "0",
        "--orient", "0",
        "--debug", "1",
        "--mstpp", str(timeout_s),
        "--outputdir", str(work_dir),
    ])

    if profiles:
        cmd.extend([
            "--load-settings", f"{profiles.machine_json};{profiles.process_json}",
            "--load-filaments", str(profiles.filament_json),
        ])
        profile_id = profiles.profile_id
    else:
        profile_id = "slicer_default"

    cmd.append(str(model_path.resolve()))

    try:
        run_kwargs: Dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "timeout": timeout_s + 20,
            "cwd": str(work_dir),
        }
        if platform.system() == "Windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            run_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        proc = subprocess.run(cmd, **run_kwargs)
    except subprocess.TimeoutExpired:
        elapsed = int((time.perf_counter() - t0) * 1000)
        return SliceResult(
            ok=False,
            engine=disc.name,
            profile_id=profile_id,
            elapsed_ms=elapsed,
            error=f"Slicer CLI timed out after {timeout_s + 20}s",
        )
    except Exception as exc:
        elapsed = int((time.perf_counter() - t0) * 1000)
        return SliceResult(
            ok=False,
            engine=disc.name,
            profile_id=profile_id,
            elapsed_ms=elapsed,
            error=f"Failed to invoke slicer CLI: {exc}",
        )

    elapsed = int((time.perf_counter() - t0) * 1000)

    # Locate plate_1.gcode directly in work_dir (or inside any exported 3mf)
    extracted_gcode: Optional[Path] = None
    direct_p1 = work_dir / "plate_1.gcode"
    if direct_p1.exists() and direct_p1.stat().st_size > 0:
        extracted_gcode = direct_p1
    else:
        loose = sorted(work_dir.glob("*.gcode"))
        if loose:
            extracted_gcode = loose[0]

    slice_info_xml: Optional[str] = None
    if not extracted_gcode:
        for zpath in sorted(work_dir.glob("*.3mf")):
            if zipfile.is_zipfile(zpath):
                with zipfile.ZipFile(zpath, "r") as zf:
                    gc_members = [n for n in zf.namelist() if n.lower().endswith(".gcode")]
                    if gc_members:
                        extracted_gcode = work_dir / "plate_1.gcode"
                        extracted_gcode.write_bytes(zf.read(gc_members[0]))
                    for n in zf.namelist():
                        if n.lower().endswith("slice_info.config"):
                            slice_info_xml = zf.read(n).decode("utf-8", errors="ignore")
                            break

    if not extracted_gcode or not extracted_gcode.exists():
        err_tail = (proc.stderr or proc.stdout or "")[-800:]
        return SliceResult(
            ok=False,
            engine=disc.name,
            profile_id=profile_id,
            elapsed_ms=elapsed,
            stdout=proc.stdout[-1000:],
            stderr=proc.stderr[-1000:],
            error=f"Slicer exited with code {proc.returncode} and produced no G-code. Tail: {err_tail}",
        )

    return SliceResult(
        ok=True,
        engine=disc.name,
        profile_id=profile_id,
        elapsed_ms=elapsed,
        gcode_path=extracted_gcode,
        slice_info_xml=slice_info_xml,
        stdout=proc.stdout[-1000:],
        stderr=proc.stderr[-1000:],
    )
