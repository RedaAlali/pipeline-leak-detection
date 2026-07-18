from __future__ import annotations

import argparse
import json
import logging
import math
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from benchmark_utils import (
    acceptance_result,
    environment_snapshot,
    render_latency_svg,
    summarize_latencies,
    write_csv,
    write_json,
)
from ml_service import MODEL_THRESHOLD, SegmentInferenceState, process_payload_text_batch
import ml_service
from notebook_model import load_model, new_segment_window

ARTIFACTS_DIR = Path(__file__).resolve().parent / "benchmark_artifacts"
DEFAULT_RUNS = 30
DEFAULT_BATCH_SIZE = 1000
DEFAULT_SEGMENT_ID = "segment_benchmark"
DEFAULT_REQUIREMENT_MODE = "max_1000"
DEFAULT_DB_STORAGE = "InfluxDB analytics bucket iot_data via adaptor service (excluded from measured latency)"
DEFAULT_BACKGROUND_LOAD = "Benchmark host otherwise idle except normal OS background services; no concurrent synthetic load injected."


def baseline_pressure_drop(flow_rate: float, fluid_type: str) -> float:
    fluid_factor = 1.18 if fluid_type == "oil" else 1.0
    return fluid_factor * (5.0 + (25.0 * flow_rate))


def select_mode(tick: int, segment_index: int) -> str:
    phase = (tick + (segment_index * 18)) % 96
    if phase < 38:
        return "baseline"
    if phase < 62:
        return "leak_test"
    if phase < 82:
        return "anomaly_detected"
    if phase < 90:
        return "maintenance"
    return "offline"


def build_production_payloads(batch_size: int, seed: int, segment_id: str) -> list[str]:
    rng = random.Random(seed)
    start_time = datetime(2024, 1, 1, tzinfo=timezone.utc)
    payloads = []

    for tick in range(batch_size):
        mode = select_mode(tick, 0)
        fluid_type = "water"
        base_flow = 0.42 + (0.08 * math.sin(tick / 6))
        flow_rate = max(0.18, min(1.05, base_flow + rng.uniform(-0.03, 0.03)))

        if mode == "maintenance":
            flow_rate *= 0.55
        elif mode == "offline":
            flow_rate *= 0.15

        baseline_dp = baseline_pressure_drop(flow_rate, fluid_type)

        if mode == "baseline":
            delta_p = baseline_dp + rng.uniform(-1.5, 2.0)
        elif mode == "leak_test":
            delta_p = baseline_dp + rng.uniform(15.0, 25.0)
            flow_rate = max(0.25, flow_rate - rng.uniform(0.04, 0.08))
        elif mode == "anomaly_detected":
            delta_p = baseline_dp + rng.uniform(30.0, 50.0)
            flow_rate = max(0.22, flow_rate - rng.uniform(0.08, 0.15))
        elif mode == "maintenance":
            delta_p = baseline_dp + rng.uniform(-1.2, 2.5)
        else:
            delta_p = baseline_dp + rng.uniform(-0.5, 0.5)

        pressure_outlet = 45.0 + rng.uniform(-1.2, 1.0)
        pressure_inlet = pressure_outlet + delta_p
        temperature = 24.0 + (0.9 * math.sin(tick / 8)) + rng.uniform(-0.35, 0.35)
        event_time = start_time + timedelta(seconds=tick)
        payloads.append(
            json.dumps(
                {
                    "segment_id": segment_id,
                    "pressure_inlet": round(pressure_inlet, 3),
                    "pressure_outlet": round(pressure_outlet, 3),
                    "flow_rate": round(flow_rate, 3),
                    "temperature": round(temperature, 3),
                    "timestamp": event_time.isoformat(),
                    "fluid_type": fluid_type,
                    "operating_mode": mode,
                    "segment_length_m": 3.0,
                    "leak_test_active": mode in {"leak_test", "anomaly_detected"},
                    "leak_point_state": "open" if mode in {"leak_test", "anomaly_detected"} else "sealed",
                    "source_profile": "historian_mirror",
                    "integration_mode": "one_way_read_only",
                    "read_only_mode": True,
                },
                separators=(",", ":"),
            )
        )

    return payloads


def create_run_directory() -> Path:
    run_dir = ARTIFACTS_DIR / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir.mkdir(parents=True, exist_ok=False)
    return run_dir


def write_summary_report(
    path: Path,
    *,
    summary: dict[str, object],
    acceptance: dict[str, object],
    environment: dict[str, object],
    measurement_scope: dict[str, object],
    run_dir: Path,
) -> None:
    report = f"""# ML Inference Benchmark Report

## Result

- Acceptance: {'PASS' if acceptance['passed'] else 'FAIL'}
- Statement: {acceptance['statement']}
- Requirement interpretation: {acceptance['rule']}

## Summary Statistics

- Runs: {summary['runs']}
- Batch size: {measurement_scope['batch_size']}
- Min latency: {summary['min_ms']} ms
- Max latency: {summary['max_ms']} ms
- Average latency: {summary['average_ms']} ms
- Median latency: {summary['median_ms']} ms
- 95th percentile latency: {summary['p95_ms']} ms

## Measurement Boundary

- Start time: immediately before `process_payload_text_batch()` begins processing a submitted 1,000-reading batch
- End time: immediately after `process_payload_text_batch()` returns the batch of inference outputs to the caller
- Included: JSON parsing, required-field validation, timestamp parsing, window maintenance, feature construction, model inference, thresholding, hydraulic calculations, anomaly-state tracking, and inference payload assembly
- Excluded: model load, benchmark input generation, MQTT transport, publish calls, adaptor processing, InfluxDB writes, Grafana reads, filesystem artifact writes, and visualization generation

## Environment

- CPU: {environment['cpu']['processor']} ({environment['cpu']['logical_cores']} logical cores)
- RAM: {environment['ram']['total_human']}
- Operating system: {environment['operating_system']['system']} {environment['operating_system']['release']}
- Runtime: Python {environment['runtime']['python']} ({environment['runtime']['implementation']})
- Database/storage used: {environment['database_storage_used']}
- Background load assumptions: {environment['background_load_assumptions']}
- App/build version: {environment['app_build_version']}

## Artifacts

- Results JSON: `{(run_dir / 'results.json').name}`
- Per-run CSV: `{(run_dir / 'per_run_latencies.csv').name}`
- Per-run log: `{(run_dir / 'benchmark.log').name}`
- Latency chart: `{(run_dir / 'latency_by_run.svg').name}`
"""
    path.write_text(report, encoding="utf-8")


def run_benchmark(args: argparse.Namespace) -> Path:
    run_dir = create_run_directory()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.FileHandler(run_dir / "benchmark.log", encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )

    ml_service.MODEL = load_model(args.model_path)
    batch_payloads = build_production_payloads(
        batch_size=args.batch_size,
        seed=args.seed,
        segment_id=args.segment_id,
    )

    if args.warmup_runs > 0:
        logging.info("Running %s warmup batch(es) before measured iterations", args.warmup_runs)
        for _ in range(args.warmup_runs):
            process_payload_text_batch(
                args.segment_id,
                batch_payloads,
                state=SegmentInferenceState(),
                window=new_segment_window(),
            )

    run_rows = []
    latencies_ms = []
    for run_index in range(1, args.runs + 1):
        state = SegmentInferenceState()
        window = new_segment_window()
        started = time.perf_counter()
        outputs = process_payload_text_batch(
            args.segment_id,
            batch_payloads,
            state=state,
            window=window,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0

        if len(outputs) != args.batch_size:
            raise RuntimeError(
                f"Expected {args.batch_size} outputs for run {run_index}, received {len(outputs)}"
            )

        latencies_ms.append(elapsed_ms)
        run_rows.append(
            {
                "run": run_index,
                "batch_size": args.batch_size,
                "latency_ms": round(elapsed_ms, 3),
                "outputs_produced": len(outputs),
                "first_timestamp": outputs[0]["timestamp"],
                "last_timestamp": outputs[-1]["timestamp"],
            }
        )
        logging.info(
            "Run %s/%s completed in %.3f ms for %s readings",
            run_index,
            args.runs,
            elapsed_ms,
            args.batch_size,
        )

    summary = summarize_latencies(latencies_ms)
    acceptance = acceptance_result(summary, args.requirement_mode)
    environment = environment_snapshot(
        repo_root=Path(__file__).resolve().parents[1],
        database_storage=args.database_storage,
        background_load=args.background_load,
    )
    measurement_scope = {
        "target_path": "ml_service.process_payload_text_batch -> build_inference_with_state",
        "batch_size": args.batch_size,
        "input_format": "Generator-compatible production JSON payloads on pipeline/{segment}/raw/signals",
        "included": [
            "json_parsing",
            "required_field_validation",
            "timestamp_parsing",
            "window_updates",
            "feature_engineering",
            "model_inference",
            "thresholding_and_classification",
            "hydraulic_calculations",
            "anomaly_state_updates",
            "inference_payload_assembly",
        ],
        "excluded": [
            "model_load",
            "benchmark_input_generation",
            "mqtt_publish",
            "adaptor_processing",
            "influxdb_writes",
            "filesystem_artifact_writes",
            "visualization_rendering",
        ],
        "start_boundary": "Immediately before process_payload_text_batch() is called with a 1,000-reading batch",
        "end_boundary": "Immediately after process_payload_text_batch() returns the 1,000 in-memory inference outputs",
    }

    results_payload = {
        "benchmark": {
            "name": "ml_inference_batch_latency",
            "runs": args.runs,
            "batch_size": args.batch_size,
            "seed": args.seed,
            "segment_id": args.segment_id,
            "requirement_mode": args.requirement_mode,
            "warmup_runs": args.warmup_runs,
        },
        "measurement_scope": measurement_scope,
        "environment": environment,
        "summary": summary,
        "acceptance": acceptance,
        "per_run_results": run_rows,
    }

    write_csv(
        run_dir / "per_run_latencies.csv",
        run_rows,
        fieldnames=["run", "batch_size", "latency_ms", "outputs_produced", "first_timestamp", "last_timestamp"],
    )
    write_json(run_dir / "results.json", results_payload)
    render_latency_svg(run_dir / "latency_by_run.svg", latencies_ms, "Latency by Run")
    write_summary_report(
        run_dir / "summary_report.md",
        summary=summary,
        acceptance=acceptance,
        environment=environment,
        measurement_scope=measurement_scope,
        run_dir=run_dir,
    )
    logging.info("Benchmark artifacts written to %s", run_dir)
    return run_dir


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Benchmark the ML service production inference path for an exact batch of 1,000 readings."
    )
    parser.add_argument("--runs", type=int, default=DEFAULT_RUNS, help="Measured benchmark runs to execute.")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help="Readings per run.")
    parser.add_argument("--seed", type=int, default=414, help="Deterministic seed for production-format payload generation.")
    parser.add_argument("--segment-id", default=DEFAULT_SEGMENT_ID, help="Segment identifier to use in the benchmark payloads.")
    parser.add_argument(
        "--requirement-mode",
        choices=("max_1000", "range_500_to_1000"),
        default=DEFAULT_REQUIREMENT_MODE,
        help="Interpretation of the ambiguous 500-1000 ms requirement.",
    )
    parser.add_argument("--warmup-runs", type=int, default=3, help="Unmeasured warmup runs before collecting results.")
    parser.add_argument("--model-path", default=None, help="Optional override for the exported notebook model path.")
    parser.add_argument("--database-storage", default=DEFAULT_DB_STORAGE, help="Report text for database/storage used.")
    parser.add_argument("--background-load", default=DEFAULT_BACKGROUND_LOAD, help="Report text for background load assumptions.")
    return parser


if __name__ == "__main__":
    arguments = build_parser().parse_args()
    if arguments.batch_size != 1000:
        raise SystemExit("This benchmark is defined for batches of exactly 1,000 readings. Use --batch-size 1000.")
    artifact_dir = run_benchmark(arguments)
    print(artifact_dir)
