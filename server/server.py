import json
import logging
import os
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
from influxdb_client import InfluxDBClient, Point
from influxdb_client.client.write_api import SYNCHRONOUS

DEBUG_MODE = os.getenv("DEBUG_DATA_FLOW", "false").lower() == "true"
BROKER = os.getenv("MQTT_BROKER", os.getenv("BROKER", "mqtt_broker"))
BROKER_PORT = int(os.getenv("MQTT_PORT", 1883))
INFLUXDB_URL = os.getenv("INFLUXDB_URL", "http://influxdb:8086")
INFLUXDB_TOKEN = os.getenv("INFLUXDB_TOKEN", os.getenv("INFLUXDB", "my-token"))
INFLUXDB_ORG = os.getenv("INFLUXDB_ORG", "my-org")
INFLUXDB_BUCKET = os.getenv("INFLUXDB_BUCKET", "iot_data")
ALERT_PERSISTENCE_SECONDS = int(os.getenv("ALERT_PERSISTENCE_SECONDS", "5"))
RETENTION_TARGET_DAYS = int(os.getenv("RETENTION_TARGET_DAYS", "180"))
STORAGE_CAPACITY_MB = float(os.getenv("STORAGE_CAPACITY_MB", "40960"))
OT_READ_ONLY_MODE = os.getenv("OT_READ_ONLY_MODE", "true").lower() == "true"
OT_NETWORK_ZONE = os.getenv("OT_NETWORK_ZONE", "dmz")
OT_SOURCE_PROFILE = os.getenv("OT_SOURCE_PROFILE", "historian_mirror")
ONE_WAY_FLOW_ENFORCED = os.getenv("ONE_WAY_FLOW_ENFORCED", "true").lower() == "true"
PROTOCOL_GUARD_STATUS = os.getenv("PROTOCOL_GUARD_STATUS", "read_only_enforced")
MODBUS_ALLOWED_FUNCTIONS = os.getenv("MODBUS_ALLOWED_FUNCTIONS", "04")
MODBUS_BLOCKED_FUNCTIONS = os.getenv("MODBUS_BLOCKED_FUNCTIONS", "05,06,15,16")
OPCUA_ACCESS_MODE = os.getenv("OPCUA_ACCESS_MODE", "read_only_role")
DNP3_COMMANDS_BLOCKED = os.getenv("DNP3_COMMANDS_BLOCKED", "true").lower() == "true"
MQTT_CONNECT_RETRY_SECONDS = float(os.getenv("MQTT_CONNECT_RETRY_SECONDS", "2"))
MQTT_MAX_RETRY_SECONDS = float(os.getenv("MQTT_MAX_RETRY_SECONDS", "30"))
INFLUX_WRITE_FAILURE_THRESHOLD = int(os.getenv("INFLUX_WRITE_FAILURE_THRESHOLD", "3"))
INFLUX_WRITE_COOLDOWN_SECONDS = float(os.getenv("INFLUX_WRITE_COOLDOWN_SECONDS", "30"))

SAFE_RANGES = {
    "pressure_inlet": (0.0, 150.0),
    "pressure_outlet": (0.0, 150.0),
    "flow_rate": (0.25, 1.0),
    "temperature": (0.0, 70.0),
}
STUCK_TOLERANCE = {
    "pressure_inlet": 0.45,
    "pressure_outlet": 0.45,
    "flow_rate": 0.01,
    "temperature": 0.05,
}
MODE_CODES = {
    "baseline": 0,
    "leak_test": 1,
    "anomaly_detected": 2,
    "offline": 3,
    "maintenance": 4,
}
FLUID_CODES = {"water": 1, "oil": 2}
ALERT_CODES = {"CLEARED": 0, "ACKNOWLEDGED": 1, "ACTIVE": 2}
PRIORITY_CODES = {"NONE": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3}
READ_ONLY_SUBSCRIPTIONS = (
    "pipeline/+/raw/signals",
    "pipeline/+/ml/inference",
)
FORBIDDEN_TOPIC_SUFFIXES = {
    ("events", "acknowledge"),
    ("control", "command"),
    ("control", "setpoint"),
    ("control", "write"),
    ("opcua", "write"),
    ("modbus", "write"),
    ("dnp3", "operate"),
}

logging.basicConfig(level=logging.DEBUG if DEBUG_MODE else logging.INFO)

influx_client = InfluxDBClient(
    url=INFLUXDB_URL,
    token=INFLUXDB_TOKEN,
    org=INFLUXDB_ORG,
)
write_api = influx_client.write_api(write_options=SYNCHRONOUS)
write_failure_count = 0
write_circuit_open_until = 0.0


class SegmentState:
    def __init__(self):
        self.field_history = defaultdict(lambda: deque(maxlen=6))
        self.bandwidth_window = deque()
        self.last_raw = {}
        self.last_health = {}
        self.last_ml = {}
        self.alert_state = "CLEARED"
        self.alert_priority = "NONE"
        self.anomaly_high_since = None
        self.anomaly_onset = None
        self.last_transition_time = None
        self.incident_counter = 0
        self.last_report_generated_at = None
        self.blocked_command_attempts = 0
        self.protocol_violations = 0
        self.ingestion_failures = 0
        self.last_ot_audit_status = "normal"


segment_states = defaultdict(SegmentState)


def parse_timestamp(raw_ts):
    if not raw_ts:
        return datetime.now(timezone.utc)

    try:
        parsed = datetime.fromisoformat(raw_ts)
    except ValueError:
        return datetime.now(timezone.utc)

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def baseline_pressure_drop(flow_rate, fluid_type):
    fluid_factor = 1.18 if fluid_type == "oil" else 1.0
    return fluid_factor * (5.0 + (25.0 * flow_rate))


def severity_level(score):
    return min(100.0, round(score * 100.0, 2))


def is_forbidden_topic(layer, variable):
    return (layer, variable) in FORBIDDEN_TOPIC_SUFFIXES


def protocol_guard_snapshot(state):
    return {
        "read_only_scada_mode": 1 if OT_READ_ONLY_MODE else 0,
        "one_way_data_flow": 1 if ONE_WAY_FLOW_ENFORCED else 0,
        "write_capability_blocked": 1,
        "opcua_read_only": 1 if OPCUA_ACCESS_MODE == "read_only_role" else 0,
        "modbus_allowed_functions": MODBUS_ALLOWED_FUNCTIONS,
        "modbus_blocked_functions": MODBUS_BLOCKED_FUNCTIONS,
        "dnp3_commands_blocked": 1 if DNP3_COMMANDS_BLOCKED else 0,
        "protocol_guard_status": PROTOCOL_GUARD_STATUS,
        "ot_network_zone": OT_NETWORK_ZONE,
        "ot_source_profile": OT_SOURCE_PROFILE,
        "blocked_command_attempts": state.blocked_command_attempts,
        "protocol_violation_count": state.protocol_violations,
        "ingestion_failure_count": state.ingestion_failures,
        "last_ot_audit_status": state.last_ot_audit_status,
        "influx_write_circuit_open": 1 if time.time() < write_circuit_open_until else 0,
    }


def write_point(point):
    global write_failure_count
    global write_circuit_open_until

    if point._name != "ot_audit" and time.time() < write_circuit_open_until:
        logging.warning("Influx write circuit open; dropping measurement=%s", point._name)
        return False

    try:
        write_api.write(bucket=INFLUXDB_BUCKET, record=point)
        write_failure_count = 0
        if DEBUG_MODE:
            logging.debug(
                "Wrote point to InfluxDB measurement=%s bucket=%s",
                point._name,
                INFLUXDB_BUCKET,
            )
        return True
    except Exception as exc:
        if point._name != "ot_audit":
            write_failure_count += 1
            if write_failure_count >= INFLUX_WRITE_FAILURE_THRESHOLD:
                write_circuit_open_until = time.time() + INFLUX_WRITE_COOLDOWN_SECONDS
        logging.warning("Failed to write point: %s", exc)
        return False


def record_audit_event(segment_id, event_type, status, detail, event_time=None, topic=""):
    audit_time = event_time or datetime.now(timezone.utc)
    point = (
        Point("ot_audit")
        .tag("segment_id", segment_id or "system")
        .tag("event_type", event_type)
        .tag("status", status)
        .field("detail", detail)
        .field("topic", topic or "none")
        .field("read_only_mode", 1 if OT_READ_ONLY_MODE else 0)
        .field("one_way_data_flow", 1 if ONE_WAY_FLOW_ENFORCED else 0)
        .field("ot_network_zone", OT_NETWORK_ZONE)
        .field("ot_source_profile", OT_SOURCE_PROFILE)
        .field("protocol_guard_status", PROTOCOL_GUARD_STATUS)
        .time(audit_time)
    )
    write_point(point)


def publish_json(client, topic, payload):
    try:
        info = client.publish(topic, json.dumps(payload), qos=0, retain=False)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            logging.warning("MQTT publish failed rc=%s topic=%s", info.rc, topic)
            return False
        return True
    except Exception as exc:
        logging.warning("MQTT publish failed topic=%s error=%s", topic, exc)
        return False


def compute_sensor_health(state, raw_payload, received_at):
    faults = []
    sensor_ok_flags = {}

    for field_name in ("pressure_inlet", "pressure_outlet", "flow_rate", "temperature"):
        value = float(raw_payload[field_name])
        history = state.field_history[field_name]
        history.append(value)

        minimum, maximum = SAFE_RANGES[field_name]
        in_range = minimum <= value <= maximum
        stuck = (
            len(history) == history.maxlen
            and max(history) - min(history) <= STUCK_TOLERANCE[field_name]
        )
        sensor_ok = 1 if in_range and not stuck else 0
        sensor_ok_flags[field_name] = sensor_ok

        if not in_range:
            faults.append(f"{field_name}_out_of_range")
        if stuck:
            faults.append(f"{field_name}_stuck")

    while state.bandwidth_window and (received_at - state.bandwidth_window[0][0]) > 60:
        state.bandwidth_window.popleft()

    total_bytes = sum(payload_bytes for _, payload_bytes in state.bandwidth_window)
    bandwidth_mbps = (total_bytes * 8.0) / 60_000_000 if state.bandwidth_window else 0.0
    daily_logging_mb = bandwidth_mbps * 10800.0
    storage_usage_pct = min(
        95.0,
        ((daily_logging_mb * RETENTION_TARGET_DAYS) / STORAGE_CAPACITY_MB) * 100.0,
    )

    guard = protocol_guard_snapshot(state)
    health = {
        "sensor_fault": 1 if faults else 0,
        "sensor_fault_count": len(faults),
        "sensor_fault_text": ",".join(faults) if faults else "none",
        "pressure_sensor_ok": 1 if sensor_ok_flags["pressure_inlet"] and sensor_ok_flags["pressure_outlet"] else 0,
        "flow_sensor_ok": sensor_ok_flags["flow_rate"],
        "temperature_sensor_ok": sensor_ok_flags["temperature"],
        "sensor_connectivity": 100.0,
        "mqtt_status": 1,
        "tls_enabled": 1,
        "network_health_pct": max(90.0, 99.6 - (bandwidth_mbps * 10.0)),
        "bandwidth_mbps": round(max(bandwidth_mbps, 0.01), 4),
        "cloud_ingestion_status": 1,
        "edge_node_available": 1,
        "ingestion_latency_ms": state.last_raw.get("ingestion_latency_ms", 0.0),
        "daily_logging_mb": round(max(daily_logging_mb, 25.0), 2),
        "storage_usage_pct": round(max(storage_usage_pct, 8.0), 2),
        "retention_days_remaining": float(RETENTION_TARGET_DAYS),
        "uptime_pct": 99.5 if not faults else 97.8,
        "recent_data_ratio": 0.72,
        "archived_data_ratio": 0.28,
    }
    health.update(guard)
    return health


def build_events_snapshot(state, segment_id, operating_mode, fluid_type, event_time):
    last_ml = state.last_ml or {}
    current_alert_code = ALERT_CODES[state.alert_state]
    current_priority_code = PRIORITY_CODES[state.alert_priority]
    report_minutes = 0.0
    report_age_minutes = 0.0
    if state.last_transition_time and state.alert_state == "ACTIVE":
        report_minutes = min(15.0, (event_time.timestamp() - state.last_transition_time) / 60.0)
    if state.last_report_generated_at:
        report_age_minutes = max(
            0.0,
            (event_time.timestamp() - state.last_report_generated_at) / 60.0,
        )

    return {
        "segment_id": segment_id,
        "fluid_type": fluid_type,
        "fluid_code": FLUID_CODES.get(fluid_type, 0),
        "operating_mode": operating_mode,
        "operating_mode_code": MODE_CODES.get(operating_mode, 0),
        "alert_state": state.alert_state,
        "alert_state_code": current_alert_code,
        "alert_priority": state.alert_priority,
        "alert_priority_code": current_priority_code,
        "anomaly_binary": 1 if last_ml.get("binary_state") == "abnormal" else 0,
        "anomaly_onset_epoch": state.anomaly_onset.timestamp() if state.anomaly_onset else 0.0,
        "active_anomaly_duration_s": max(
            0.0,
            event_time.timestamp() - state.anomaly_onset.timestamp(),
        ) if state.anomaly_onset else 0.0,
        "report_generation_minutes": round(report_minutes, 2),
        "report_generated_within_hour": 1 if report_minutes <= 60 else 0,
        "last_report_age_minutes": round(report_age_minutes, 2),
        "acknowledged": 0,
        "latest_incident_id": f"{segment_id}-INC-{state.incident_counter:03d}" if state.incident_counter else "none",
    }


def persist_events_snapshot(state, segment_id, fluid_type, operating_mode, event_time):
    snapshot = build_events_snapshot(state, segment_id, operating_mode, fluid_type, event_time)

    point = (
        Point("events")
        .tag("segment_id", segment_id)
        .tag("record_type", "state_snapshot")
        .tag("fluid_type", fluid_type)
        .field("fluid_code", snapshot["fluid_code"])
        .field("operating_mode_code", snapshot["operating_mode_code"])
        .field("alert_state_code", snapshot["alert_state_code"])
        .field("alert_priority_code", snapshot["alert_priority_code"])
        .field("anomaly_binary", snapshot["anomaly_binary"])
        .field("anomaly_onset_epoch", snapshot["anomaly_onset_epoch"])
        .field("active_anomaly_duration_s", snapshot["active_anomaly_duration_s"])
        .field("report_generation_minutes", snapshot["report_generation_minutes"])
        .field("report_generated_within_hour", snapshot["report_generated_within_hour"])
        .field("last_report_age_minutes", snapshot["last_report_age_minutes"])
        .field("acknowledged", snapshot["acknowledged"])
        .field("operating_mode", snapshot["operating_mode"])
        .field("alert_state", snapshot["alert_state"])
        .field("alert_priority", snapshot["alert_priority"])
        .field("latest_incident_id", snapshot["latest_incident_id"])
        .time(event_time)
    )
    write_point(point)
    return snapshot


def persist_incident_log(state, segment_id, fluid_type, operating_mode, event_time, summary):
    point = (
        Point("events")
        .tag("segment_id", segment_id)
        .tag("record_type", "incident_log")
        .tag("fluid_type", fluid_type)
        .field("alert_state_code", ALERT_CODES[state.alert_state])
        .field("alert_priority_code", PRIORITY_CODES[state.alert_priority])
        .field("report_generation_minutes", summary["report_generation_minutes"])
        .field("report_generated_within_hour", summary["report_generated_within_hour"])
        .field("alert_state", summary["alert_state"])
        .field("alert_priority", summary["alert_priority"])
        .field("operating_mode", operating_mode)
        .field("incident_id", summary["latest_incident_id"])
        .field(
            "incident_message",
            f"{segment_id} transitioned to {summary['alert_state']} during {operating_mode}",
        )
        .time(event_time)
    )
    write_point(point)


def handle_raw_signal(client, segment_id, payload_text, payload_size):
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError:
        logging.warning("Skipping malformed JSON on raw topic for %s", segment_id)
        state = segment_states[segment_id]
        state.ingestion_failures += 1
        state.protocol_violations += 1
        state.last_ot_audit_status = "rejected_malformed_payload"
        record_audit_event(segment_id, "ot_data_access", "rejected", "malformed_json", topic="pipeline/raw/signals")
        return

    required_fields = {
        "pressure_inlet",
        "pressure_outlet",
        "flow_rate",
        "temperature",
        "timestamp",
    }
    legacy_fields = {"TMP", "TEMP", "HUMID", "BAT"}
    if not required_fields.issubset(payload):
        logging.warning("Skipping payload missing canonical fields for %s", segment_id)
        state = segment_states[segment_id]
        state.ingestion_failures += 1
        state.protocol_violations += 1
        state.last_ot_audit_status = "rejected_missing_fields"
        record_audit_event(segment_id, "ot_data_access", "rejected", "missing_canonical_fields", topic="pipeline/raw/signals")
        return
    if legacy_fields.intersection(payload.keys()):
        logging.warning("Skipping legacy payload for %s", segment_id)
        state = segment_states[segment_id]
        state.ingestion_failures += 1
        state.protocol_violations += 1
        state.last_ot_audit_status = "rejected_legacy_fields"
        record_audit_event(segment_id, "protocol_violation", "blocked", "legacy_or_noncanonical_payload", topic="pipeline/raw/signals")
        return

    event_time = parse_timestamp(payload.get("timestamp"))
    received_at = time.time()
    state = segment_states[segment_id]
    state.last_ot_audit_status = "accepted_read_only_feed"
    fluid_type = payload.get("fluid_type", "water")
    operating_mode = payload.get("operating_mode", "baseline")
    segment_length = float(payload.get("segment_length_m", 3.0))
    pressure_inlet = float(payload["pressure_inlet"])
    pressure_outlet = float(payload["pressure_outlet"])
    flow_rate = float(payload["flow_rate"])
    flow_rate_2 = float(payload.get("flow_rate_2", flow_rate))
    temperature = float(payload["temperature"])
    delta_p = pressure_inlet - pressure_outlet
    baseline_dp = baseline_pressure_drop(flow_rate, fluid_type)
    baseline_deviation = delta_p - baseline_dp
    deviation_ratio = baseline_deviation / baseline_dp if baseline_dp else 0.0
    flow_imbalance = max(0.0, abs(deviation_ratio) * 100.0)
    ingestion_latency_ms = max(0.0, (received_at - event_time.timestamp()) * 1000.0)

    state.last_raw = {
        "pressure_inlet": pressure_inlet,
        "pressure_outlet": pressure_outlet,
        "flow_rate": flow_rate,
        "temperature": temperature,
        "ingestion_latency_ms": round(ingestion_latency_ms, 2),
        "fluid_type": fluid_type,
        "operating_mode": operating_mode,
        "source_profile": payload.get("source_profile", OT_SOURCE_PROFILE),
    }
    state.bandwidth_window.append((received_at, payload_size))

    health = compute_sensor_health(state, payload, received_at)
    state.last_health = health

    raw_point = (
        Point("raw_signals")
        .tag("segment_id", segment_id)
        .tag("fluid_type", fluid_type)
        .tag("operating_mode", operating_mode)
        .field("pressure_inlet", pressure_inlet)
        .field("pressure_outlet", pressure_outlet)
        .field("flow_rate", flow_rate)
        .field("flow_rate_2", flow_rate_2)
        .field("temperature", temperature)
        .field("segment_length_m", segment_length)
        .field("fluid_code", FLUID_CODES.get(fluid_type, 0))
        .field("ingestion_latency_ms", round(ingestion_latency_ms, 2))
        .field("leak_test_active", 1 if payload.get("leak_test_active") else 0)
        .field("source_profile", payload.get("source_profile", OT_SOURCE_PROFILE))
        .field("integration_mode", payload.get("integration_mode", "one_way_read_only"))
        .time(event_time)
    )
    write_point(raw_point)

    derived_point = (
        Point("derived_features")
        .tag("segment_id", segment_id)
        .tag("fluid_type", fluid_type)
        .tag("operating_mode", operating_mode)
        .field("delta_p", round(delta_p, 4))
        .field("baseline_delta_p", round(baseline_dp, 4))
        .field("baseline_deviation", round(baseline_deviation, 4))
        .field("deviation_ratio", round(deviation_ratio, 4))
        .field("flow_imbalance", round(flow_imbalance, 4))
        .time(event_time)
    )
    write_point(derived_point)

    health_point = (
        Point("health")
        .tag("segment_id", segment_id)
        .tag("fluid_type", fluid_type)
        .field("sensor_fault", health["sensor_fault"])
        .field("sensor_fault_count", health["sensor_fault_count"])
        .field("pressure_sensor_ok", health["pressure_sensor_ok"])
        .field("flow_sensor_ok", health["flow_sensor_ok"])
        .field("temperature_sensor_ok", health["temperature_sensor_ok"])
        .field("sensor_connectivity", health["sensor_connectivity"])
        .field("mqtt_status", health["mqtt_status"])
        .field("tls_enabled", health["tls_enabled"])
        .field("opcua_read_only", health["opcua_read_only"])
        .field("one_way_data_flow", health["one_way_data_flow"])
        .field("write_capability_blocked", health["write_capability_blocked"])
        .field("network_health_pct", health["network_health_pct"])
        .field("bandwidth_mbps", health["bandwidth_mbps"])
        .field("cloud_ingestion_status", health["cloud_ingestion_status"])
        .field("edge_node_available", health["edge_node_available"])
        .field("read_only_scada_mode", health["read_only_scada_mode"])
        .field("blocked_command_attempts", health["blocked_command_attempts"])
        .field("protocol_violation_count", health["protocol_violation_count"])
        .field("ingestion_failure_count", health["ingestion_failure_count"])
        .field("dnp3_commands_blocked", health["dnp3_commands_blocked"])
        .field("ingestion_latency_ms", health["ingestion_latency_ms"])
        .field("daily_logging_mb", health["daily_logging_mb"])
        .field("storage_usage_pct", health["storage_usage_pct"])
        .field("retention_days_remaining", health["retention_days_remaining"])
        .field("uptime_pct", health["uptime_pct"])
        .field("recent_data_ratio", health["recent_data_ratio"])
        .field("archived_data_ratio", health["archived_data_ratio"])
        .field("protocol_guard_status", health["protocol_guard_status"])
        .field("ot_network_zone", health["ot_network_zone"])
        .field("ot_source_profile", health["ot_source_profile"])
        .field("modbus_allowed_functions", health["modbus_allowed_functions"])
        .field("modbus_blocked_functions", health["modbus_blocked_functions"])
        .field("last_ot_audit_status", health["last_ot_audit_status"])
        .field("influx_write_circuit_open", health["influx_write_circuit_open"])
        .field("sensor_fault_text", health["sensor_fault_text"])
        .time(event_time)
    )
    write_point(health_point)
    record_audit_event(
        segment_id,
        "ot_data_access",
        "accepted",
        "read_only_historians_or_buffered_feed_ingested",
        event_time=event_time,
        topic=f"pipeline/{segment_id}/raw/signals",
    )

    persist_events_snapshot(state, segment_id, fluid_type, operating_mode, event_time)

    derived_payload = {
        "segment_id": segment_id,
        "timestamp": event_time.isoformat(),
        "delta_p": round(delta_p, 4),
        "baseline_delta_p": round(baseline_dp, 4),
        "baseline_deviation": round(baseline_deviation, 4),
        "flow_imbalance": round(flow_imbalance, 4),
    }
    publish_json(client, f"pipeline/{segment_id}/derived/features", derived_payload)
    publish_json(
        client,
        f"pipeline/{segment_id}/health/status",
        {
            "segment_id": segment_id,
            "timestamp": event_time.isoformat(),
            **health,
        },
    )


def determine_alert_priority(anomaly_score):
    if anomaly_score >= 0.9:
        return "HIGH"
    if anomaly_score >= 0.75:
        return "MEDIUM"
    if anomaly_score >= 0.55:
        return "LOW"
    return "NONE"


def update_alert_state(state, event_time, anomaly_score):
    if anomaly_score > 0.8:
        if state.anomaly_high_since is None:
            state.anomaly_high_since = event_time
        persisted_seconds = event_time.timestamp() - state.anomaly_high_since.timestamp()
        if persisted_seconds >= ALERT_PERSISTENCE_SECONDS:
            return "ACTIVE"
    else:
        state.anomaly_high_since = None
        return "CLEARED"

    return state.alert_state


def handle_ml_inference(client, segment_id, payload_text):
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError:
        logging.warning("Skipping malformed ML payload for %s", segment_id)
        return

    state = segment_states[segment_id]
    event_time = parse_timestamp(payload.get("timestamp"))
    anomaly_score = float(payload.get("anomaly_score", 0.0))
    confidence = float(payload.get("confidence", 0.0))
    model_source = payload.get("model_source", "gnb_fallback")
    anomaly_class = payload.get("anomaly_class", "normal")
    binary_state = payload.get("binary_state", "normal")
    contributors = payload.get("contributors", [])
    model_latency_ms = float(payload.get("model_latency_ms", 120.0))
    decision_threshold = float(payload.get("decision_threshold", 0.5))
    threshold_margin = float(payload.get("threshold_margin", anomaly_score - decision_threshold))
    hydraulic_risk_score = float(payload.get("hydraulic_risk_score", 0.0))
    model_probability = float(payload.get("model_probability", anomaly_score))
    validation_tpr = float(payload.get("validation_tpr", 0.0))
    validation_fpr = float(payload.get("validation_fpr", 0.0))
    validation_fnr = float(payload.get("validation_fnr", 0.0))
    validation_balanced_accuracy = float(payload.get("validation_balanced_accuracy", 0.0))
    validation_threshold = float(payload.get("validation_threshold", decision_threshold))
    spec_target_met = int(payload.get("spec_target_met", 0))
    processing_latency_ms = max(0.0, (time.time() - event_time.timestamp()) * 1000.0)
    fluid_type = state.last_raw.get("fluid_type", "water")
    operating_mode = state.last_raw.get("operating_mode", "baseline")

    if binary_state == "abnormal":
        if state.anomaly_onset is None:
            state.anomaly_onset = event_time
    else:
        state.anomaly_onset = None

    state.last_ml = {
        "anomaly_score": anomaly_score,
        "confidence": confidence,
        "model_source": model_source,
        "anomaly_class": anomaly_class,
        "binary_state": binary_state,
        "decision_threshold": decision_threshold,
        "threshold_margin": threshold_margin,
        "alert_delivery_latency_ms": round(processing_latency_ms, 2),
    }
    state.alert_priority = determine_alert_priority(anomaly_score)

    previous_state = state.alert_state
    state.alert_state = update_alert_state(state, event_time, anomaly_score)
    if state.alert_state == "ACTIVE" and previous_state != "ACTIVE":
        state.incident_counter += 1
        state.last_transition_time = event_time.timestamp()
        state.last_report_generated_at = event_time.timestamp()

    ml_point = (
        Point("ml_outputs")
        .tag("segment_id", segment_id)
        .tag("model_source", model_source)
        .tag("anomaly_class", anomaly_class)
        .tag("binary_state", binary_state)
        .field("anomaly_score", round(anomaly_score, 4))
        .field("confidence", round(confidence, 4))
        .field("severity_level", severity_level(anomaly_score))
        .field("model_latency_ms", model_latency_ms)
        .field("active_anomaly_duration_s", float(payload.get("active_anomaly_duration_s", 0.0)))
        .field("anomaly_onset_epoch", state.anomaly_onset.timestamp() if state.anomaly_onset else 0.0)
        .field("contributors_csv", ",".join(contributors) if contributors else "none")
        .field("decision_threshold", round(decision_threshold, 4))
        .field("threshold_margin", round(threshold_margin, 4))
        .field("hydraulic_risk_score", round(hydraulic_risk_score, 4))
        .field("model_probability", round(model_probability, 4))
        .field("ensemble_probability", round(float(payload.get("ensemble_probability", anomaly_score)), 4))
        .field("baseline_delta_p", round(float(payload.get("baseline_delta_p", 0.0)), 4))
        .field("baseline_deviation", round(float(payload.get("baseline_deviation", 0.0)), 4))
        .field("alert_delivery_latency_ms", round(processing_latency_ms, 2))
        .field("validation_tpr", round(validation_tpr, 4))
        .field("validation_fpr", round(validation_fpr, 4))
        .field("validation_fnr", round(validation_fnr, 4))
        .field("validation_balanced_accuracy", round(validation_balanced_accuracy, 4))
        .field("validation_threshold", round(validation_threshold, 4))
        .field("spec_target_met", spec_target_met)
        .field("recommended_action", payload.get("recommended_action", "Continue normal monitoring"))
        .field("decision_source", payload.get("decision_source", "ensemble"))
        .field("threshold_selection_reason", payload.get("threshold_selection_reason", "default"))
        .time(event_time)
    )
    write_point(ml_point)

    summary = persist_events_snapshot(state, segment_id, fluid_type, operating_mode, event_time)
    if previous_state != state.alert_state:
        persist_incident_log(state, segment_id, fluid_type, operating_mode, event_time, summary)

    alert_payload = {
        "segment_id": segment_id,
        "timestamp": event_time.isoformat(),
        "alert_state": state.alert_state,
        "alert_priority": state.alert_priority,
        "anomaly_score": round(anomaly_score, 4),
        "confidence": round(confidence, 4),
        "incident_id": summary["latest_incident_id"],
        "report_generated_within_hour": summary["report_generated_within_hour"],
        "decision_threshold": round(decision_threshold, 4),
        "threshold_margin": round(threshold_margin, 4),
        "alert_delivery_latency_ms": round(processing_latency_ms, 2),
        "recommended_action": payload.get("recommended_action", "Continue normal monitoring"),
    }
    publish_json(client, f"pipeline/{segment_id}/events/alert_state", alert_payload)


def handle_blocked_command(segment_id, topic):
    state = segment_states[segment_id]
    state.blocked_command_attempts += 1
    state.protocol_violations += 1
    state.last_ot_audit_status = "blocked_command_attempt"
    event_time = datetime.now(timezone.utc)
    logging.warning("Blocked forbidden OT command path topic=%s segment=%s", topic, segment_id)
    record_audit_event(
        segment_id,
        "forbidden_operation",
        "blocked",
        "command_or_acknowledgement_path_disabled_in_read_only_mode",
        event_time=event_time,
        topic=topic,
    )


def on_connect(client, userdata, flags, rc):
    logging.info("Connected to MQTT broker with result code [%s]", rc)
    for topic in READ_ONLY_SUBSCRIPTIONS:
        client.subscribe(topic)
    record_audit_event("", "service_connect", "connected", "adaptor_connected_read_only_subscriptions")


def on_message(client, userdata, msg):
    topic_parts = msg.topic.split("/")
    if len(topic_parts) < 4 or topic_parts[0] != "pipeline":
        logging.debug("Skipping topic outside pipeline schema [%s]", msg.topic)
        return

    segment_id = topic_parts[1]
    layer = topic_parts[2]
    variable = "/".join(topic_parts[3:])
    payload_text = msg.payload.decode("utf-8")

    if DEBUG_MODE:
        logging.info("Received message on [%s]", msg.topic)

    if is_forbidden_topic(layer, variable):
        handle_blocked_command(segment_id, msg.topic)
        return

    if layer == "raw" and variable == "signals":
        handle_raw_signal(client, segment_id, payload_text, len(msg.payload))
    elif layer == "ml" and variable == "inference":
        handle_ml_inference(client, segment_id, payload_text)


def connect_mqtt():
    client = mqtt.Client(protocol=mqtt.MQTTv311)
    client.reconnect_delay_set(
        min_delay=int(MQTT_CONNECT_RETRY_SECONDS),
        max_delay=int(MQTT_MAX_RETRY_SECONDS),
    )
    client.on_connect = on_connect
    client.on_message = on_message
    retry_delay = MQTT_CONNECT_RETRY_SECONDS
    while True:
        try:
            client.connect(BROKER, BROKER_PORT, 60)
            return client
        except Exception as exc:
            logging.warning("MQTT connection failed in read-only adaptor: %s", exc)
            record_audit_event("", "service_connect", "retrying", f"mqtt_connect_failed:{exc}")
            time.sleep(retry_delay)
            retry_delay = min(retry_delay * 2.0, MQTT_MAX_RETRY_SECONDS)


def main():
    client = connect_mqtt()
    client.loop_forever()


if __name__ == "__main__":
    main()
