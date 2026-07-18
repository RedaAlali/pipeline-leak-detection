# OT Read-Only Architecture

## Formal Requirement

“The system shall operate in a read-only, non-intrusive mode with respect to pipeline control and SCADA systems. It shall not initiate, modify, or interfere with control commands, setpoints, or automation logic. Integration shall be limited to one-way data acquisition through secured and isolated interfaces, ensuring no impact on real-time control operations.”

## Required Deployment Pattern

```text
[SCADA / PLCs] -> [Historian / Mirror / Data Diode / Replay Buffer] -> [DMZ Ingestion] -> [Analytics] -> [Visualization]
```

## Enforced Design Decisions

- no direct controller writes
- no command-capable subscriptions
- no bidirectional API dependence on SCADA
- no runtime dependency from SCADA back to this platform
- no model output path into control logic
- no dashboard action that could be interpreted as actuation

## Protocol Safeguards

- Modbus: permit read-only function code `04` only; block `05`, `06`, `15`, `16`
- OPC UA: use read-only roles and permissions only
- DNP3: prohibit command-capable operations

## Network Segregation Checklist

- place ingestion in a DMZ or IT-facing analytics zone
- prevent inbound analytics traffic into SCADA networks
- prefer one-way data transfer via diode, mirror, or historian replica
- allowlist only required ports and destinations
- do not expose the internal OT-style broker externally

## Audit Expectations

- log accepted read-only data-access events
- log blocked command attempts
- log malformed or noncanonical payloads
- log protocol-guard status and connectivity retries

## Staging / Digital-Twin Validation

Validate changes against:

- a replay buffer
- a digital twin
- a historian mirror
- a SCADA simulator

Do not require production OT access for development or testing.
