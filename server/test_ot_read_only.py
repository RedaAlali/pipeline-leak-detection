import sys
import unittest
import importlib.util
import types
from pathlib import Path
from unittest import mock

fake_influx_module = types.ModuleType("influxdb_client")
fake_influx_client_module = types.ModuleType("influxdb_client.client")
fake_influx_write_api_module = types.ModuleType("influxdb_client.client.write_api")


class FakePoint:
    def __init__(self, name):
        self._name = name

    def tag(self, *args, **kwargs):
        return self

    def field(self, *args, **kwargs):
        return self

    def time(self, *args, **kwargs):
        return self


class FakeWriteApi:
    def write(self, *args, **kwargs):
        return None


class FakeInfluxDBClient:
    def __init__(self, *args, **kwargs):
        pass

    def write_api(self, **kwargs):
        return FakeWriteApi()


fake_influx_module.InfluxDBClient = FakeInfluxDBClient
fake_influx_module.Point = FakePoint
fake_influx_write_api_module.SYNCHRONOUS = object()

sys.modules.setdefault("influxdb_client", fake_influx_module)
sys.modules.setdefault("influxdb_client.client", fake_influx_client_module)
sys.modules.setdefault("influxdb_client.client.write_api", fake_influx_write_api_module)

SERVER_PATH = Path(__file__).resolve().parent / "server.py"
SERVER_SPEC = importlib.util.spec_from_file_location("pipeline_server_module", SERVER_PATH)
server = importlib.util.module_from_spec(SERVER_SPEC)
SERVER_SPEC.loader.exec_module(server)


class OtReadOnlyTests(unittest.TestCase):
    def test_forbidden_topics_include_acknowledgement_and_control_paths(self):
        self.assertTrue(server.is_forbidden_topic("events", "acknowledge"))
        self.assertTrue(server.is_forbidden_topic("control", "setpoint"))
        self.assertFalse(server.is_forbidden_topic("raw", "signals"))

    def test_alert_state_never_transitions_to_acknowledged(self):
        state = server.SegmentState()
        event_time = server.datetime.now(server.timezone.utc)
        state.anomaly_high_since = server.datetime.fromtimestamp(
            event_time.timestamp() - (server.ALERT_PERSISTENCE_SECONDS + 1),
            tz=server.timezone.utc,
        )

        alert_state = server.update_alert_state(state, event_time, 0.91)

        self.assertEqual(alert_state, "ACTIVE")

    def test_protocol_guard_snapshot_reports_one_way_read_only_controls(self):
        state = server.SegmentState()
        snapshot = server.protocol_guard_snapshot(state)

        self.assertEqual(snapshot["read_only_scada_mode"], 1)
        self.assertEqual(snapshot["one_way_data_flow"], 1)
        self.assertEqual(snapshot["write_capability_blocked"], 1)
        self.assertIn("04", snapshot["modbus_allowed_functions"])

    def test_handle_blocked_command_only_audits_and_counts_attempt(self):
        state = server.segment_states["segment_99"]
        state.blocked_command_attempts = 0
        state.protocol_violations = 0

        with mock.patch.object(server, "record_audit_event") as record_audit:
            server.handle_blocked_command("segment_99", "pipeline/segment_99/events/acknowledge")

        self.assertEqual(state.blocked_command_attempts, 1)
        self.assertEqual(state.protocol_violations, 1)
        self.assertEqual(state.last_ot_audit_status, "blocked_command_attempt")
        record_audit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
