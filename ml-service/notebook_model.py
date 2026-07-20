from __future__ import annotations

from collections import deque
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

WINDOW_SIZE = 5
DEFAULT_THRESHOLD = 0.5
MODEL_RELATIVE_PATH = Path("ai-model") / "best_leak_detection_model.joblib"
FEATURE_ORDER = ("Pressure", "Flow", "Temp")


def resolve_model_path(explicit_path: str | None = None) -> Path:
    if explicit_path:
        return Path(explicit_path).resolve()
    return (Path(__file__).resolve().parents[1] / MODEL_RELATIVE_PATH).resolve()


def load_model(model_path: str | None = None):
    return joblib.load(resolve_model_path(model_path))


def new_segment_window():
    return deque(maxlen=WINDOW_SIZE)


def reading_from_payload(payload):
    return {
        "Pressure": float(payload["pressure_outlet"]),
        "Flow": float(payload["flow_rate"]) * 180.0,
        "Temp": float(payload["temperature"]),
    }


def normalize_window(window):
    if not window:
        raise ValueError("Cannot build notebook features from an empty segment window.")

    readings = list(window)
    while len(readings) < WINDOW_SIZE:
        readings.insert(0, dict(readings[0]))
    return readings[-WINDOW_SIZE:]


def build_window_features(window):
    readings = normalize_window(window)
    feature_map = {}

    for offset, reading in zip(range(WINDOW_SIZE - 1, -1, -1), readings):
        feature_map[f"Pressure_t-{offset}"] = reading["Pressure"]
        feature_map[f"Flow_t-{offset}"] = reading["Flow"]
        feature_map[f"Temp_t-{offset}"] = reading["Temp"]

    for name in FEATURE_ORDER:
        values = np.asarray([reading[name] for reading in readings], dtype=np.float64)
        feature_map[f"{name}_window_mean"] = float(values.mean())
        feature_map[f"{name}_window_std"] = float(values.std(ddof=1)) if len(values) > 1 else 0.0
        feature_map[f"{name}_window_range"] = float(values.max() - values.min())
        feature_map[f"{name}_delta_t4_t0"] = float(values[-1] - values[0])

    return feature_map


def feature_vector(model, window):
    features = build_window_features(window)
    columns = list(getattr(model, "feature_names_in_", []))
    if not columns:
        columns = list(features.keys())
    frame = pd.DataFrame([{column: features[column] for column in columns}], columns=columns)
    return frame, features


def predict_window(model, window, threshold: float = DEFAULT_THRESHOLD):
    values, features = feature_vector(model, window)
    probability = float(model.predict_proba(values)[0][1])
    classification = "abnormal" if probability >= threshold else "normal"
    return {
        "probability": probability,
        "classification": classification,
        "threshold": float(threshold),
        "features": features,
        "window_size": len(normalize_window(window)),
    }
