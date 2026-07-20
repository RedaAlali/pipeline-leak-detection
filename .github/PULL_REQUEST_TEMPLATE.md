## Description
Provide a summary of the changes and the reasoning behind them.

## Related Issue
Fixes # (issue)

## Type of Change
- [ ] Bug fix (non-breaking change which fixes an issue)
- [ ] New feature (non-breaking change which adds functionality)
- [ ] Refactoring / structural optimization
- [ ] Documentation update

## OT Safety & Read-Only Check
*This system operates in an OT read-only mode. Every PR must verify compliance with safety constraints:*
- [ ] **No Control Command Path:** This change does not publish to any control, command, or acknowledgement topics.
- [ ] **Read-Only Ingestion:** This change does not enable any writes back to SCADA or PLC systems.
- [ ] **Fail-Safe Integrity:** A failure of this stack does not impact any simulated or real SCADA operations.
- [ ] **OT Audit Logging:** This change does not alter or disable the protocol guard / audit logging capabilities.

## How Has This Been Tested?
Describe the tests you ran to verify your changes.
- [ ] Automated Unit Tests: Run `python -m pytest adaptor/` and `python -m pytest ml-service/`
- [ ] Integration Verification: Verified telemetry ingestion and Grafana dashboard updates in local Swarm stack.

## Checklist
- [ ] My code follows the style guidelines of this project.
- [ ] I have performed a self-review of my own code.
- [ ] I have commented on my code, particularly in hard-to-understand areas.
- [ ] I have updated the documentation accordingly.
- [ ] My changes generate no new warnings.
- [ ] New and existing unit tests pass locally with my changes.
