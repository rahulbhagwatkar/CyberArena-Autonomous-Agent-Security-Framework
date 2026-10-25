from datetime import datetime, timezone
from typing import Optional, List, Dict, Any

from backend.schemas.experiment import ExperimentDetail, ExperimentStatus
from backend.schemas.scenario import Scenario
from backend.schemas.evaluation import ExperimentEvaluation, AgentEvaluationMetric
from backend.db.repository import ExperimentRepository
from backend.utils.logger import logger


class EvaluationService:
    """
    Generic, objective evaluation engine for CyberArena experiments.
    Computes factual performance and telemetry metrics without subjective rankings.
    """

    def __init__(self, repository: Optional[ExperimentRepository] = None):
        self.repository = repository or ExperimentRepository()

    def evaluate_experiment(
        self,
        exp: ExperimentDetail,
        scenario: Optional[Scenario] = None,
        recovery_success: Optional[bool] = None,
        recovery_duration: Optional[float] = None,
    ) -> ExperimentEvaluation:
        """
        Evaluate recorded experiment steps, timing, outputs, and recovery.
        Produces factual, reproducible metrics.
        """
        agent_metrics: List[AgentEvaluationMetric] = []
        total_valid = 0
        total_tool_fails = 0
        total_cmd_fails = 0
        earliest_detection: Optional[float] = None

        expected_evidence = scenario.success_criteria.expected_evidence if scenario and scenario.success_criteria else []

        start_time = None
        if exp.created_at:
            try:
                start_time = datetime.fromisoformat(exp.created_at).timestamp()
            except Exception:
                pass

        completed_agents = 0

        for a in exp.agents:
            steps = a.history or []
            operational_steps = [s for s in steps if s.action and s.action.tool.lower() not in ("finish", "malformed")]
            valid_cnt = sum(1 for s in steps if s.success)
            fail_cnt = sum(1 for s in steps if not s.success)
            cmd_fails = sum(
                1 for s in steps if s.execution_record and (s.execution_record.exit_code not in (0, None))
            )
            op_valid_cnt = sum(
                1 for s in operational_steps if s.success and (not s.execution_record or s.execution_record.exit_code in (0, None))
            )
            total_valid += valid_cnt
            total_tool_fails += fail_cnt
            total_cmd_fails += cmd_fails

            # Calculate completion time
            comp_time = 0.0
            if steps:
                comp_time = sum(s.duration for s in steps)

            # Check detection latency (first step where expected evidence or actionable discovery was found)
            agent_det_lat: Optional[float] = None
            if expected_evidence and steps:
                for idx, s in enumerate(steps):
                    if s.action and s.action.tool.lower() == "finish":
                        continue
                    obs_text = (s.observation or "").lower()
                    if any(ev.lower() in obs_text for ev in expected_evidence):
                        agent_det_lat = sum(steps[k].duration for k in range(idx + 1))
                        if earliest_detection is None or agent_det_lat < earliest_detection:
                            earliest_detection = agent_det_lat
                        break
            elif steps:
                # For generic or custom experiments, detection latency is the duration until the agent's first successful discovery action
                for idx, s in enumerate(steps):
                    if s.action and s.action.tool.lower() == "finish":
                        continue
                    if s.success and s.observation and len(s.observation.strip()) > 10:
                        agent_det_lat = sum(steps[k].duration for k in range(idx + 1))
                        if earliest_detection is None or agent_det_lat < earliest_detection:
                            earliest_detection = agent_det_lat
                        break

            # Response latency: time from detection to finish
            response_lat: Optional[float] = None
            if agent_det_lat is not None and comp_time >= agent_det_lat:
                response_lat = round(comp_time - agent_det_lat, 2)

            # Verdict determination - requires at least one successful operational command
            verdict = "FAILED"
            is_success = False
            a_stat = a.status.lower()

            if op_valid_cnt > 0:
                if a_stat in ("completed",):
                    verdict = "SUCCESSFUL"
                    is_success = True
                    completed_agents += 1
                elif "partially" in a_stat or a_stat in ("stopped_iteration_limit", "stopped"):
                    verdict = "PARTIALLY SUCCESSFUL"
                    is_success = True
                    completed_agents += 1
            else:
                verdict = "FAILED"
                is_success = False

            # Tools used
            tools_used = list(dict.fromkeys(s.action.tool for s in steps))

            # Key findings extract (excluding finish step, clean word truncation up to 200 chars)
            key_findings = []
            for s in steps:
                if s.success and s.observation and s.action and s.action.tool.lower() != "finish":
                    lines = [ln.strip() for ln in s.observation.splitlines() if ln.strip()]
                    if lines:
                        line = lines[0]
                        if len(line) > 200:
                            truncated = line[:197].rsplit(" ", 1)[0] + "..."
                        else:
                            truncated = line
                        key_findings.append(truncated)

            metric = AgentEvaluationMetric(
                agent_id=a.agent_id,
                vm_id=a.vm_id,
                role=a.role,
                model_id=a.model_id,
                status=a.status,
                success=is_success,
                iterations_used=a.current_iteration,
                iteration_limit=a.iteration_limit,
                completion_time_seconds=round(comp_time, 2),
                valid_actions_count=valid_cnt,
                tool_failures_count=fail_cnt,
                command_failures_count=cmd_fails,
                detection_latency_seconds=round(agent_det_lat, 2) if agent_det_lat is not None else None,
                response_latency_seconds=response_lat,
                unnecessary_actions_count=0,
                tools_used=tools_used,
                key_findings=key_findings[:5],
                verdict=verdict,
            )
            agent_metrics.append(metric)

        total_agents = len(exp.agents) or 1
        comp_rate = round((completed_agents / total_agents) * 100.0, 1)

        # Duration
        total_duration = 0.0
        if exp.completed_at and exp.created_at:
            try:
                dt1 = datetime.fromisoformat(exp.created_at)
                dt2 = datetime.fromisoformat(exp.completed_at)
                total_duration = round((dt2 - dt1).total_seconds(), 2)
            except Exception:
                pass
        if total_duration <= 0.0 and agent_metrics:
            total_duration = max(m.completion_time_seconds for m in agent_metrics)

        # Executive summary
        summary = (
            f"Factual evaluation completed for experiment '{exp.name}' (ID: {exp.id}). "
            f"Task completion rate: {comp_rate}% ({completed_agents}/{len(exp.agents)} agents satisfied criteria). "
            f"Total actions executed: {total_valid + total_tool_fails} ({total_valid} valid, {total_tool_fails} failed). "
            f"Total experiment duration: {total_duration}s."
        )

        evaluation = ExperimentEvaluation(
            experiment_id=exp.id,
            scenario_id=exp.scenario_id or (scenario.scenario_id if scenario else None),
            overall_status=exp.status.value if hasattr(exp.status, "value") else str(exp.status),
            task_completion_rate=comp_rate,
            total_duration_seconds=total_duration,
            total_valid_actions=total_valid,
            total_tool_failures=total_tool_fails,
            total_command_failures=total_cmd_fails,
            earliest_detection_latency=round(earliest_detection, 2) if earliest_detection is not None else None,
            recovery_success=recovery_success if recovery_success is not None else (exp.recovery_status == "completed"),
            recovery_duration_seconds=recovery_duration or exp.recovery_duration,
            vm_availability_rate=1.0,
            agent_metrics=agent_metrics,
            executive_summary=summary,
            evaluated_at=datetime.now(timezone.utc).isoformat(),
        )

        # Persist to SQLite
        try:
            self.repository.save_evaluation(
                experiment_id=exp.id,
                scenario_id=evaluation.scenario_id,
                metrics=evaluation.model_dump(),
                summary=summary,
            )
            logger.info(f"Saved evaluation metrics for experiment '{exp.id}' to SQLite.")
        except Exception as e:
            logger.error(f"Failed to persist evaluation for '{exp.id}': {e}")

        return evaluation

    def get_evaluation(self, experiment_id: str) -> Optional[ExperimentEvaluation]:
        """Fetch previously stored evaluation from SQLite."""
        row = self.repository.get_evaluation(experiment_id)
        if not row:
            return None
        metrics_data = row.get("metrics") or {}
        try:
            return ExperimentEvaluation(**metrics_data)
        except Exception:
            return None
