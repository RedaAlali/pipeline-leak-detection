# Setup Guide: Read-Only Pipeline Monitoring Prototype

This guide walks through the project as a **read-only predictive-maintenance and monitoring system** for pipeline assets.

## 1. Prerequisites

- Docker Engine or Docker Desktop
- Docker Swarm enabled locally
- A Bash-capable shell for `run.sh`

Initialize Swarm if needed:

```bash
docker swarm init
```

## 2. Environment Configuration

Create `.env` from `.env.example` if needed:

```bash
cp .env.example .env
```

Important OT-safety settings:

- `OT_READ_ONLY_MODE=true`
- `OT_NETWORK_ZONE=dmz`
- `OT_SOURCE_PROFILE=historian_mirror`
- `ONE_WAY_FLOW_ENFORCED=true`
- `MODBUS_ALLOWED_FUNCTIONS=04`
- `MODBUS_BLOCKED_FUNCTIONS=05,06,15,16`
- `OPCUA_ACCESS_MODE=read_only_role`
- `DNP3_COMMANDS_BLOCKED=true`
- `GRAFANA_MFA_REQUIRED=true`
- `OT_CHANGE_APPROVAL_REQUIRED=true`

## 3. Network Segregation Model

The stack is split into separate network zones:

- `ot_dmz_net`: internal DMZ zone for mirrored OT data ingestion
- `analytics_net`: internal analytics-storage zone
- `viz_net`: visualization zone for Grafana access

The MQTT broker is not published outside the stack. This prevents inbound command injection from external clients and keeps OT-style feeds in the internal DMZ path only.

## 4. Deploy the Stack

Run:

```bash
./run.sh
```

The script builds:

- `generator_image`
- `adaptor_image`
- `ml_service_image`

and deploys the stack as `scd3`.

## 5. Service Responsibilities

### Generator

Acts as a replay buffer / historian simulator. It publishes read-only test telemetry to:

```text
pipeline/{segment}/raw/signals
```

This is for staging and digital-twin validation only. Production integrations should use mirrored historians or replay feeds, not direct controller connections.

### Adaptor

Consumes read-only raw telemetry, computes derived features, writes analytics data into InfluxDB, and records OT audit events.

The adaptor:

- subscribes only to read-only topics
- blocks command-like MQTT paths such as `events/acknowledge`
- records blocked attempts in `ot_audit`
- degrades safely if InfluxDB is unavailable

### ML Service

Consumes mirrored telemetry and publishes advisory-only results:

- `anomaly_score`
- `anomaly_class`
- `confidence`
- `recommended_action`

The ML service does not train at runtime and does not participate in actuation or control loops.

### Grafana

Provides monitoring and analytics only. Dashboards are provisioned as non-editable and should not be used as operator-control interfaces.

## 6. Validate the Data Path

Useful checks:

```bash
docker stack ps scd3
docker service logs scd3_generator --follow
docker service logs scd3_adaptor --follow
docker service logs scd3_ml_service --follow
```

You should see:

- replay or mirrored raw payloads from the generator
- derived feature writes from the adaptor
- advisory ML inference payloads from the ML service
- OT audit records for accepted read-only access or blocked command attempts

## 7. Failure-Isolation Expectations

- If Grafana fails, upstream replay generation continues.
- If InfluxDB is unavailable, the adaptor logs failures and opens a write-isolation cooldown instead of blocking upstream message handling.
- If MQTT temporarily disconnects, generator and ML service retry with backoff.
- No service in this stack is allowed to send control commands, setpoints, or configuration changes toward SCADA.

## 8. Dashboard Expectations

### Dashboard 1

Use for:

- read-only situational awareness
- current operating-state monitoring
- alert visibility
- maintenance escalation context

### Dashboard 2

Use for:

- advisory analytics
- model review
- compliance status
- exported evidence for change review, maintenance review, or incident reporting

## 9. Governance Requirement

Before any OT-adjacent deployment:

- complete a Management of Change review
- complete a HAZOP / risk review
- confirm control-owner approval
- verify network allowlists, service accounts, and read-only protocol permissions
- require MFA for administrative access through the chosen identity or reverse-proxy layer

Templates are provided in:

- [docs/OT_READ_ONLY_ARCHITECTURE.md](./OT_READ_ONLY_ARCHITECTURE.md)
- [docs/OT_CHANGE_MANAGEMENT_TEMPLATE.md](./OT_CHANGE_MANAGEMENT_TEMPLATE.md)

## 10. Shutdown and Teardown

To stop the project and remove the running services, you can use the provided shutdown script:

```bash
./shutdown.sh
```

To also remove persistent data volumes and locally built images, run:

```bash
./shutdown.sh --cleanup
```

Alternatively, you can run the command manually:

```bash
docker stack rm scd3
```

### 10.1 Full Cleanup (Optional)

If you wish to completely remove the project data (volumes) and the locally built images to free up space:

**Remove Volumes (Persistent Data):**
> [!CAUTION]
> This will delete all data stored in InfluxDB and Grafana.

```bash
docker volume rm scd3_influxdb_data scd3_grafana_data
```

**Remove Local Images:**
```bash
docker rmi adaptor_image generator_image ml_service_image
```

