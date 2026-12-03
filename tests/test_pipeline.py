"""End-to-end tests for Dual-Channel Model Feature Inspector (Mesh + Slicer CLI + FastAPI)."""

from __future__ import annotations

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from inspector.config import PROJECT_ROOT, discover_slicer
from inspector.pipeline import inspect_model_sync
from inspector.server import app


SAMPLES_DIR = PROJECT_ROOT / "samples"


def test_benchmark_combo_dual_channel():
    model = SAMPLES_DIR / "benchmark_combo.stl"
    assert model.exists(), "Run samples/generate_samples.py first"

    report = inspect_model_sync(model, material="PLA", run_deep=True)
    feat_types = {f.type: f for f in report.features}

    # Core Fast Mesh detections
    assert "F01_OVERHANG" in feat_types
    assert "F02_FLOATING_ISLAND" in feat_types
    assert abs(feat_types["F02_FLOATING_ISLAND"].metrics["lowest_z_mm"] - 10.0) < 0.6

    assert "F04_THIN_WALL_LOSS" in feat_types
    assert feat_types["F04_THIN_WALL_LOSS"].metrics["min_thickness_mm"] <= 0.35

    assert "F05_NARROW_GAP" in feat_types
    assert 0.20 <= feat_types["F05_NARROW_GAP"].metrics["min_gap_mm"] <= 0.30

    assert "F06_BED_WARP_RISK" in feat_types
    assert feat_types["F06_BED_WARP_RISK"].metrics["sharp_corner_count"] >= 4

    assert "F08_SHALLOW_DOME" in feat_types

    # If a slicer binary is installed locally, verify Deep Channel B detections
    if discover_slicer().binary:
        assert report.slicer_context.status == "completed"
        assert "F03_BRIDGE_SPAN" in feat_types
        assert feat_types["F03_BRIDGE_SPAN"].metrics["max_bridge_span_mm"] >= 20.0
        assert "F11_SECTION_JUMP" in feat_types
        assert "F12_SMALL_LAYER_TIME" in feat_types
        assert feat_types["F04_THIN_WALL_LOSS"].source == "hybrid"


def test_slender_tower_fast_and_vase():
    model = SAMPLES_DIR / "slender_tower_16to1.stl"
    report = inspect_model_sync(model, material="PLA", run_deep=False)
    feat_types = {f.type: f for f in report.features}

    assert "F07_TALL_SLENDER" in feat_types
    assert feat_types["F07_TALL_SLENDER"].metrics["slender_ratio"] >= 15.0

    assert "F14_SMOOTH_SEAM_VASE" in feat_types
    assert feat_types["F14_SMOOTH_SEAM_VASE"].metrics["vase_mode_compatible"] is True
    assert feat_types["F14_SMOOTH_SEAM_VASE"].metrics["smooth_side_ratio_pct"] >= 90.0


def test_fastapi_endpoints_and_review_loop():
    client = TestClient(app)

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["ok"] is True

    r_samples = client.get("/api/samples")
    assert r_samples.status_code == 200
    names = [s["name"] for s in r_samples.json()]
    assert "benchmark_combo.stl" in names

    # Trigger fast-only inspect via API
    r_ins = client.post("/api/samples/benchmark_combo.stl/inspect?run_deep=false")
    assert r_ins.status_code == 200
    report = r_ins.json()
    job_id = report["job_id"]
    assert len(report["features"]) >= 5

    # Verify normalized STL endpoint returns valid binary STL
    r_stl = client.get(f"/api/jobs/{job_id}/normalized.stl")
    assert r_stl.status_code == 200
    assert len(r_stl.content) > 84

    # Submit process engineer review ("confirmed")
    first_fid = report["features"][0]["id"]
    r_rev = client.post(
        f"/api/jobs/{job_id}/features/{first_fid}/review",
        json={"status": "confirmed", "comment": "工艺确认无误"},
    )
    assert r_rev.status_code == 200
    updated_feat = next(f for f in r_rev.json()["features"] if f["id"] == first_fid)
    assert updated_feat["process_review"]["status"] == "confirmed"

    # Submit missed feature note
    r_miss = client.post(
        f"/api/jobs/{job_id}/missed",
        json={"scoring_item": "⑭ 凹凸文字", "note": "测试漏框登记"},
    )
    assert r_miss.status_code == 200
    assert len(r_miss.json()["missed_notes"]) == 1

    # Verify Web UI index & vendored Three.js are served cleanly
    r_web = client.get("/")
    assert r_web.status_code == 200
    assert "Model Feature Inspector" in r_web.text

    r_three = client.get("/vendor/three.module.min.js")
    assert r_three.status_code == 200

    # Verify review summary & CSV export endpoints
    r_sum = client.get("/api/reviews/summary")
    assert r_sum.status_code == 200
    summary = r_sum.json()
    assert summary["confirmed"] >= 1
    assert summary["missed_total"] >= 1

    r_csv = client.get("/api/reviews/export.csv")
    assert r_csv.status_code == 200
    assert "feature_type" in r_csv.text


def test_multicolor_3mf_and_layer_profile():
    model = SAMPLES_DIR / "multicolor_tiles.3mf"
    assert model.exists()
    report = inspect_model_sync(model, material="PLA", run_deep=True)
    assert report.model.is_multicolor_3mf is True
    assert report.model.submesh_count >= 4
    if discover_slicer().binary:
        assert report.slicer_context.status == "completed"
        assert len(report.layer_profile) >= 10
        feat_types = {f.type for f in report.features}
        assert "F13_STRINGING_TRAVEL" in feat_types
