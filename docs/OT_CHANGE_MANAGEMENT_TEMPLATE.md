# OT Change Management Template

> **Instruction**: Complete this template and obtain all required approvals before deploying any change to an OT-adjacent environment. Retain the completed record for audit purposes.

---

## 1. Change Identification

| Field | Value |
|-------|-------|
| Change ID | |
| Change Title | |
| Requestor | |
| Date Submitted | |
| Target Environment | |
| Planned Deployment Date | |

---

## 2. Description of Change

Describe what is being changed and why. Include which services, configurations, or code are affected.

```
[Describe the change here]
```

---

## 3. OT Safety Assessment

Answer each question. All answers must be **No** or **N/A** for a read-only system to proceed.

| OT Safety Question | Answer | Notes |
|---|---|---|
| Does this change introduce any write-back path to SCADA, PLCs, or DCS? | | |
| Does this change publish to control or command MQTT topics? | | |
| Does this change modify setpoints, thresholds, or actuation logic? | | |
| Does this change affect the MQTT broker ACL or firewall rules? | | |
| Does this change alter the analytics-to-OT network boundary? | | |
| Could a failure of this change block or interfere with upstream SCADA operations? | | |

---

## 4. Read-Only Compliance Check

Confirm the following remain intact after this change:

- [ ] `OT_READ_ONLY_MODE=true` is enforced in the environment configuration
- [ ] `ONE_WAY_FLOW_ENFORCED=true` remains active
- [ ] No service subscribes to `pipeline/+/control/+` or `pipeline/+/events/acknowledge`
- [ ] The MQTT broker is not exposed externally (internal DMZ only)
- [ ] Grafana dashboards remain provisioned as non-editable
- [ ] `ot_audit` measurement continues to record blocked command attempts and access events

---

## 5. Affected Components

List all services, configurations, or data paths affected:

- [ ] `generator`
- [ ] `adaptor` (server)
- [ ] `ml_service`
- [ ] `influxdb`
- [ ] `grafana`
- [ ] `mqtt_broker`
- [ ] `stack.yml`
- [ ] `.env` / environment variables
- [ ] Grafana dashboards
- [ ] MQTT topic model
- [ ] Network configuration
- [ ] Other: ___________

---

## 6. Risk Assessment

| Risk | Likelihood (L/M/H) | Impact (L/M/H) | Mitigation |
|---|---|---|---|
| Loss of monitoring visibility during deployment | | | |
| Misconfiguration of network zone boundaries | | | |
| Accidental exposure of MQTT broker externally | | | |
| Inadvertent write-back path introduced | | | |

---

## 7. Rollback Plan

Describe how to revert this change if issues arise:

```
[Describe rollback steps here]
```

Estimated rollback time: ___________

---

## 8. Testing and Verification

Before deploying to an OT-adjacent environment, confirm:

- [ ] All unit tests pass (`pytest ml-service/`, `pytest server/`)
- [ ] `stack.yml` deploys cleanly in a staging environment
- [ ] OT audit records confirm no blocked command attempts in test run
- [ ] Grafana panels update within 30 seconds of data ingestion
- [ ] No control or command topics appear in MQTT subscriber logs

---

## 9. Governance Approvals

All approvals below are required before deployment proceeds.

| Role | Name | Signature / Date |
|---|---|---|
| Change Requestor | | |
| OT System Owner / Control Engineer | | |
| Information Security Representative | | |
| Network / Firewall Administrator | | |
| Project Lead / Manager | | |

---

## 10. Post-Deployment Verification

After deployment, confirm:

- [ ] All six services are running: `docker stack ps scd3`
- [ ] Data is flowing through the full pipeline (generator → adaptor → InfluxDB → Grafana)
- [ ] ML inference outputs are appearing in `ml_outputs` measurement
- [ ] OT audit records show no unexpected blocked events
- [ ] Grafana dashboards display current data without errors

**Verified by**: ___________  
**Verification Date**: ___________

---

*This template is based on standard Management of Change (MoC) practices for OT-adjacent systems. Retain this completed record for compliance and audit purposes.*
