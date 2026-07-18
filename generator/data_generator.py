import json
import math
import os
import random
import time
from datetime import datetime, timezone

from paho.mqtt import client as mqtt_client

BROKER = os.getenv("MQTT_BROKER", "mqtt_broker")
PORT = int(os.getenv("MQTT_PORT", 1883))
PUBLISH_INTERVAL_SECONDS = float(os.getenv("PUBLISH_INTERVAL_SECONDS", "2"))
MQTT_CONNECT_RETRY_SECONDS = float(os.getenv("MQTT_CONNECT_RETRY_SECONDS", "2"))
MQTT_MAX_RETRY_SECONDS = float(os.getenv("MQTT_MAX_RETRY_SECONDS", "30"))
OT_SOURCE_PROFILE = os.getenv("OT_SOURCE_PROFILE", "historian_replay_buffer")
ONE_WAY_FLOW_ENFORCED = os.getenv("ONE_WAY_FLOW_ENFORCED", "true").lower() == "true"
OT_READ_ONLY_MODE = os.getenv("OT_READ_ONLY_MODE", "true").lower() == "true"
SEGMENTS = [
    segment.strip()
    for segment in os.getenv("PIPELINE_SEGMENTS", "segment_01,segment_02").split(",")
    if segment.strip()
]
SEGMENT_LENGTH_M = float(os.getenv("SEGMENT_LENGTH_M", "3.0"))
ENABLE_OIL_SCENARIO = os.getenv("ENABLE_OIL_SCENARIO", "false").lower() == "true"
RANDOM_SEED = int(os.getenv("PIPELINE_RANDOM_SEED", "414"))

random.seed(RANDOM_SEED)


def connect_mqtt():
    client = mqtt_client.Client("pipeline_data_gen")
    retry_delay = MQTT_CONNECT_RETRY_SECONDS
    while True:
        try:
            client.connect(BROKER, PORT)
            return client
        except Exception as exc:
            print(f"MQTT connect retry for replay buffer feed: {exc}")
            time.sleep(retry_delay)
            retry_delay = min(retry_delay * 2.0, MQTT_MAX_RETRY_SECONDS)


def baseline_pressure_drop(flow_rate, fluid_type):
    fluid_factor = 1.18 if fluid_type == "oil" else 1.0
    # Adjusted for psi: typical drop in a rubber pipeline
    return fluid_factor * (5.0 + (25.0 * flow_rate))


def select_mode(tick, segment_index):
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


def build_payload(segment_id, tick, segment_index):
    mode = select_mode(tick, segment_index)
    fluid_type = "oil" if ENABLE_OIL_SCENARIO and segment_index % 2 else "water"
    base_flow = 0.42 + (segment_index * 0.12) + (0.08 * math.sin(tick / 6))
    flow_rate = max(0.18, min(1.05, base_flow + random.uniform(-0.03, 0.03)))

    if mode == "maintenance":
        flow_rate *= 0.55
    elif mode == "offline":
        flow_rate *= 0.15

    baseline_dp = baseline_pressure_drop(flow_rate, fluid_type)

    if mode == "baseline":
        delta_p = baseline_dp + random.uniform(-1.5, 2.0)
    elif mode == "leak_test":
        delta_p = baseline_dp + random.uniform(15.0, 25.0)
        flow_rate = max(0.25, flow_rate - random.uniform(0.04, 0.08))
    elif mode == "anomaly_detected":
        delta_p = baseline_dp + random.uniform(30.0, 50.0)
        flow_rate = max(0.22, flow_rate - random.uniform(0.08, 0.15))
    elif mode == "maintenance":
        delta_p = baseline_dp + random.uniform(-1.2, 2.5)
    else:
        delta_p = baseline_dp + random.uniform(-0.5, 0.5)

    # Adjusted for psi: typical operating pressure for rubber hose/pipeline
    pressure_outlet = 45.0 + (4.0 * segment_index) + random.uniform(-1.2, 1.0)
    pressure_inlet = pressure_outlet + delta_p
    temperature = 24.0 + (1.4 * segment_index) + (0.9 * math.sin(tick / 8))
    temperature += random.uniform(-0.35, 0.35)

    leak_point_state = "open" if mode in {"leak_test", "anomaly_detected"} else "sealed"

    return {
        "segment_id": segment_id,
        "pressure_inlet": round(pressure_inlet, 3),
        "pressure_outlet": round(pressure_outlet, 3),
        "flow_rate": round(flow_rate, 3),
        "temperature": round(temperature, 3),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "fluid_type": fluid_type,
        "operating_mode": mode,
        "segment_length_m": SEGMENT_LENGTH_M,
        "leak_test_active": mode in {"leak_test", "anomaly_detected"},
        "leak_point_state": leak_point_state,
        "source_profile": OT_SOURCE_PROFILE,
        "integration_mode": "one_way_read_only" if ONE_WAY_FLOW_ENFORCED else "unknown",
        "read_only_mode": OT_READ_ONLY_MODE,
    }


def publish(client):
    tick = 0
    while True:
        for index, segment_id in enumerate(SEGMENTS):
            payload = build_payload(segment_id, tick, index)
            topic = f"pipeline/{segment_id}/raw/signals"
            result = client.publish(topic, json.dumps(payload), qos=0, retain=False)
            if result.rc == mqtt_client.MQTT_ERR_SUCCESS:
                print(f"Published {payload['operating_mode']} replay payload to {topic}")
            else:
                print(f"Dropped replay payload because MQTT publish failed topic={topic} rc={result.rc}")
        tick += 1
        time.sleep(PUBLISH_INTERVAL_SECONDS)


if __name__ == "__main__":
    mqtt_client_instance = connect_mqtt()
    publish(mqtt_client_instance)
