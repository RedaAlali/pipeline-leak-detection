from __future__ import annotations

import csv
import json
import math
import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, median


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        raise ValueError("percentile requires at least one value")
    if not 0.0 <= fraction <= 1.0:
        raise ValueError("fraction must be between 0.0 and 1.0")

    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]

    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]

    weight = position - lower
    return ordered[lower] + ((ordered[upper] - ordered[lower]) * weight)


def summarize_latencies(latencies_ms: list[float]) -> dict[str, float | int]:
    if not latencies_ms:
        raise ValueError("summarize_latencies requires at least one latency value")

    normalized = [float(value) for value in latencies_ms]
    return {
        "runs": len(normalized),
        "min_ms": round(min(normalized), 3),
        "max_ms": round(max(normalized), 3),
        "average_ms": round(mean(normalized), 3),
        "median_ms": round(median(normalized), 3),
        "p95_ms": round(percentile(normalized, 0.95), 3),
    }


def acceptance_result(summary: dict[str, float | int], requirement_mode: str) -> dict[str, object]:
    average_ms = float(summary["average_ms"])
    p95_ms = float(summary["p95_ms"])

    if requirement_mode == "range_500_to_1000":
        passed = 500.0 <= average_ms <= 1000.0 and 500.0 <= p95_ms <= 1000.0
        rule = "hard pass only if both average and p95 latency are within 500-1000 ms"
    elif requirement_mode == "max_1000":
        passed = average_ms <= 1000.0 and p95_ms <= 1000.0
        rule = "pass if both average and p95 latency are <= 1000 ms; 500-1000 ms is treated as an expected range"
    else:
        raise ValueError(f"Unsupported requirement mode: {requirement_mode}")

    return {
        "requirement_mode": requirement_mode,
        "rule": rule,
        "passed": passed,
        "statement": (
            f"Latency requirement {'PASSED' if passed else 'FAILED'} under mode '{requirement_mode}'. "
            f"Average={average_ms:.3f} ms, P95={p95_ms:.3f} ms."
        ),
    }


def detect_total_ram_bytes() -> int | None:
    if hasattr(os, "sysconf"):
        if "SC_PAGE_SIZE" in os.sysconf_names and "SC_PHYS_PAGES" in os.sysconf_names:
            return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))

    try:
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong),
                ("memory_load", ctypes.c_ulong),
                ("total_phys", ctypes.c_ulonglong),
                ("avail_phys", ctypes.c_ulonglong),
                ("total_page_file", ctypes.c_ulonglong),
                ("avail_page_file", ctypes.c_ulonglong),
                ("total_virtual", ctypes.c_ulonglong),
                ("avail_virtual", ctypes.c_ulonglong),
                ("avail_extended_virtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.length = ctypes.sizeof(MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.total_phys)
    except Exception:
        return None

    return None


def format_bytes_as_gb(value: int | None) -> str:
    if value is None:
        return "unknown"
    return f"{value / (1024 ** 3):.2f} GB"


def resolve_app_version(repo_root: Path) -> str:
    head_path = repo_root / ".git" / "HEAD"
    if not head_path.exists():
        return "git-unavailable"

    head_value = head_path.read_text(encoding="utf-8").strip()
    if not head_value.startswith("ref: "):
        return head_value[:12]

    ref_path = repo_root / ".git" / head_value[5:]
    if ref_path.exists():
        return ref_path.read_text(encoding="utf-8").strip()[:12]
    return "git-ref-unavailable"


def environment_snapshot(repo_root: Path, database_storage: str, background_load: str) -> dict[str, object]:
    return {
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "cpu": {
            "processor": platform.processor() or platform.machine() or "unknown",
            "logical_cores": os.cpu_count() or 0,
        },
        "ram": {
            "total_bytes": detect_total_ram_bytes(),
            "total_human": format_bytes_as_gb(detect_total_ram_bytes()),
        },
        "operating_system": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
        },
        "runtime": {
            "python": sys.version.split()[0],
            "implementation": platform.python_implementation(),
        },
        "database_storage_used": database_storage,
        "background_load_assumptions": background_load,
        "app_build_version": resolve_app_version(repo_root),
    }


def write_csv(path: Path, rows: list[dict[str, object]], fieldnames: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def render_latency_svg(path: Path, latencies_ms: list[float], title: str) -> None:
    width = 900
    height = 360
    margin_left = 70
    margin_right = 30
    margin_top = 40
    margin_bottom = 55
    plot_width = width - margin_left - margin_right
    plot_height = height - margin_top - margin_bottom
    max_latency = max(latencies_ms) if latencies_ms else 1.0
    min_latency = min(latencies_ms) if latencies_ms else 0.0
    latency_span = max(max_latency - min_latency, 1.0)

    points = []
    for index, latency in enumerate(latencies_ms):
        x = margin_left + (plot_width * index / max(len(latencies_ms) - 1, 1))
        y = margin_top + plot_height - (((latency - min_latency) / latency_span) * plot_height)
        points.append(f"{x:.2f},{y:.2f}")

    point_tags = []
    for index, latency in enumerate(latencies_ms):
        x, y = points[index].split(",")
        point_tags.append(
            f"<circle cx=\"{x}\" cy=\"{y}\" r=\"3\" fill=\"#b4432f\"><title>Run {index + 1}: {latency:.3f} ms</title></circle>"
        )

    y_ticks = []
    for step in range(6):
        value = min_latency + ((latency_span / 5) * step)
        y = margin_top + plot_height - ((plot_height / 5) * step)
        y_ticks.append(
            f"<line x1=\"{margin_left}\" y1=\"{y:.2f}\" x2=\"{width - margin_right}\" y2=\"{y:.2f}\" stroke=\"#e2ded6\" stroke-width=\"1\" />"
            f"<text x=\"{margin_left - 10}\" y=\"{y + 4:.2f}\" text-anchor=\"end\" font-size=\"11\" fill=\"#4e4a45\">{value:.1f}</text>"
        )

    x_labels = []
    for index in range(len(latencies_ms)):
        if index == 0 or index == len(latencies_ms) - 1 or (index + 1) % 5 == 0:
            x = margin_left + (plot_width * index / max(len(latencies_ms) - 1, 1))
            x_labels.append(
                f"<text x=\"{x:.2f}\" y=\"{height - 18}\" text-anchor=\"middle\" font-size=\"11\" fill=\"#4e4a45\">{index + 1}</text>"
            )

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
<rect width="100%" height="100%" fill="#faf7f2" />
<text x="{width / 2}" y="24" text-anchor="middle" font-size="18" fill="#1f2933">{title}</text>
<text x="{width / 2}" y="{height - 6}" text-anchor="middle" font-size="12" fill="#4e4a45">Benchmark run</text>
<text x="18" y="{height / 2}" text-anchor="middle" font-size="12" fill="#4e4a45" transform="rotate(-90 18 {height / 2})">Latency (ms)</text>
{''.join(y_ticks)}
<line x1="{margin_left}" y1="{margin_top}" x2="{margin_left}" y2="{margin_top + plot_height}" stroke="#5b534b" stroke-width="1.5" />
<line x1="{margin_left}" y1="{margin_top + plot_height}" x2="{width - margin_right}" y2="{margin_top + plot_height}" stroke="#5b534b" stroke-width="1.5" />
<polyline fill="none" stroke="#b4432f" stroke-width="2.5" points="{' '.join(points)}" />
{''.join(point_tags)}
{''.join(x_labels)}
</svg>
"""
    path.write_text(svg, encoding="utf-8")
