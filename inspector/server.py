"""FastAPI Web Server for the 3D Model Feature Inspector."""

from __future__ import annotations

import csv
import io
import shutil
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Dict, List

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import AppConfig, JOBS_DIR, SAMPLES_DIR, WEB_DIR, discover_slicer
from .pipeline import (
    add_missed_note,
    list_jobs,
    load_report,
    run_deep_stage,
    run_fast_stage,
    update_feature_review,
)
from .schema import FEATURE_CATALOG, MissedNoteRequest, ReviewUpdateRequest

app = FastAPI(title="Model Feature Inspector", version="0.1.0")

_config = AppConfig()
_executor = ThreadPoolExecutor(max_workers=_config.max_slicer_workers)
_runtime_url = "http://127.0.0.1:8765"

ALLOWED_EXTENSIONS = {".stl", ".3mf", ".obj", ".ply"}


def set_runtime_url(url: str) -> None:
    global _runtime_url
    _runtime_url = url


@app.post("/api/open-browser")
def api_open_browser():
    webbrowser.open(_runtime_url)
    return {"ok": True, "url": _runtime_url}


@app.get("/api/health")
def health():
    disc = discover_slicer()
    return {
        "ok": True,
        "slicer": {
            "name": disc.name,
            "available": bool(disc.binary and disc.binary.exists()),
            "binary": str(disc.binary) if disc.binary else None,
        },
        "feature_catalog_count": len(FEATURE_CATALOG),
    }


@app.get("/api/catalog")
def get_catalog():
    return FEATURE_CATALOG


@app.get("/api/samples")
def get_samples():
    if not SAMPLES_DIR.exists():
        return []
    files = sorted(
        [p for p in SAMPLES_DIR.iterdir() if p.is_file() and p.suffix.lower() in ALLOWED_EXTENSIONS]
    )
    return [{"name": p.name, "size_kb": round(p.stat().st_size / 1024.0, 1)} for p in files]


@app.post("/api/samples/{sample_name}/inspect")
def inspect_sample(sample_name: str, material: str = "PLA", run_deep: bool = True):
    sample_path = (SAMPLES_DIR / sample_name).resolve()
    if not sample_path.exists() or sample_path.parent != SAMPLES_DIR.resolve():
        raise HTTPException(status_code=404, detail="Sample model not found")

    report, normalized, job_dir = run_fast_stage(
        input_path=sample_path,
        config=_config,
        material=material,
        run_deep=run_deep,
    )
    if run_deep and report.slicer_context.status == "pending":
        _executor.submit(run_deep_stage, report, normalized, job_dir, _config, material)
    return report.model_dump()


@app.post("/api/inspect")
async def upload_and_inspect(
    file: UploadFile = File(...),
    material: str = Form("PLA"),
    run_deep: bool = Form(True),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename")
    suffix = Path(file.filename).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{suffix}'. Supported: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    job_id = f"job_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    raw_path = job_dir / Path(file.filename).name

    with raw_path.open("wb") as out:
        shutil.copyfileobj(file.file, out)

    try:
        report, normalized, job_dir = run_fast_stage(
            input_path=raw_path,
            config=_config,
            job_id=job_id,
            material=material,
            run_deep=run_deep,
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Failed to parse model geometry: {exc}")

    if run_deep and report.slicer_context.status == "pending":
        _executor.submit(run_deep_stage, report, normalized, job_dir, _config, material)

    return report.model_dump()


@app.get("/api/jobs")
def api_list_jobs(limit: int = 30):
    reports = list_jobs(limit=limit)
    return [
        {
            "job_id": r.job_id,
            "filename": r.model.filename,
            "created_at": r.created_at,
            "feature_count": len(r.features),
            "p0_count": sum(1 for f in r.features if f.severity == "P0"),
            "slicer_status": r.slicer_context.status,
            "dimensions_mm": r.model.dimensions_mm,
        }
        for r in reports
    ]


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str):
    report = load_report(job_id)
    if not report:
        raise HTTPException(status_code=404, detail="Job not found")
    return report.model_dump()


@app.get("/api/jobs/{job_id}/normalized.stl")
def api_get_normalized_stl(job_id: str):
    stl_path = JOBS_DIR / job_id / "normalized.stl"
    if not stl_path.exists():
        raise HTTPException(status_code=404, detail="Normalized STL not found")
    return FileResponse(str(stl_path), media_type="application/octet-stream", filename=f"{job_id}.stl")


@app.get("/api/jobs/{job_id}/export")
def api_export_job(job_id: str):
    report_path = JOBS_DIR / job_id / "features.json"
    if not report_path.exists():
        raise HTTPException(status_code=404, detail="Report not found")
    return FileResponse(str(report_path), media_type="application/json", filename=f"{job_id}_features.json")


@app.post("/api/jobs/{job_id}/features/{feature_id}/review")
def api_review_feature(job_id: str, feature_id: str, body: ReviewUpdateRequest):
    updated = update_feature_review(job_id, feature_id, body.status, body.comment)
    if not updated:
        raise HTTPException(status_code=404, detail="Job or feature not found")
    return updated.model_dump()


@app.post("/api/jobs/{job_id}/missed")
def api_add_missed(job_id: str, body: MissedNoteRequest):
    updated = add_missed_note(job_id, body.scoring_item, body.note)
    if not updated:
        raise HTTPException(status_code=404, detail="Job not found")
    return updated.model_dump()


@app.get("/api/reviews/summary")
def api_review_summary():
    """Aggregate process-engineer ground-truth reviews across all inspected jobs."""
    reports = list_jobs(limit=500)
    total_features = 0
    confirmed = 0
    false_positive = 0
    pending = 0
    missed_total = 0
    by_type: Dict[str, Dict[str, int]] = {}

    for r in reports:
        missed_total += len(r.missed_notes)
        for f in r.features:
            total_features += 1
            st = f.process_review.status
            if st == "confirmed":
                confirmed += 1
            elif st == "false_positive":
                false_positive += 1
            else:
                pending += 1

            bucket = by_type.setdefault(
                f.type,
                {"label": f.label, "total": 0, "confirmed": 0, "false_positive": 0, "pending": 0},  # type: ignore[dict-item]
            )
            bucket["total"] += 1
            if st in ("confirmed", "false_positive", "pending"):
                bucket[st] += 1

    reviewed = confirmed + false_positive
    precision = round((confirmed / reviewed) * 100.0, 1) if reviewed > 0 else None
    return {
        "job_count": len(reports),
        "total_features": total_features,
        "reviewed_count": reviewed,
        "confirmed": confirmed,
        "false_positive": false_positive,
        "pending": pending,
        "missed_total": missed_total,
        "precision_pct": precision,
        "by_type": by_type,
    }


@app.get("/api/reviews/export.csv")
def api_export_reviews_csv():
    """Export all feature detections & process reviews as a UTF-8 CSV table."""
    reports = list_jobs(limit=500)
    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for Excel/WPS compatibility
    writer = csv.writer(buf)
    writer.writerow([
        "job_id", "filename", "created_at", "feature_type", "feature_label",
        "severity", "source", "scoring_items", "summary", "review_status", "review_comment",
    ])
    for r in reports:
        for f in r.features:
            writer.writerow([
                r.job_id,
                r.model.filename,
                r.created_at,
                f.type,
                f.label,
                f.severity,
                f.source,
                "; ".join(f.mapped_scoring_items),
                f.summary,
                f.process_review.status,
                f.process_review.comment,
            ])
        for m in r.missed_notes:
            writer.writerow([
                r.job_id,
                r.model.filename,
                m.created_at,
                "MISSED_BY_SYSTEM",
                "漏框登记",
                "P0",
                "manual",
                m.scoring_item,
                m.note,
                "missed",
                m.note,
            ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=mfi_process_reviews.csv"},
    )


# Serve vendored Three.js and frontend assets
if (WEB_DIR / "vendor").exists():
    app.mount("/vendor", StaticFiles(directory=str(WEB_DIR / "vendor")), name="vendor")
if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
