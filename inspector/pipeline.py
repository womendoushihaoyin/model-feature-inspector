"""Dual-Channel Inspection Pipeline (Fast Mesh + Deep Slicer CLI) with Caching & Reviews."""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional

from .config import AppConfig, CACHE_DIR, JOBS_DIR, discover_slicer
from .gcode_analyzer import GCodeAnalysisOutput, analyze_gcode
from .mesh_analyzer import analyze_mesh
from .normalizer import NormalizedModel, load_and_normalize
from .schema import (
    FEATURE_CATALOG,
    FeatureItem,
    InspectionReport,
    LayerPoint,
    MissedFeatureNote,
    RenderSpec,
    SlicerContext,
)
from .slicer_runner import prepare_baseline_profiles, run_headless_slice


SEVERITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "INFO": 3}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _sort_features(features: List[FeatureItem]) -> List[FeatureItem]:
    return sorted(features, key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.type))


def _merge_hybrid_features(
    fast_features: List[FeatureItem],
    gcode_out: GCodeAnalysisOutput,
) -> List[FeatureItem]:
    """Merge Channel B features and upgrade Channel A items with G-code verification data."""
    merged = [f.model_copy(deep=True) for f in fast_features]
    by_type = {f.type: f for f in merged}

    # 1. Upgrade F04_THIN_WALL_LOSS with Mesh-vs-Gcode sliced-away missing geometry
    if gcode_out.missing_thin_bboxes:
        if "F04_THIN_WALL_LOSS" in by_type:
            f04 = by_type["F04_THIN_WALL_LOSS"]
            f04.source = "hybrid"
            f04.severity = "P0"
            f04.metrics["sliced_away_clusters"] = len(gcode_out.missing_thin_bboxes)
            f04.metrics["sliced_away_sample_hits"] = gcode_out.missing_thin_point_count
            f04.summary += f"；⚠️ 切片实测丢失 {len(gcode_out.missing_thin_bboxes)} 处微特征/薄壁！"
            existing = f04.render.bboxes or []
            f04.render.bboxes = gcode_out.missing_thin_bboxes + existing[:4]
            f04.render.bbox = gcode_out.missing_thin_bboxes[0]
        else:
            meta = FEATURE_CATALOG["F04_THIN_WALL_LOSS"]
            merged.append(
                FeatureItem(
                    id="feat_f04_sliced_away",
                    type="F04_THIN_WALL_LOSS",
                    label=meta["label"],
                    mapped_scoring_items=meta["scoring_items"],
                    source="hybrid",
                    severity="P0",
                    summary=f"⚠️ 原始模型与切片路径差集检测到 {len(gcode_out.missing_thin_bboxes)} 处薄壁/微特征被默认切片吃掉！",
                    advice=meta["advice"],
                    metrics={
                        "sliced_away_clusters": len(gcode_out.missing_thin_bboxes),
                        "sliced_away_sample_hits": gcode_out.missing_thin_point_count,
                    },
                    render=RenderSpec(
                        primitive="bbox_and_pin",
                        color="#ef4444",
                        bbox=gcode_out.missing_thin_bboxes[0],
                        bboxes=gcode_out.missing_thin_bboxes,
                    ),
                )
            )

    # 2. Upgrade F14_SMOOTH_SEAM_VASE with real Z-seam trajectory points
    if gcode_out.seam_points and "F14_SMOOTH_SEAM_VASE" in by_type:
        f14 = by_type["F14_SMOOTH_SEAM_VASE"]
        f14.source = "hybrid"
        f14.metrics["z_seam_point_count"] = len(gcode_out.seam_points)
        f14.render.pin_points = gcode_out.seam_points

    # 3. Upgrade F02_FLOATING_ISLAND source to hybrid (baseline slice has support=0)
    if "F02_FLOATING_ISLAND" in by_type:
        by_type["F02_FLOATING_ISLAND"].source = "hybrid"

    # 4. Append Channel B native features (F03, F11, F12, F13)
    for deep_f in gcode_out.features:
        merged.append(deep_f)

    return _sort_features(merged)


def save_report(report: InspectionReport, job_dir: Path) -> Path:
    report_path = job_dir / "features.json"
    report_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return report_path


def load_report(job_id: str) -> Optional[InspectionReport]:
    path = JOBS_DIR / job_id / "features.json"
    if not path.exists():
        return None
    return InspectionReport.model_validate_json(path.read_text(encoding="utf-8"))


def list_jobs(limit: int = 50) -> List[InspectionReport]:
    if not JOBS_DIR.exists():
        return []
    reports: List[InspectionReport] = []
    for p in sorted(JOBS_DIR.glob("*/features.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            reports.append(InspectionReport.model_validate_json(p.read_text(encoding="utf-8")))
            if len(reports) >= limit:
                break
        except Exception:
            continue
    return reports


def run_fast_stage(
    input_path: Path,
    config: Optional[AppConfig] = None,
    job_id: Optional[str] = None,
    material: str = "PLA",
    run_deep: bool = True,
) -> tuple[InspectionReport, NormalizedModel, Path]:
    """Execute Channel A (Normalize + Fast Mesh Analysis) synchronously (~0.5–2s)."""
    cfg = config or AppConfig()
    jid = job_id or f"job_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    job_dir = JOBS_DIR / jid
    job_dir.mkdir(parents=True, exist_ok=True)

    disc = discover_slicer()
    bed_size = cfg.bed_size_mm
    prof = prepare_baseline_profiles(disc, material=material)
    if prof:
        bed_size = prof.bed_size_mm

    t0 = time.perf_counter()
    normalized = load_and_normalize(input_path, job_dir, job_id=jid, bed_size_mm=bed_size)
    fast_features = _sort_features(analyze_mesh(normalized, cfg.thresholds))
    fast_ms = int((time.perf_counter() - t0) * 1000)

    slicer_status = "pending" if (run_deep and disc.binary) else "skipped"
    slicer_ctx = SlicerContext(
        engine=disc.name,
        mode="v1_headless_gcode" if (run_deep and disc.binary) else "fast_only",
        status=slicer_status,
        baseline_profile=prof.profile_id if prof else f"baseline_0.4nozzle_0.20lh_{material}",
        elapsed_ms={"fast_mesh": fast_ms},
    )

    report = InspectionReport(
        job_id=jid,
        created_at=_now_iso(),
        model=normalized.info,
        slicer_context=slicer_ctx,
        features=fast_features,
    )
    save_report(report, job_dir)
    return report, normalized, job_dir


def run_deep_stage(
    report: InspectionReport,
    normalized: NormalizedModel,
    job_dir: Path,
    config: Optional[AppConfig] = None,
    material: str = "PLA",
    on_update: Optional[Callable[[InspectionReport], None]] = None,
) -> InspectionReport:
    """Execute Channel B (Headless Slicer CLI + G-code Analysis) and merge into report."""
    cfg = config or AppConfig()
    disc = discover_slicer()

    report.slicer_context.status = "running"
    save_report(report, job_dir)
    if on_update:
        on_update(report)

    # Check SHA256 G-code cache
    cache_key = f"{report.model.sha256[:16]}_{material.lower()}_{disc.name.replace(' ', '_').lower()}"
    cache_dir = CACHE_DIR / cache_key
    cached_gcode = cache_dir / "plate_1.gcode"

    slice_dir = job_dir / "slice_work"
    t0 = time.perf_counter()
    gcode_path: Optional[Path] = None

    if cached_gcode.exists():
        gcode_path = cached_gcode
        slice_ms = 0
        report.slicer_context.mode = "v1_headless_gcode_cached"
    else:
        res = run_headless_slice(
            model_path=normalized.stl_path,
            work_dir=slice_dir,
            timeout_s=cfg.slicer_timeout_s,
            material=material,
            discovery=disc,
        )
        slice_ms = res.elapsed_ms
        if not res.ok or not res.gcode_path:
            report.slicer_context.status = "failed"
            report.slicer_context.error = res.error
            report.slicer_context.elapsed_ms["deep_slice"] = slice_ms
            save_report(report, job_dir)
            return report

        gcode_path = res.gcode_path
        # Save to cache for instant repeat runs
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            (cache_dir / "plate_1.gcode").write_bytes(gcode_path.read_bytes())
        except Exception:
            pass

    t_parse = time.perf_counter()
    gcode_out = analyze_gcode(gcode_path, normalized, cfg.thresholds)
    parse_ms = int((time.perf_counter() - t_parse) * 1000)

    # Reload latest report in case process engineer already submitted reviews during deep slice
    latest = load_report(report.job_id) or report
    merged_features = _merge_hybrid_features(latest.features, gcode_out)

    # Preserve any reviews already added to fast features
    old_reviews = {f.id: f.process_review for f in latest.features}
    for f in merged_features:
        if f.id in old_reviews:
            f.process_review = old_reviews[f.id]

    latest.features = merged_features
    latest.layer_profile = [LayerPoint(**pt) for pt in gcode_out.layer_profile]
    latest.slicer_context.status = "completed"
    latest.slicer_context.layer_count = gcode_out.layer_count
    latest.slicer_context.estimated_print_time_s = gcode_out.estimated_print_time_s
    latest.slicer_context.toolchanges = gcode_out.toolchanges
    latest.slicer_context.elapsed_ms["deep_slice"] = slice_ms
    latest.slicer_context.elapsed_ms["gcode_parse"] = parse_ms
    latest.slicer_context.elapsed_ms["deep_total"] = int((time.perf_counter() - t0) * 1000)

    save_report(latest, job_dir)
    if on_update:
        on_update(latest)
    return latest


def inspect_model_sync(
    input_path: Path,
    config: Optional[AppConfig] = None,
    material: str = "PLA",
    run_deep: bool = True,
) -> InspectionReport:
    """Convenience synchronous full pipeline (Fast + Deep)."""
    report, normalized, job_dir = run_fast_stage(
        input_path=input_path,
        config=config,
        material=material,
        run_deep=run_deep,
    )
    if run_deep and report.slicer_context.status == "pending":
        report = run_deep_stage(report, normalized, job_dir, config=config, material=material)
    return report


def update_feature_review(
    job_id: str,
    feature_id: str,
    status: str,
    comment: str = "",
) -> Optional[InspectionReport]:
    report = load_report(job_id)
    if not report:
        return None
    for feat in report.features:
        if feat.id == feature_id:
            feat.process_review.status = status  # type: ignore[assignment]
            feat.process_review.comment = comment
            feat.process_review.updated_at = _now_iso()
            save_report(report, JOBS_DIR / job_id)
            return report
    return None


def add_missed_note(job_id: str, scoring_item: str, note: str) -> Optional[InspectionReport]:
    report = load_report(job_id)
    if not report:
        return None
    report.missed_notes.append(
        MissedFeatureNote(
            id=f"missed_{uuid.uuid4().hex[:6]}",
            scoring_item=scoring_item,
            note=note,
            created_at=_now_iso(),
        )
    )
    save_report(report, JOBS_DIR / job_id)
    return report
