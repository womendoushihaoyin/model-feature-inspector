"""CLI entrypoint (`mfi`) for single inspection, batch library scan, and web server."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import uvicorn

from .config import AppConfig, discover_slicer
from .pipeline import inspect_model_sync


def cmd_inspect(args: argparse.Namespace) -> int:
    input_path = Path(args.model).expanduser().resolve()
    if not input_path.exists():
        print(f"Error: file not found: {input_path}", file=sys.stderr)
        return 1

    report = inspect_model_sync(
        input_path=input_path,
        config=AppConfig(),
        material=args.material,
        run_deep=not args.fast_only,
    )

    if args.out:
        out_path = Path(args.out).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        print(f"Report saved to {out_path}")

    print(f"\nModel: {report.model.filename}  ({report.model.dimensions_mm[0]:.1f} x {report.model.dimensions_mm[1]:.1f} x {report.model.dimensions_mm[2]:.1f} mm)")
    print(f"Slicer: {report.slicer_context.engine} [{report.slicer_context.status}] | elapsed={report.slicer_context.elapsed_ms}")
    print(f"Detected features ({len(report.features)}):")
    for f in report.features:
        print(f"  [{f.severity}] {f.type} ({f.source}): {f.summary}")
    return 0


def cmd_batch(args: argparse.Namespace) -> int:
    src_dir = Path(args.input_dir).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    exts = {".stl", ".3mf", ".obj"}
    files = sorted([p for p in src_dir.rglob("*") if p.is_file() and p.suffix.lower() in exts])
    if not files:
        print(f"No models found in {src_dir}", file=sys.stderr)
        return 1

    summary_rows = []
    for idx, model_path in enumerate(files, 1):
        print(f"[{idx}/{len(files)}] Inspecting {model_path.name} ...")
        try:
            report = inspect_model_sync(
                input_path=model_path,
                config=AppConfig(),
                material=args.material,
                run_deep=not args.fast_only,
            )
            (out_dir / f"{model_path.stem}_features.json").write_text(
                report.model_dump_json(indent=2), encoding="utf-8"
            )
            summary_rows.append({
                "filename": model_path.name,
                "job_id": report.job_id,
                "slicer_status": report.slicer_context.status,
                "feature_types": [f.type for f in report.features],
                "p0_features": [f.type for f in report.features if f.severity == "P0"],
                "scoring_items": sorted({s for f in report.features for s in f.mapped_scoring_items}),
            })
        except Exception as exc:
            print(f"  FAILED: {exc}", file=sys.stderr)
            summary_rows.append({"filename": model_path.name, "error": str(exc)})

    summary_path = out_dir / "batch_summary.json"
    summary_path.write_text(json.dumps(summary_rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nBatch complete! Summary written to {summary_path}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    disc = discover_slicer()
    print(f"Starting Model Feature Inspector on http://{args.host}:{args.port}")
    print(f"Discovered slicer: {disc.name} ({disc.binary})")
    uvicorn.run("inspector.server:app", host=args.host, port=args.port, reload=args.reload)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="mfi", description="3D Model Process Feature Inspector CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="Start the Web 3D Inspector server")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--reload", action="store_true")
    p_serve.set_defaults(func=cmd_serve)

    p_inspect = sub.add_parser("inspect", help="Inspect a single STL/3MF model")
    p_inspect.add_argument("model", help="Path to .stl / .3mf / .obj")
    p_inspect.add_argument("--material", default="PLA", choices=["PLA", "TPU"])
    p_inspect.add_argument("--fast-only", action="store_true", help="Skip headless slicer CLI")
    p_inspect.add_argument("--out", help="Optional output path for features.json")
    p_inspect.set_defaults(func=cmd_inspect)

    p_batch = sub.add_parser("batch", help="Batch inspect a directory of models")
    p_batch.add_argument("input_dir", help="Directory containing .stl/.3mf models")
    p_batch.add_argument("--out-dir", default="./batch_reports")
    p_batch.add_argument("--material", default="PLA", choices=["PLA", "TPU"])
    p_batch.add_argument("--fast-only", action="store_true")
    p_batch.set_defaults(func=cmd_batch)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
