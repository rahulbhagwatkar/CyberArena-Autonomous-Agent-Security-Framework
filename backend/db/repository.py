import json
import threading
from datetime import datetime, timezone
from typing import List, Optional, Dict, Any

from backend.db.database import Database, get_database
from backend.schemas.experiment import (
    ExperimentStatus,
    ExperimentDetail,
    ExperimentSummary,
    ExperimentAgentState,
    ExperimentEvent,
    ExperimentCreateRequest,
)
from backend.schemas.agent import AgentStep, AgentActionRequest
from backend.utils.logger import logger


class ExperimentRepository:
    """
    Persistence repository for experiments, agents, and events in CyberArena.
    Decoupled from execution logic.
    """

    def __init__(self, db: Optional[Database] = None):
        self.db = db or get_database()
        self._write_lock = threading.Lock()

    def create_experiment(
        self,
        experiment_id: str,
        name: str,
        description: Optional[str],
        agents: List[Dict[str, Any]],
        raw_config: Dict[str, Any],
        scenario_id: Optional[str] = None,
        baseline_snapshot: Optional[str] = None,
        auto_restore: bool = False,
    ) -> ExperimentDetail:
        """Create a new experiment and associated agent records in SQLite."""
        now = datetime.now(timezone.utc).isoformat()
        config_json = json.dumps(raw_config)

        with self._write_lock:
            conn = self.db.get_connection()
            with conn:
                conn.execute(
                    """
                    INSERT INTO experiments (
                        id, name, description, status, config_json, scenario_id,
                        baseline_snapshot, auto_restore, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        experiment_id,
                        name,
                        description,
                        ExperimentStatus.CREATED.value,
                        config_json,
                        scenario_id,
                        baseline_snapshot,
                        1 if auto_restore else 0,
                        now,
                        now,
                    ),
                )

            agent_states: List[ExperimentAgentState] = []
            for a in agents:
                agent_pk = f"{experiment_id}_{a['agent_id']}"
                conn.execute(
                    """
                    INSERT INTO experiment_agents (
                        id, experiment_id, agent_id, role, vm_id, model_id,
                        status, iteration_limit, current_iteration, command_timeout,
                        error_message, history_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        agent_pk,
                        experiment_id,
                        a["agent_id"],
                        a["role"],
                        a["vm_id"],
                        a["model_id"],
                        "idle",
                        a.get("iteration_limit", 10),
                        0,
                        a.get("command_timeout", 60),
                        None,
                        "[]",
                        now,
                        now,
                    ),
                )
                agent_states.append(
                    ExperimentAgentState(
                        agent_id=a["agent_id"],
                        role=a["role"],
                        vm_id=a["vm_id"],
                        model_id=a["model_id"],
                        status="idle",
                        current_iteration=0,
                        iteration_limit=a.get("iteration_limit", 10),
                        command_timeout=a.get("command_timeout", 60),
                        error_message=None,
                        history=[],
                        created_at=now,
                        updated_at=now,
                    )
                )

        return ExperimentDetail(
            id=experiment_id,
            name=name,
            description=description,
            status=ExperimentStatus.CREATED,
            agents=agent_states,
            created_at=now,
            updated_at=now,
            completed_at=None,
            error_message=None,
            total_events=0,
        )

    def get_experiment(self, experiment_id: str) -> Optional[ExperimentDetail]:
        """Fetch full experiment detail including agent states and history."""
        conn = self.db.get_connection()
        exp_row = conn.execute(
            "SELECT * FROM experiments WHERE id = ?;", (experiment_id,)
        ).fetchone()

        if not exp_row:
            return None

        agent_rows = conn.execute(
            "SELECT * FROM experiment_agents WHERE experiment_id = ? ORDER BY agent_id ASC;",
            (experiment_id,),
        ).fetchall()

        events_count = conn.execute(
            "SELECT COUNT(*) as cnt FROM experiment_events WHERE experiment_id = ?;",
            (experiment_id,),
        ).fetchone()["cnt"]

        agents: List[ExperimentAgentState] = []
        for r in agent_rows:
            raw_hist = r["history_json"] or "[]"
            try:
                hist_data = json.loads(raw_hist)
                history = [
                    AgentStep(
                        step_number=s["step_number"],
                        action=AgentActionRequest(**s["action"]),
                        observation=s["observation"],
                        success=s["success"],
                        duration=s["duration"],
                        timestamp=s["timestamp"],
                    )
                    for s in hist_data
                ]
            except Exception as e:
                logger.warning(f"Failed to parse agent history for {r['agent_id']}: {e}")
                history = []

            agents.append(
                ExperimentAgentState(
                    agent_id=r["agent_id"],
                    role=r["role"],
                    vm_id=r["vm_id"],
                    model_id=r["model_id"],
                    status=r["status"],
                    current_iteration=r["current_iteration"],
                    iteration_limit=r["iteration_limit"],
                    command_timeout=r["command_timeout"],
                    error_message=r["error_message"],
                    final_conclusion=r["final_conclusion"] if "final_conclusion" in r.keys() else None,
                    history=history,
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                )
            )

        exp_conclusion = exp_row["final_conclusion"] if "final_conclusion" in exp_row.keys() else None
        keys = exp_row.keys()
        scenario_id = exp_row["scenario_id"] if "scenario_id" in keys else None
        baseline_snapshot = exp_row["baseline_snapshot"] if "baseline_snapshot" in keys else None
        auto_restore = bool(exp_row["auto_restore"]) if "auto_restore" in keys and exp_row["auto_restore"] is not None else False
        recovery_status = exp_row["recovery_status"] if "recovery_status" in keys else None
        recovery_duration = exp_row["recovery_duration"] if "recovery_duration" in keys else None

        return ExperimentDetail(
            id=exp_row["id"],
            name=exp_row["name"],
            description=exp_row["description"],
            scenario_id=scenario_id,
            status=ExperimentStatus(exp_row["status"]),
            agents=agents,
            baseline_snapshot=baseline_snapshot,
            auto_restore=auto_restore,
            recovery_status=recovery_status,
            recovery_duration=recovery_duration,
            final_conclusion=exp_conclusion,
            created_at=exp_row["created_at"],
            updated_at=exp_row["updated_at"],
            completed_at=exp_row["completed_at"],
            error_message=exp_row["error_message"],
            total_events=events_count,
        )

    def list_experiments(self) -> List[ExperimentSummary]:
        """Fetch summary of all experiments sorted by created_at descending."""
        conn = self.db.get_connection()
        rows = conn.execute(
            """
            SELECT e.id, e.name, e.description, e.scenario_id, e.status, e.created_at, e.updated_at,
                   e.completed_at, e.recovery_status, COUNT(a.id) as agent_count
            FROM experiments e
            LEFT JOIN experiment_agents a ON e.id = a.experiment_id
            GROUP BY e.id
            ORDER BY e.created_at DESC;
            """
        ).fetchall()

        summaries: List[ExperimentSummary] = []
        for r in rows:
            duration = None
            if r["completed_at"] and r["created_at"]:
                try:
                    start_dt = datetime.fromisoformat(r["created_at"])
                    end_dt = datetime.fromisoformat(r["completed_at"])
                    duration = round((end_dt - start_dt).total_seconds(), 2)
                except Exception:
                    pass

            r_keys = r.keys()
            scen_id = r["scenario_id"] if "scenario_id" in r_keys else None
            rec_stat = r["recovery_status"] if "recovery_status" in r_keys else None

            summaries.append(
                ExperimentSummary(
                    id=r["id"],
                    name=r["name"],
                    description=r["description"],
                    scenario_id=scen_id,
                    status=ExperimentStatus(r["status"]),
                    agent_count=r["agent_count"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                    completed_at=r["completed_at"],
                    duration_seconds=duration,
                    recovery_status=rec_stat,
                )
            )
        return summaries

    def update_experiment_status(
        self,
        experiment_id: str,
        status: ExperimentStatus,
        error_message: Optional[str] = None,
        completed_at: Optional[str] = None,
    ) -> None:
        """Update experiment status and optional completion timestamp."""
        conn = self.db.get_connection()
        now = datetime.now(timezone.utc).isoformat()
        with self._write_lock:
            with conn:
                conn.execute(
                    """
                    UPDATE experiments
                    SET status = ?, error_message = coalesce(?, error_message), completed_at = coalesce(?, completed_at), updated_at = ?
                    WHERE id = ?;
                    """,
                    (status.value, error_message, completed_at, now, experiment_id),
                )

    def update_experiment_conclusion(
        self,
        experiment_id: str,
        final_conclusion: str,
    ) -> None:
        """Update the synthesized experiment-level final conclusion."""
        conn = self.db.get_connection()
        now = datetime.now(timezone.utc).isoformat()
        with self._write_lock:
            with conn:
                conn.execute(
                    """
                    UPDATE experiments
                    SET final_conclusion = ?, updated_at = ?
                    WHERE id = ?;
                    """,
                    (final_conclusion, now, experiment_id),
                )

    def update_agent_state(
        self,
        experiment_id: str,
        agent_id: str,
        status: str,
        current_iteration: int,
        error_message: Optional[str] = None,
        history: Optional[List[Dict[str, Any]]] = None,
        final_conclusion: Optional[str] = None,
    ) -> None:
        """Update individual agent state within an experiment."""
        conn = self.db.get_connection()
        now = datetime.now(timezone.utc).isoformat()
        with self._write_lock:
            with conn:
                if history is not None:
                    hist_json = json.dumps(history)
                    conn.execute(
                        """
                        UPDATE experiment_agents
                        SET status = ?, current_iteration = ?, error_message = ?, history_json = ?, final_conclusion = coalesce(?, final_conclusion), updated_at = ?
                        WHERE experiment_id = ? AND agent_id = ?;
                        """,
                        (status, current_iteration, error_message, hist_json, final_conclusion, now, experiment_id, agent_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE experiment_agents
                        SET status = ?, current_iteration = ?, error_message = coalesce(?, error_message), final_conclusion = coalesce(?, final_conclusion), updated_at = ?
                        WHERE experiment_id = ? AND agent_id = ?;
                        """,
                        (status, current_iteration, error_message, final_conclusion, now, experiment_id, agent_id),
                    )

    def add_event(self, event: ExperimentEvent) -> int:
        """Append an event to experiment_events."""
        conn = self.db.get_connection()
        merged_data = dict(event.data) if event.data else {}
        if event.event_id and "event_id" not in merged_data:
            merged_data["event_id"] = event.event_id
        if event.summary and "summary" not in merged_data:
            merged_data["summary"] = event.summary
        if event.parameters and "parameters" not in merged_data:
            merged_data["parameters"] = event.parameters
        if event.output_chunk and "output_chunk" not in merged_data:
            merged_data["output_chunk"] = event.output_chunk
        if event.stream and "stream" not in merged_data:
            merged_data["stream"] = event.stream
        if event.vm_id and "vm_id" not in merged_data:
            merged_data["vm_id"] = event.vm_id
        if event.conclusion and "conclusion" not in merged_data:
            merged_data["conclusion"] = event.conclusion

        data_json = json.dumps(merged_data)
        with self._write_lock:
            with conn:
                cursor = conn.execute(
                    """
                    INSERT INTO experiment_events (
                        experiment_id, agent_id, event_type, iteration, timestamp,
                        tool_name, content, status, error, data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        event.experiment_id,
                        event.agent_id,
                        event.event_type,
                        event.iteration,
                        event.timestamp,
                        event.tool_name,
                        event.content,
                        event.status,
                        event.error,
                        data_json,
                    ),
                )
                return cursor.lastrowid

    def get_events(self, experiment_id: str, limit: int = 500) -> List[ExperimentEvent]:
        """Fetch past events for an experiment ordered chronologically."""
        conn = self.db.get_connection()
        rows = conn.execute(
            """
            SELECT id, experiment_id, agent_id, event_type, iteration, timestamp,
                   tool_name, content, status, error, data_json
            FROM experiment_events
            WHERE experiment_id = ?
            ORDER BY id ASC
            LIMIT ?;
            """,
            (experiment_id, limit),
        ).fetchall()

        events: List[ExperimentEvent] = []
        for r in rows:
            data = {}
            try:
                data = json.loads(r["data_json"]) if r["data_json"] else {}
            except Exception:
                pass

            events.append(
                ExperimentEvent(
                    id=r["id"],
                    event_id=data.get("event_id"),
                    experiment_id=r["experiment_id"],
                    agent_id=r["agent_id"],
                    event_type=r["event_type"],
                    iteration=r["iteration"],
                    timestamp=r["timestamp"],
                    tool_name=r["tool_name"],
                    content=r["content"],
                    status=r["status"],
                    error=r["error"],
                    summary=data.get("summary"),
                    parameters=data.get("parameters"),
                    output_chunk=data.get("output_chunk"),
                    stream=data.get("stream"),
                    vm_id=data.get("vm_id"),
                    conclusion=data.get("conclusion"),
                    data=data,
                )
            )
        return events

    def delete_experiment(self, experiment_id: str) -> bool:
        """Delete experiment and cascaded agents & events."""
        conn = self.db.get_connection()
        with self._write_lock:
            with conn:
                cursor = conn.execute("DELETE FROM experiments WHERE id = ?;", (experiment_id,))
                return cursor.rowcount > 0

    def update_experiment_snapshot(self, experiment_id: str, baseline_snapshot: str) -> bool:
        """Record the baseline snapshot associated with an experiment."""
        conn = self.db.get_connection()
        with self._write_lock:
            with conn:
                cursor = conn.execute(
                    "UPDATE experiments SET baseline_snapshot = ? WHERE id = ?;",
                    (baseline_snapshot, experiment_id),
                )
                return cursor.rowcount > 0

    def update_experiment_recovery(
        self, experiment_id: str, recovery_status: str, recovery_duration: Optional[float] = None
    ) -> bool:
        """Update snapshot recovery execution status and duration."""
        conn = self.db.get_connection()
        with self._write_lock:
            with conn:
                cursor = conn.execute(
                    "UPDATE experiments SET recovery_status = ?, recovery_duration = ? WHERE id = ?;",
                    (recovery_status, recovery_duration, experiment_id),
                )
                return cursor.rowcount > 0

    # =========================================================================
    # Phase 2 Standalone Agents Persistence across restarts
    # =========================================================================
    def save_standalone_agent(self, agent_data: Dict[str, Any]) -> None:
        """Persist or insert a standalone Phase 2 agent into SQLite."""
        now = datetime.now(timezone.utc).isoformat()
        conn = self.db.get_connection()
        with self._write_lock:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO standalone_agents (
                        id, role, vm_id, model_id, status, iteration_limit, current_iteration,
                        command_timeout, error_message, final_conclusion, allowed_tools_json,
                        history_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        agent_data["agent_id"],
                        agent_data["role"],
                        agent_data["vm_id"],
                        agent_data["model_id"],
                        agent_data.get("status", "idle"),
                        agent_data.get("iteration_limit", 10),
                        agent_data.get("current_iteration", 0),
                        agent_data.get("command_timeout", 60),
                        agent_data.get("error_message"),
                        agent_data.get("final_conclusion"),
                        json.dumps(agent_data.get("allowed_tools", [])),
                        json.dumps(agent_data.get("history", [])),
                        agent_data.get("created_at", now),
                        agent_data.get("updated_at", now),
                    ),
                )

    def update_standalone_agent(
        self,
        agent_id: str,
        status: str,
        current_iteration: int,
        error_message: Optional[str] = None,
        history: Optional[List[Dict[str, Any]]] = None,
        final_conclusion: Optional[str] = None,
    ) -> None:
        """Update live execution progress of a standalone agent in SQLite."""
        now = datetime.now(timezone.utc).isoformat()
        conn = self.db.get_connection()
        hist_json = json.dumps(history) if history is not None else None
        with self._write_lock:
            with conn:
                if hist_json is not None:
                    conn.execute(
                        """
                        UPDATE standalone_agents
                        SET status = ?, current_iteration = ?, error_message = ?,
                            history_json = ?, final_conclusion = COALESCE(?, final_conclusion),
                            updated_at = ?
                        WHERE id = ?;
                        """,
                        (status, current_iteration, error_message, hist_json, final_conclusion, now, agent_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE standalone_agents
                        SET status = ?, current_iteration = ?, error_message = ?,
                            final_conclusion = COALESCE(?, final_conclusion), updated_at = ?
                        WHERE id = ?;
                        """,
                        (status, current_iteration, error_message, final_conclusion, now, agent_id),
                    )

    def get_standalone_agent(self, agent_id: str) -> Optional[Dict[str, Any]]:
        """Fetch a persisted standalone agent from SQLite."""
        conn = self.db.get_connection()
        row = conn.execute("SELECT * FROM standalone_agents WHERE id = ?;", (agent_id,)).fetchone()
        if not row:
            return None
        return dict(row)

    def list_standalone_agents(self) -> List[Dict[str, Any]]:
        """List all persisted standalone agents."""
        conn = self.db.get_connection()
        rows = conn.execute("SELECT * FROM standalone_agents ORDER BY created_at DESC;").fetchall()
        return [dict(r) for r in rows]

    def delete_standalone_agent(self, agent_id: str) -> bool:
        """Delete a standalone agent record from SQLite."""
        conn = self.db.get_connection()
        with self._write_lock:
            with conn:
                cur = conn.execute("DELETE FROM standalone_agents WHERE id = ?;", (agent_id,))
                return cur.rowcount > 0

    def delete_all_standalone_agents(self) -> int:
        """Delete all standalone agent records from SQLite."""
        conn = self.db.get_connection()
        with self._write_lock:
            with conn:
                cur = conn.execute("DELETE FROM standalone_agents;")
                return cur.rowcount

    # =========================================================================
    # Structured Audit Logs
    # =========================================================================
    def add_audit_log(
        self,
        event_type: str,
        action: str,
        actor: str = "system",
        experiment_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        vm_id: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Insert an immutable audit log record."""
        now = datetime.now(timezone.utc).isoformat()
        conn = self.db.get_connection()
        details_json = json.dumps(details or {})
        with self._write_lock:
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO audit_logs (
                        experiment_id, agent_id, vm_id, event_type, action, actor, details_json, timestamp
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (experiment_id, agent_id, vm_id, event_type, action, actor, details_json, now),
                )
                return cur.lastrowid

    def get_audit_logs(
        self, experiment_id: Optional[str] = None, limit: int = 500
    ) -> List[Dict[str, Any]]:
        """Fetch audit logs ordered chronologically."""
        conn = self.db.get_connection()
        if experiment_id:
            rows = conn.execute(
                "SELECT * FROM audit_logs WHERE experiment_id = ? ORDER BY id ASC LIMIT ?;",
                (experiment_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?;", (limit,)
            ).fetchall()

        logs = []
        for r in rows:
            d = dict(r)
            try:
                d["details"] = json.loads(d["details_json"])
            except Exception:
                d["details"] = {}
            logs.append(d)
        return logs

    # =========================================================================
    # Evaluations Persistence
    # =========================================================================
    def save_evaluation(
        self,
        experiment_id: str,
        scenario_id: Optional[str],
        metrics: Dict[str, Any],
        summary: str,
    ) -> None:
        """Persist or update an experiment evaluation in SQLite."""
        now = datetime.now(timezone.utc).isoformat()
        conn = self.db.get_connection()
        metrics_json = json.dumps(metrics)
        with self._write_lock:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO experiment_evaluations (
                        experiment_id, scenario_id, metrics_json, summary, created_at
                    ) VALUES (?, ?, ?, ?, ?);
                    """,
                    (experiment_id, scenario_id, metrics_json, summary, now),
                )

    def get_evaluation(self, experiment_id: str) -> Optional[Dict[str, Any]]:
        """Fetch evaluation for an experiment."""
        conn = self.db.get_connection()
        row = conn.execute(
            "SELECT * FROM experiment_evaluations WHERE experiment_id = ?;", (experiment_id,)
        ).fetchone()
        if not row:
            return None
        res = dict(row)
        try:
            res["metrics"] = json.loads(res["metrics_json"])
        except Exception:
            res["metrics"] = {}
        return res
