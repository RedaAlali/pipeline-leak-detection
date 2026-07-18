import csv
import math
import pickle
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import torch
from sklearn.metrics import accuracy_score, confusion_matrix, precision_recall_fscore_support
from sklearn.model_selection import train_test_split
from sklearn.naive_bayes import GaussianNB
from sklearn.preprocessing import StandardScaler

DATASET_PATH = "data/water_leak_detection_1000_rows.csv"
DEFAULT_MODEL_PATH = "models/torch_gnb_ensemble.pkl"
TEMPERATURE_COLUMNS = ("Temperature (C)", "Temperature (°C)", "Temperature (Â°C)", "Temperature (Ã‚Â°C)")
DEFAULT_THRESHOLD = 0.5
TARGET_TPR = 0.85
MAX_FPR = 0.05
MAX_FNR = 0.05


@dataclass
class DatasetBundle:
    sensor_ids: list[str]
    feature_names: list[str]
    inputs: np.ndarray
    targets: np.ndarray


class TorchBinaryClassifier(torch.nn.Module):
    def __init__(self, input_size):
        super().__init__()
        self.network = torch.nn.Sequential(
            torch.nn.Linear(input_size, 32),
            torch.nn.ReLU(),
            torch.nn.Linear(32, 16),
            torch.nn.ReLU(),
            torch.nn.Linear(16, 1),
        )

    def forward(self, inputs):
        return self.network(inputs)


def parse_timestamp(raw_value):
    if not raw_value:
        return datetime(2024, 1, 1)

    for pattern in ("%m/%d/%Y %H:%M", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return datetime.strptime(raw_value, pattern)
        except ValueError:
            continue

    try:
        return datetime.fromisoformat(raw_value)
    except ValueError:
        return datetime(2024, 1, 1)


def build_feature_names(sensor_ids):
    return [
        "pressure_psi",
        "flow_rate_scaled",
        "temperature_c",
        "hour_sin",
        "hour_cos",
    ] + [f"sensor_{sensor_id}" for sensor_id in sensor_ids]


def encode_sensor(sensor_id, sensor_ids):
    values = np.zeros(len(sensor_ids), dtype=np.float64)
    if sensor_id in sensor_ids:
        values[sensor_ids.index(sensor_id)] = 1.0
    return values


def resolve_temperature_column(row):
    temperature_column = next((column for column in TEMPERATURE_COLUMNS if column in row), None)
    if temperature_column is None:
        raise KeyError("Temperature column not found in dataset")
    return temperature_column


def feature_vector_from_row(row, sensor_ids):
    timestamp = parse_timestamp(row["Timestamp"])
    minutes = (timestamp.hour * 60) + timestamp.minute
    radians = (2.0 * math.pi * minutes) / 1440.0
    temperature_column = resolve_temperature_column(row)
    base = np.array(
        [
            float(row["Pressure (psi)"]),
            float(row["Flow Rate (L/s)"]),
            float(row[temperature_column]),
            math.sin(radians),
            math.cos(radians),
        ],
        dtype=np.float64,
    )
    return np.concatenate([base, encode_sensor(row["Sensor_ID"], sensor_ids)])


def feature_vector_from_payload(payload, sensor_ids):
    timestamp = parse_timestamp(payload.get("timestamp", ""))
    minutes = (timestamp.hour * 60) + timestamp.minute
    radians = (2.0 * math.pi * minutes) / 1440.0
    segment_id = payload.get("segment_id", "segment_01")
    try:
        segment_index = max(0, int(str(segment_id).split("_")[-1]) - 1)
    except (TypeError, ValueError):
        segment_index = 0

    sensor_id = sensor_ids[segment_index % len(sensor_ids)]
    base = np.array(
        [
            float(payload["pressure_outlet"]),
            float(payload["flow_rate"]) * 180.0,
            float(payload["temperature"]),
            math.sin(radians),
            math.cos(radians),
        ],
        dtype=np.float64,
    )
    return np.concatenate([base, encode_sensor(sensor_id, sensor_ids)])


def load_dataset(csv_path):
    path = Path(csv_path)
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))

    sensor_ids = sorted({row["Sensor_ID"] for row in rows})
    feature_names = build_feature_names(sensor_ids)
    inputs = []
    targets = []
    for row in rows:
        inputs.append(feature_vector_from_row(row, sensor_ids))
        abnormal = 1 if row["Leak Status"] == "1" or row["Burst Status"] == "1" else 0
        targets.append(abnormal)

    return DatasetBundle(
        sensor_ids=sensor_ids,
        feature_names=feature_names,
        inputs=np.asarray(inputs, dtype=np.float64),
        targets=np.asarray(targets, dtype=np.float64),
    )


def safe_divide(numerator, denominator):
    if denominator == 0:
        return 0.0
    return float(numerator) / float(denominator)


def random_oversample(inputs, targets, seed=414):
    rng = np.random.default_rng(seed)
    labels = targets.astype(int)
    classes, counts = np.unique(labels, return_counts=True)
    max_count = counts.max()
    sampled_indices = []

    for class_value, class_count in zip(classes, counts):
        class_indices = np.flatnonzero(labels == class_value)
        if class_count < max_count:
            extra_indices = rng.choice(class_indices, size=max_count - class_count, replace=True)
            class_indices = np.concatenate([class_indices, extra_indices])
        sampled_indices.append(class_indices)

    combined = np.concatenate(sampled_indices)
    rng.shuffle(combined)
    return inputs[combined], targets[combined]


def classification_metrics(targets, probabilities, threshold=DEFAULT_THRESHOLD):
    actual = targets.astype(int)
    predictions = (probabilities >= threshold).astype(int)
    precision, recall, f1, _ = precision_recall_fscore_support(
        actual,
        predictions,
        average="binary",
        zero_division=0,
    )
    accuracy = accuracy_score(actual, predictions)
    tn, fp, fn, tp = confusion_matrix(actual, predictions, labels=[0, 1]).ravel()
    specificity = safe_divide(tn, tn + fp)
    fpr = safe_divide(fp, fp + tn)
    fnr = safe_divide(fn, fn + tp)
    compliance = {
        "target_tpr": TARGET_TPR,
        "max_fpr": MAX_FPR,
        "max_fnr": MAX_FNR,
        "meets_tpr": recall >= TARGET_TPR,
        "meets_fpr": fpr <= MAX_FPR,
        "meets_fnr": fnr <= MAX_FNR,
    }
    compliance["all_targets_met"] = all(
        [compliance["meets_tpr"], compliance["meets_fpr"], compliance["meets_fnr"]]
    )
    return {
        "accuracy": round(float(accuracy), 4),
        "precision": round(float(precision), 4),
        "recall": round(float(recall), 4),
        "f1": round(float(f1), 4),
        "balanced_accuracy": round(float((recall + specificity) / 2.0), 4),
        "tpr": round(float(recall), 4),
        "specificity": round(float(specificity), 4),
        "fpr": round(float(fpr), 4),
        "fnr": round(float(fnr), 4),
        "threshold": round(float(threshold), 4),
        "positive_rate": round(float(predictions.mean()), 4),
        "prevalence": round(float(actual.mean()), 4),
        "confusion_matrix": {
            "tp": int(tp),
            "tn": int(tn),
            "fp": int(fp),
            "fn": int(fn),
        },
        "compliance": compliance,
    }


def threshold_candidates(probabilities):
    grid = np.linspace(0.05, 0.95, 19)
    unique_values = np.unique(np.round(probabilities.astype(np.float64), 4))
    candidates = np.unique(np.concatenate([grid, unique_values, np.array([DEFAULT_THRESHOLD])]))
    return candidates[(candidates >= 0.01) & (candidates <= 0.99)]


def threshold_gap(metrics):
    return round(
        max(0.0, TARGET_TPR - metrics["tpr"])
        + (5.0 * max(0.0, metrics["fpr"] - MAX_FPR))
        + (3.0 * max(0.0, metrics["fnr"] - MAX_FNR)),
        4,
    )


def select_operational_threshold(targets, probabilities):
    evaluations = []
    for threshold in threshold_candidates(probabilities):
        metrics = classification_metrics(targets, probabilities, threshold=float(threshold))
        evaluations.append(
            {
                "threshold": metrics["threshold"],
                "metrics": metrics,
                "compliance_gap": threshold_gap(metrics),
            }
        )

    feasible = [row for row in evaluations if row["metrics"]["compliance"]["all_targets_met"]]
    if feasible:
        ranked = sorted(
            feasible,
            key=lambda row: (
                -row["metrics"]["tpr"],
                row["metrics"]["fpr"],
                row["metrics"]["fnr"],
                -row["metrics"]["balanced_accuracy"],
                -row["threshold"],
            ),
        )
        best = ranked[0]
        selection_reason = "selected_highest_recall_within_spec_limits"
    else:
        ranked = sorted(
            evaluations,
            key=lambda row: (
                row["compliance_gap"],
                -row["metrics"]["tpr"],
                row["metrics"]["fpr"],
                row["metrics"]["fnr"],
                -row["metrics"]["balanced_accuracy"],
                -row["threshold"],
            ),
        )
        best = ranked[0]
        selection_reason = "selected_lowest_compliance_gap_no_threshold_met_all_targets"

    best["selection_reason"] = selection_reason
    return best


def train_torch_classifier(inputs, targets, seed=414, epochs=300, learning_rate=0.001):
    torch.manual_seed(seed)
    model = TorchBinaryClassifier(inputs.shape[1])
    loss_fn = torch.nn.BCEWithLogitsLoss()

    x_tensor = torch.tensor(inputs, dtype=torch.float32)
    y_tensor = torch.tensor(targets.reshape(-1, 1), dtype=torch.float32)

    model.train()
    for _ in range(epochs):
        model.zero_grad(set_to_none=True)
        logits = model(x_tensor)
        loss = loss_fn(logits, y_tensor)
        loss.backward()
        with torch.no_grad():
            for parameter in model.parameters():
                parameter -= learning_rate * parameter.grad

    return model


def predict_torch_classifier(model, inputs):
    model.eval()
    with torch.no_grad():
        x_tensor = torch.tensor(inputs, dtype=torch.float32)
        logits = model(x_tensor)
        probabilities = torch.sigmoid(logits).cpu().numpy().reshape(-1)
    return probabilities.astype(np.float64)


def build_artifact(
    dataset,
    scaler,
    gnb_model,
    torch_model,
    ensemble_weights,
    metrics,
    decision_source,
    decision_policy,
):
    return {
        "version": 3,
        "target": "abnormal_event",
        "sensor_ids": dataset.sensor_ids,
        "feature_names": dataset.feature_names,
        "scaler": scaler,
        "gnb_model": gnb_model,
        "torch_model": {
            "input_size": len(dataset.feature_names),
            "state_dict": {key: value.detach().cpu() for key, value in torch_model.state_dict().items()},
        },
        "ensemble": {
            "weights": ensemble_weights,
            "threshold": decision_policy["threshold"],
            "decision_source": decision_source,
        },
        "metrics": metrics,
        "decision_policy": decision_policy,
    }


def train_ensemble_from_dataset(csv_path=DATASET_PATH, seed=414):
    dataset = load_dataset(csv_path)
    x_train, x_validation, y_train, y_validation = train_test_split(
        dataset.inputs,
        dataset.targets,
        test_size=0.2,
        random_state=seed,
        stratify=dataset.targets.astype(int),
    )

    scaler = StandardScaler()
    x_train_scaled = scaler.fit_transform(x_train)
    x_validation_scaled = scaler.transform(x_validation)
    x_train_balanced, y_train_balanced = random_oversample(x_train_scaled, y_train, seed=seed)

    gnb_model = GaussianNB()
    gnb_model.fit(x_train_balanced, y_train_balanced)
    torch_model = train_torch_classifier(x_train_balanced, y_train_balanced, seed=seed)

    torch_validation = predict_torch_classifier(torch_model, x_validation_scaled)
    gnb_validation = gnb_model.predict_proba(x_validation_scaled)[:, 1]

    torch_default_metrics = classification_metrics(y_validation, torch_validation)
    gnb_default_metrics = classification_metrics(y_validation, gnb_validation)

    torch_weight = max(torch_default_metrics["f1"], 0.05)
    gnb_weight = max(gnb_default_metrics["f1"], 0.05)
    weight_sum = torch_weight + gnb_weight
    ensemble_weights = {
        "torch": round(torch_weight / weight_sum, 4),
        "gnb": round(gnb_weight / weight_sum, 4),
    }

    ensemble_validation = (
        (ensemble_weights["torch"] * torch_validation)
        + (ensemble_weights["gnb"] * gnb_validation)
    )

    torch_policy = select_operational_threshold(y_validation, torch_validation)
    gnb_policy = select_operational_threshold(y_validation, gnb_validation)
    ensemble_policy = select_operational_threshold(y_validation, ensemble_validation)

    deployment_candidates = {
        "torch": torch_policy,
        "gnb": gnb_policy,
        "ensemble": ensemble_policy,
    }
    decision_source = min(
        deployment_candidates,
        key=lambda source: (
            deployment_candidates[source]["compliance_gap"],
            -deployment_candidates[source]["metrics"]["tpr"],
            deployment_candidates[source]["metrics"]["fpr"],
            deployment_candidates[source]["metrics"]["fnr"],
            -deployment_candidates[source]["metrics"]["balanced_accuracy"],
        ),
    )
    decision_policy = {
        "decision_source": decision_source,
        "threshold": deployment_candidates[decision_source]["threshold"],
        "compliance_gap": deployment_candidates[decision_source]["compliance_gap"],
        "selection_reason": deployment_candidates[decision_source]["selection_reason"],
    }

    metrics = {
        "torch_validation": {
            "default": torch_default_metrics,
            "operational": torch_policy["metrics"],
            "compliance_gap": torch_policy["compliance_gap"],
            "selection_reason": torch_policy["selection_reason"],
        },
        "gnb_validation": {
            "default": gnb_default_metrics,
            "operational": gnb_policy["metrics"],
            "compliance_gap": gnb_policy["compliance_gap"],
            "selection_reason": gnb_policy["selection_reason"],
        },
        "ensemble_validation": {
            "default": classification_metrics(y_validation, ensemble_validation),
            "operational": ensemble_policy["metrics"],
            "compliance_gap": ensemble_policy["compliance_gap"],
            "selection_reason": ensemble_policy["selection_reason"],
        },
        "training_rows": int(len(x_train)),
        "balanced_training_rows": int(len(x_train_balanced)),
        "validation_rows": int(len(x_validation)),
        "positive_class_ratio": round(float(dataset.targets.mean()), 4),
    }

    return build_artifact(
        dataset,
        scaler,
        gnb_model,
        torch_model,
        ensemble_weights,
        metrics,
        decision_source,
        decision_policy,
    )


def save_artifact(artifact, model_path):
    path = Path(model_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        pickle.dump(artifact, handle)


def load_artifact(model_path):
    path = Path(model_path)
    with path.open("rb") as handle:
        artifact = pickle.load(handle)

    torch_model = TorchBinaryClassifier(artifact["torch_model"]["input_size"])
    torch_model.load_state_dict(artifact["torch_model"]["state_dict"])
    torch_model.eval()
    artifact["torch_model"] = torch_model
    return artifact


def predict_with_artifact(artifact, payload):
    sensor_ids = artifact["sensor_ids"]
    feature_vector = feature_vector_from_payload(payload, sensor_ids)
    scaled = artifact["scaler"].transform(feature_vector.reshape(1, -1))
    torch_probability = float(predict_torch_classifier(artifact["torch_model"], scaled)[0])
    gnb_probability = float(artifact["gnb_model"].predict_proba(scaled)[0][1])
    weights = artifact["ensemble"]["weights"]
    ensemble_probability = (weights["torch"] * torch_probability) + (weights["gnb"] * gnb_probability)
    decision_source = artifact.get("decision_policy", {}).get(
        "decision_source",
        artifact["ensemble"].get("decision_source", "ensemble"),
    )
    threshold = float(artifact["ensemble"].get("threshold", DEFAULT_THRESHOLD))
    probability_by_source = {
        "torch": torch_probability,
        "gnb": gnb_probability,
        "ensemble": ensemble_probability,
    }
    decision_probability = probability_by_source.get(decision_source, ensemble_probability)
    classification = "abnormal" if decision_probability >= threshold else "normal"
    return {
        "torch_probability": torch_probability,
        "gnb_probability": gnb_probability,
        "ensemble_probability": ensemble_probability,
        "decision_source": decision_source,
        "decision_probability": decision_probability,
        "decision_threshold": threshold,
        "classification": classification,
    }
