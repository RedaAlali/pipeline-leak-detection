# System must not interfere with or modify existing pipeline control or SCADA operations.

## Brief

This system is **read-only**. It can **observe data** and **show results**, but it cannot send commands back to pipeline control or SCADA systems.

## Proof

- Data flow is one-way:
  - `[SCADA / PLCs] -> [Historian / Mirror / Replay Buffer] -> [This System]`
- The MQTT broker is internal only and is not exposed outside the stack.
- The system only listens to read-only data topics:
  - `pipeline/+/raw/signals`
  - `pipeline/+/ml/inference`
- Command-style topics are blocked, including:
  - `pipeline/{segment}/events/acknowledge`
  - `pipeline/{segment}/control/command`
  - `pipeline/{segment}/control/setpoint`
  - `pipeline/{segment}/control/write`
- The old alert acknowledgment path was removed from live behavior.
- The dashboards are read-only and advisory only.
- Blocked or invalid OT interactions are logged in `ot_audit`.

## What this means

- The system **cannot change control commands**.
- The system **cannot change setpoints**.
- The system **cannot write back into SCADA**.
- The system **is not part of the control loop**.
- If this system stops, **pipeline control and SCADA keep running normally**.

## Requirement Statement

> The system shall operate in a read-only, non-intrusive mode with respect to pipeline control and SCADA systems. It shall not initiate, modify, or interfere with control commands, setpoints, or automation logic. Integration shall be limited to one-way data acquisition through secured and isolated interfaces, ensuring no impact on real-time control operations.

## Evidence Files

- [stack.yml](/c:/Users/redab/OneDrive/Desktop/ICS%20414/Progress%20Dashboard/stack.yml)
- [server/server.py](/c:/Users/redab/OneDrive/Desktop/ICS%20414/Progress%20Dashboard/server/server.py)
- [dashboard1.json](/c:/Users/redab/OneDrive/Desktop/ICS%20414/Progress%20Dashboard/dashboard1.json)
- [dahsboard2.json](/c:/Users/redab/OneDrive/Desktop/ICS%20414/Progress%20Dashboard/dahsboard2.json)
