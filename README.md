# Predictive Maintenance and Anomaly Detection for Fluid Pipeline Systems

This repository implements a predictive-maintenance monitoring stack for pipeline assets with **read-only, non-intrusive OT integration**. The system is designed to observe mirrored or buffered operational data, compute hydraulic and model-based maintenance insights, and present advisory analytics in Grafana without any command path back into SCADA or control systems.

> “The system shall operate in a read-only, non-intrusive mode with respect to pipeline control and SCADA systems. It shall not initiate, modify, or interfere with control commands, setpoints, or automation logic. Integration shall be limited to one-way data acquisition through secured and isolated interfaces, ensuring no impact on real-time control operations.”

## What the project covers

- Real-time monitoring of upstream pressure, downstream pressure, pressure drop, flow rate, and temperature
- Derived hydraulic features such as `delta_p`, baseline pressure-drop expectation, deviation, and flow imbalance
- Notebook-derived Gaussian Naive Bayes anomaly inference from `ai-model/main.ipynb` and `ai-model/best_leak_detection_model.joblib`
- Advisory-only outputs: anomaly score, confidence, maintenance recommendation, compliance telemetry, and incident evidence
- OT-read-only compliance telemetry including one-way-flow status, protocol guard status, blocked command attempts, and audit records
- Grafana dashboards that are monitoring and analytics only, with no operational-control affordances

## Read-Only Architecture

Target architecture:

```text
[SCADA / PLCs] -> [Historian / Mirror / Replay Buffer] -> [This System DMZ] -> [Analytics Storage] -> [Grafana]
```

This repository models that architecture as:

- `generator`: stand-in for a historian replay buffer or digital twin feed
- `mqtt_broker`: internal DMZ message broker, not exposed externally
- `adaptor`: read-only MQTT-to-Influx bridge with OT audit logging and blocked-command enforcement
- `ml_service`: read-only inference service that consumes mirrored telemetry and publishes advisory results
- `influxdb`: analytics storage in a separate analytics network
- `grafana`: visualization tier with provisioned read-only dashboards

Key guarantees:

- no service subscribes to control or command topics
- no dashboard action sends acknowledgments, commands, or setpoints
- OT-facing traffic is modeled as one-way acquisition only
- failure of the analytics stack does not block upstream data generation
- the system has no runtime role in control loops or actuation

## Topic Model

Allowed internal topics:

- `pipeline/{segment}/raw/signals`
- `pipeline/{segment}/derived/features`
- `pipeline/{segment}/ml/inference`
- `pipeline/{segment}/events/alert_state`
- `pipeline/{segment}/health/status`

Explicitly blocked command-style paths:

- `pipeline/{segment}/events/acknowledge`
- `pipeline/{segment}/control/command`
- `pipeline/{segment}/control/setpoint`
- `pipeline/{segment}/control/write`

The adaptor blocks forbidden operations by design and records them in the `ot_audit` measurement.

## InfluxDB Measurements

The adaptor writes structured measurements into bucket `iot_data`:

- `raw_signals`
- `derived_features`
- `ml_outputs`
- `events`
- `health`
- `ot_audit`

`ot_audit` records read-access acceptance, malformed payloads, protocol violations, blocked command attempts, and service connectivity status for compliance review.

## Dashboards

Two Grafana dashboards are provisioned automatically:

- `Level 1 - Read-Only Pipeline Operations Overview`
- `Level 2 - Read-Only Pipeline Analytics and Decision Support`

Both dashboards are:

- advisory only
- provisioned as non-editable
- intended for monitoring, analytics, and exported evidence only
- not to be interpreted as SCADA or control interfaces

Grafana reads the root dashboard files directly:

- [dashboard1.json](./grafana/dashboards/dashboard1.json)
- [dashboard2.json](./grafana/dashboards/dashboard2.json)

## Quick Start

1. Create `.env` from `.env.example` if needed.
2. Initialize Docker Swarm:

```bash
docker swarm init
```

3. Build and deploy:

```bash
./run.sh
```

4. Open Grafana at `http://localhost/`
5. Sign in with the credentials from `.env`

6. **Shut down:**
   To stop the services when finished:
   ```bash
   ./shutdown.sh
   ```
   To stop and remove all data/images:
   ```bash
   ./shutdown.sh --cleanup
   ```

For more details on cleanup and data removal, see the [Setup Guide](./docs/SETUP_GUIDE.md#10-shutdown-and-teardown).

## Verification Checklist

After deployment, confirm the following:

- `generator`, `adaptor`, `ml_service`, `influxdb`, `grafana`, and `mqtt_broker` are running
- the MQTT broker is only reachable on the internal stack networks
- messages are visible on `pipeline/+/raw/signals` and `pipeline/+/ml/inference`
- forbidden command paths are absent from subscribers and blocked if encountered
- InfluxDB contains fresh points in `raw_signals`, `derived_features`, `ml_outputs`, `events`, `health`, and `ot_audit`
- Grafana panels update every 30 seconds or faster
- blocked command attempts and malformed payloads appear in `ot_audit`

## Benchmarking 1,000 Readings

The repository includes a repeatable ML-service benchmark for the requirement that the system process exactly 1,000 production-format readings within the latency target.

Run it from the repository root:

```bash
python ml-service/benchmark_inference.py --runs 30 --batch-size 1000
```

What it measures:

- Start boundary: immediately before the 1,000-reading batch is submitted to `ml_service.process_payload_text_batch()`
- End boundary: immediately after the batch returns 1,000 inference outputs to the caller
- Included: JSON parsing, required-field validation, timestamp parsing, window updates, feature engineering, model inference, thresholding/classification, hydraulic calculations, anomaly-state tracking, and inference payload assembly
- Excluded: model load, benchmark input generation, MQTT transport, adaptor processing, InfluxDB writes, Grafana reads, and artifact/report generation

Artifacts are written under `ml-service/benchmark_artifacts/<timestamp>/` and include:

- `benchmark.log`
- `per_run_latencies.csv`
- `results.json`
- `summary_report.md`
- `latency_by_run.svg`

Requirement interpretation:

- The benchmark defaults to `--requirement-mode max_1000` because the wording `500-1000 ms` is ambiguous and is treated as a maximum-latency requirement of `<= 1000 ms`, with `500-1000 ms` considered an expected range.
- If you need the stricter interpretation, run with `--requirement-mode range_500_to_1000`.

## OT Safety Constraints

- Use mirrored historians, replicas, replay buffers, or read-only APIs as data sources.
- Do not connect directly to PLCs or command-capable control interfaces when a historian or mirror is available.
- Do not integrate model outputs into automatic control or actuation paths.
- If this system is offline, SCADA and control operations must continue unchanged.
- Protocol expectations for field integrations remain read-only:
  - Modbus: allow read-only function code `04`; block `05`, `06`, `15`, `16`
  - OPC UA: use read-only roles and permissions only
  - DNP3: block command-capable operations

## Governance and Deployment Review

Deployment into any OT-adjacent environment requires change-management approval. See:

- [docs/OT_READ_ONLY_ARCHITECTURE.md](./docs/OT_READ_ONLY_ARCHITECTURE.md)
- [docs/OT_CHANGE_MANAGEMENT_TEMPLATE.md](./docs/OT_CHANGE_MANAGEMENT_TEMPLATE.md)

## Notes on Scope

This repository remains a simulated integration environment for development, replay testing, and digital-twin validation. It is intentionally separated from live control functions and is meant to preserve predictive-maintenance and monitoring behavior without introducing any command or control coupling.
