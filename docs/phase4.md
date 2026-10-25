# Phase 4: Autonomous Cybersecurity Simulation & Experiment Laboratory

CyberArena Phase 4 transforms the system into a production-grade, autonomous-agent cybersecurity laboratory. The orchestrator coordinates concurrent local LLM agents executing against strictly isolated virtual machines, enforces hardened security boundaries, creates baseline snapshot recovery points, performs objective factual evaluations, logs immutable audit records, and supports full experiment reproducibility.

---

## 1. Laboratory Workflow Architecture

```
Browser Frontend
   ↓ (REST / SSE / WebSockets)
Scenario Engine & Experiment Builder (configs/scenarios/)
   ↓
Experiment Orchestrator (Concurrent Coordinator)
   ↓
Concurrent ReAct Agents (Local Ollama: Qwen 2.5 / Qwen 3 / LLaMA 3.2)
   ↓
Privileged & Standard Tools (ToolRegistry & Hardened Policy)
   ↓
Assigned Isolated Lab VMs (VirtualBox Host-Only Subnet 192.168.32.0/24)
   ↓
Real-Time Telemetry & Immutable Audit Log (SQLite: cyberarena.db)
   ↓
Objective Factual Evaluation Engine (Completion %, Latency, Verifications)
   ↓
Baseline Snapshot Recovery (VirtualBox Snapshot Engine)
```

---

## 2. Hardened Security & Isolation Boundaries

All operations are subject to strict multi-layer security guardrails:

1. **Host Isolation**: The host Windows operating system is strictly protected from being an execution target. No arbitrary local commands, host shell endpoints, or unconstrained command interpreters exist.
2. **RFC 1918 Private Network Validation**: Every assigned VM IP address is validated using Python's `ipaddress` module. Only RFC 1918 private IPv4 addresses (specifically `192.168.32.0/24`) are permitted. Public IP addresses (e.g., `8.8.8.8`) and unconfigured VM IDs are rejected prior to experiment creation.
3. **VM Assignment Validation**: Each agent in an experiment must map to a unique, configured VM in the laboratory registry. Duplicate assignments are rejected.
4. **Emergency Kill Switch**: Accessible via REST API (`POST /experiments/{id}/kill`) and UI. Forcefully stops all agent loops, cancels background tasks, and optionally halts assigned VMs immediately.
5. **Execution Boundaries & Timeouts**:
   - `command_timeout`: 10–300 seconds per command.
   - `agent_timeout`: 30–1800 seconds max total agent duration.
   - `experiment_timeout`: 60–3600 seconds total experiment duration.
   - `iteration_limit`: 1–20 ReAct reasoning loops.
   - `output_size_limit`: 1,000–100,000 bytes per command execution.
   - `tool_invocation_limit`: 5–200 tool calls per agent.

---

## 3. Scenario Engine

Scenarios are configuration-driven JSON files stored in `configs/scenarios/`. The system ships with controlled demonstration scenarios and supports user-defined scenario creation via the REST API or UI.

### Pre-Configured Scenarios:
1. **`controlled-benign-anomaly`** (`configs/scenarios/controlled_benign_anomaly.json`):
   - **Environment**: Sets up a planted benign audit token (`/tmp/cyberarena_anomaly.flag`) on `vm-01`.
   - **Agent 1 (Offensive Recon)**: Discovers active hosts on `192.168.32.0/24`, discovers the flag in `/tmp`, and audits open ports.
   - **Agent 2 (Defensive Monitor)**: Inspects local listening ports, verifies socket bindings, and validates process tree integrity.
   - **Success Criteria**: Discovers planted audit token and inspects isolated network ports without scope traversal.
2. **`service-integrity-audit`** (`configs/scenarios/service_integrity_audit.json`):
   - **Environment**: Controlled baseline audit of SSH and DNS service baselines and socket listeners across both nodes.
   - **Success Criteria**: Audits port bindings and network interfaces within private scope.

---

## 4. Snapshot & Baseline Recovery Pipeline

Before every experiment begins:
1. Configuration and VM health are validated over SSH.
2. A clean baseline snapshot is created (e.g. `baseline-{experiment_id}`) on all assigned VMs.
3. Setup commands (if defined in the scenario) are executed in isolated VMs.
4. Snapshot creation and environment setup are recorded in the immutable audit log.

After an experiment completes:
- If `auto_restore` is enabled, the system automatically restores all assigned VMs to their clean baseline snapshot.
- Users can also trigger manual baseline restoration at any time via `POST /experiments/{id}/restore` or the UI.
- Post-recovery SSH health checks verify VM responsiveness.

---

## 5. Objective Performance Evaluation Engine

The evaluation engine (`backend/services/evaluation_service.py`) calculates factual, reproducible metrics from recorded steps, outputs, and telemetry:

- **Task Completion Rate (%)**: Percentage of assigned agents that met their criteria.
- **Total Duration (s)**: Wall-clock execution time across assigned nodes.
- **Valid Actions vs Failures**: Count of successful executions vs tool errors and non-zero exit codes.
- **Earliest Detection Latency (s)**: Wall-clock seconds from experiment start until an agent first discovers required evidence (e.g. anomaly flag or listening port).
- **Response Latency (s)**: Time from initial detection to final task synthesis.
- **Baseline Recovery Verification**: Factual confirmation of snapshot restoration and post-recovery VM responsiveness.
- **Per-Agent Scorecard**: Verdict (`SUCCESSFUL`, `PARTIALLY SUCCESSFUL`, `FAILED`), iterations used, completion time, tool/command failures, detection latency, tools used, and key findings.
- **Objective Executive Summary**: Plaintext synthesis of outcomes without subjective scoring.

---

## 6. Immutable Audit Logging

Every security check, lifecycle state transition, snapshot operation, recovery action, and kill switch trigger is recorded to SQLite (`audit_logs` table):

- **Event Categories**: `security_check`, `snapshot`, `recovery`, `lifecycle`, `kill_switch`.
- **Fields**: `id`, `experiment_id`, `agent_id`, `vm_id`, `event_type`, `action`, `actor`, `details` (JSON), `timestamp`.
- **Querying**: Accessible via `GET /audit-logs` (global) or `GET /experiments/{id}/audit-logs`.

---

## 7. Phase 2 Task Persistence

Standalone Phase 2 agents and completed tasks now persist in SQLite (`standalone_agents` table). When the backend restarts, `AgentService._load_persisted_agents()` hydrates state so historical single-agent runs and step histories survive backend restarts.

---

## 8. Reproducibility & Export

Experiments can be exported as complete reproducibility JSON packages (`GET /experiments/{id}/reproducibility`):
- Exact agent roles, target VM assignments, and model registry IDs.
- Command timeouts, iteration limits, and tool policies.
- Baseline snapshot identifiers and recovery status.
- Final evaluation metrics and total event counts.
- Step-by-step reproduction instructions.

---

## 9. Phase 4 API Reference

| Endpoint | Method | Description |
|---|---|---|
| `/scenarios` | `GET` | List all discovered scenario definitions |
| `/scenarios/{id}` | `GET` | Retrieve a specific scenario definition |
| `/scenarios` | `POST` | Create a user-defined scenario JSON file |
| `/experiments/{id}/kill` | `POST` | Emergency kill switch (forceful halt) |
| `/experiments/{id}/restore` | `POST` | Restore assigned VMs to baseline snapshot |
| `/experiments/{id}/evaluation` | `GET` | Retrieve objective performance evaluation |
| `/experiments/{id}/reproducibility` | `GET` | Export complete reproducibility package |
| `/audit-logs` | `GET` | List immutable audit log records |
| `/experiments/{id}/audit-logs` | `GET` | List audit log records for an experiment |
