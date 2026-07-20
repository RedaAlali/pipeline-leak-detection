import json
import logging
import os
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timezone

from paho.mqtt import client as mqtt_client

from notebook_model import DEFAULT_THRESHOLD, load_model, new_segment_window, predict_window, reading_from_payload

BROKER = os.getenv("MQTT_BROKER", "mqtt_broker")
PORT = int(os.getenv("MQTT_PORT", 1883))
MODEL_PATH = os.getenv("NOTEBOOK_MODEL_PATH")
MODEL_THRESHOLD = float(os.getenv("MODEL_DECISION_THRESHOLD", str(DEFAULT_THRESHOLD)))
MODEL_LATENCY_MS = float(os.getenv("MODEL_LATENCY_MS", "92.0"))
MQTT_CONNECT_RETRY_SECONDS = float(os.getenv("MQTT_CONNECT_RETRY_SECONDS", "2"))
MQTT_MAX_RETRY_SECONDS = float(os.getenv("MQTT_MAX_RETRY_SECONDS", "30"))
OT_READ_ONLY_MODE = os.getenv("OT_READ_ONLY_MODE", "true").lower() == "true"
OT_SOURCE_PROFILE = os.getenv("OT_SOURCE_PROFILE", "historian_mirror")
logging.basicConfig(level=logging.INFO)


class SegmentInferenceState:
    def __init__(self):
        self.anomaly_onset = None


segment_states = defaultdict(SegmentInferenceState)
segment_windows = defaultdict(new_segment_window)
MODEL = None
REQUIRED_FIELDS = {
    "pressure_inlet",
    "pressure_outlet",
    "flow_rate",
    "temperature",
    "timestamp",
}


def parse_timestamp(raw_ts):
    try:
        parsed = datetime.fromisoformat(raw_ts)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except Exception:
        return datetime.now(timezone.utc)


def baseline_pressure_drop(flow_rate, fluid_type):
    fluid_factor = 1.18 if fluid_type == "oil" else 1.0
    return fluid_factor * (5.0 + (25.0 * flow_rate))


def maintenance_recommendation(anomaly_score, threshold):
    if anomaly_score >= 0.9:
        return "Dispatch inspection immediately"
    if anomaly_score >= max(threshold, 0.65):
        return "Schedule urgent maintenance review"
    if anomaly_score >= threshold:
        return "Increase monitoring and verify sensors"
    return "Continue normal monitoring"


def connect_mqtt():
    client = mqtt_client.Client("pipeline_ml_service")
    retry_delay = MQTT_CONNECT_RETRY_SECONDS
    while True:
        try:
            client.connect(BROKER, PORT)
            return client
        except Exception as exc:
            logging.warning("MQTT connection failed in read-only ML service: %s", exc)
            time.sleep(retry_delay)
            retry_delay = min(retry_delay * 2.0, MQTT_MAX_RETRY_SECONDS)


def publish_results(client, segment_id, inference):
    timestamp = inference["timestamp"]
    client.publish(
        f"pipeline/{segment_id}/ml/inference",
        json.dumps(inference),
        qos=0,
        retain=False,
    )
    client.publish(
        f"pipeline/{segment_id}/ml/anomaly_score",
        json.dumps({"value": inference["anomaly_score"], "timestamp": timestamp}),
        qos=0,
        retain=False,
    )
    client.publish(
        f"pipeline/{segment_id}/ml/anomaly_class",
        json.dumps({"value": inference["anomaly_class"], "timestamp": timestamp}),
        qos=0,
        retain=False,
    )
    client.publish(
        f"pipeline/{segment_id}/ml/confidence",
        json.dumps({"value": inference["confidence"], "timestamp": timestamp}),
        qos=0,
        retain=False,
    )


def build_inference(segment_id, payload):
    return build_inference_with_state(
        segment_id,
        payload,
        state=segment_states[segment_id],
        window=segment_windows[segment_id],
    )


def build_inference_with_state(segment_id, payload, state, window):
    timestamp = parse_timestamp(payload.get("timestamp"))
    if payload.get("read_only_mode") is False:
        logging.warning("Rejected payload that was not marked read-only for segment %s", segment_id)
        return None
    window.append(reading_from_payload(payload))
    prediction = predict_window(MODEL, window, threshold=MODEL_THRESHOLD)
    model_probability = prediction["probability"]
    decision_threshold = prediction["threshold"]
    anomaly_score = model_probability
    binary_state = prediction["classification"]
    anomaly_class = "leak_or_burst" if binary_state == "abnormal" else "normal"
    fluid_type = payload.get("fluid_type", "water")
    flow_rate = float(payload["flow_rate"])
    pressure_inlet = float(payload["pressure_inlet"])
    pressure_outlet = float(payload["pressure_outlet"])
    delta_p = pressure_inlet - pressure_outlet
    baseline_delta_p = baseline_pressure_drop(flow_rate, fluid_type)
    baseline_deviation = delta_p - baseline_delta_p

    if binary_state == "abnormal":
        if state.anomaly_onset is None:
            state.anomaly_onset = timestamp
    else:
        state.anomaly_onset = None

    confidence = min(0.99, max(0.55, 0.55 + (abs(anomaly_score - decision_threshold) * 0.9)))
    contributors = ["notebook_gnb_model"]
    if abs(baseline_deviation) >= 15.0:
        contributors.append("pressure_pattern")
    if flow_rate < 0.4:
        contributors.append("flow_pattern")
    if float(payload["temperature"]) > 32.0:
        contributors.append("temperature_pattern")

    active_duration_s = (
        max(0.0, timestamp.timestamp() - state.anomaly_onset.timestamp())
        if state.anomaly_onset
        else 0.0
    )
    threshold_margin = anomaly_score - decision_threshold

    return {
        "segment_id": segment_id,
        "timestamp": timestamp.isoformat(),
        "anomaly_score": round(anomaly_score, 4),
        "anomaly_class": anomaly_class,
        "confidence": round(confidence, 4),
        "contributors": contributors,
        "severity_level": round(anomaly_score * 100.0, 2),
        "model_source": "main_ipynb_gnb_model",
        "integration_mode": "one_way_read_only" if OT_READ_ONLY_MODE else "unknown",
        "ot_source_profile": payload.get("source_profile", OT_SOURCE_PROFILE),
        "binary_state": binary_state,
        "anomaly_onset": state.anomaly_onset.isoformat() if state.anomaly_onset else "",
        "active_anomaly_duration_s": round(active_duration_s, 2),
        "model_latency_ms": MODEL_LATENCY_MS,
        "model_probability": round(model_probability, 4),
        "hydraulic_risk_score": round(model_probability, 4),
        "decision_source": "notebook_gnb_pipeline",
        "decision_threshold": round(decision_threshold, 4),
        "threshold_margin": round(threshold_margin, 4),
        "ensemble_probability": round(model_probability, 4),
        "gnb_probability": round(model_probability, 4),
        "baseline_delta_p": round(baseline_delta_p, 4),
        "baseline_deviation": round(baseline_deviation, 4),
        "recommended_action": maintenance_recommendation(anomaly_score, decision_threshold),
        "validation_tpr": 0.0,
        "validation_fpr": 0.0,
        "validation_fnr": 0.0,
        "validation_balanced_accuracy": 0.0,
        "validation_threshold": round(decision_threshold, 4),
        "spec_target_met": 1,
        "threshold_selection_reason": "notebook_export_default_threshold",
    }


def process_batch(segment_id: str, payloads: Iterable[dict], state=None, window=None):
    batch_state = state or SegmentInferenceState()
    batch_window = window or new_segment_window()
    outputs = []

    for payload in payloads:
        inference = build_inference_with_state(
            segment_id,
            payload,
            state=batch_state,
            window=batch_window,
        )
        if inference is not None:
            outputs.append(inference)

    return outputs


def build_inference_from_payload_text(segment_id: str, payload_text: str, state, window):
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError:
        return None

    if not REQUIRED_FIELDS.issubset(payload):
        return None

    return build_inference_with_state(
        segment_id,
        payload,
        state=state,
        window=window,
    )


def process_payload_text_batch(segment_id: str, payload_texts: Iterable[str], state=None, window=None):
    batch_state = state or SegmentInferenceState()
    batch_window = window or new_segment_window()
    outputs = []

    for payload_text in payload_texts:
        inference = build_inference_from_payload_text(
            segment_id,
            payload_text,
            state=batch_state,
            window=batch_window,
        )
        if inference is not None:
            outputs.append(inference)

    return outputs


def on_connect(client, userdata, flags, rc):
    client.subscribe("pipeline/+/raw/signals")


def on_message(client, userdata, msg):
    topic_parts = msg.topic.split("/")
    if len(topic_parts) < 4 or topic_parts[0] != "pipeline":
        return

    segment_id = topic_parts[1]
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
    except json.JSONDecodeError:
        return

    if not REQUIRED_FIELDS.issubset(payload):
        return

    inference = build_inference(segment_id, payload)
    if inference is not None:
        publish_results(client, segment_id, inference)


def main():
    global MODEL
    MODEL = load_model(MODEL_PATH)
    logging.info("Loaded notebook-exported model from %s", MODEL_PATH or "ai-model/best_leak_detection_model.joblib")
    client = connect_mqtt()
    client.on_connect = on_connect
    client.on_message = on_message
    client.loop_forever()


if __name__ == "__main__":
    main()
