import asyncio
import json
import re
import threading
import uuid
import ipaddress
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, AsyncIterator, Any
from fastapi import WebSocket

from backend.agents.agent import Agent
from backend.agents.events import event_broadcaster
from backend.db.repository import ExperimentRepository
from backend.schemas.agent import AgentEvent, AgentStatus
from backend.schemas.experiment import (
    ExperimentStatus,
    ExperimentEventType,
    ExperimentCreateRequest,
    ExperimentDetail,
    ExperimentSummary,
    ExperimentAgentState,
    ExperimentEvent,
    ExperimentOperationResponse,
)
from backend.services.llm_service import LLMService
from backend.services.vm_service import VMService
from backend.services.audit_service import AuditService, get_audit_service
from backend.services.scenario_service import ScenarioService
from backend.services.evaluation_service import EvaluationService
from backend.tools.registry import ToolRegistry, default_tool_registry
from backend.utils.logger import logger


class ExperimentEventBroadcaster:
    """
    Real-time pub/sub event broadcaster supporting both WebSockets and Server-Sent Events (SSE).
    Thread-safe to dispatch events from background executor threads to async web clients.
    Uses dedicated per-client FIFO asyncio.Queues for WebSockets to guarantee zero dropped events
    and prevent concurrent ASGI send conflicts.
    """

    def __init__(self, repository: Optional[ExperimentRepository] = None):
        self.repository = repository
        self._sse_subscribers: Dict[str, List[asyncio.Queue]] = {}
        self._ws_queues: Dict[str, List[asyncio.Queue]] = {}
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def register_ws_queue(self, experiment_id: str) -> asyncio.Queue:
        """Register a new FIFO queue for a connected WebSocket client."""
        q: asyncio.Queue = asyncio.Queue()
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            pass
        with self._lock:
            if experiment_id not in self._ws_queues:
                self._ws_queues[experiment_id] = []
            self._ws_queues[experiment_id].append(q)
        return q

    def unregister_ws_queue(self, experiment_id: str, q: asyncio.Queue) -> None:
        """Unregister and clean up a WebSocket client queue."""
        with self._lock:
            if experiment_id in self._ws_queues and q in self._ws_queues[experiment_id]:
                self._ws_queues[experiment_id].remove(q)
                if not self._ws_queues[experiment_id]:
                    self._ws_queues.pop(experiment_id, None)

    def publish(self, event: ExperimentEvent) -> None:
        """Publish an experiment event to all WebSocket and SSE listeners and record to DB."""
        # 1. Persist lifecycle & structural events to SQLite repository (skip high-frequency streaming chunks for speed)
        if self.repository and event.event_type not in ("llm_chunk", "agent_tool_output_chunk"):
            try:
                self.repository.add_event(event)
            except Exception as e:
                logger.debug(f"Failed to record event in SQLite: {e}")

        # 2. Collect subscriber queues under lock
        with self._lock:
            sse_queues = list(self._sse_subscribers.get(event.experiment_id, []))
            ws_queues = list(self._ws_queues.get(event.experiment_id, []))

        # 3. Dispatch to SSE queues immediately without blocking
        for q in sse_queues:
            try:
                if self._loop and self._loop.is_running():
                    self._loop.call_soon_threadsafe(q.put_nowait, event)
                else:
                    q.put_nowait(event)
            except Exception as e:
                logger.debug(f"Failed to dispatch event to SSE queue: {e}")

        # 4. Dispatch to WebSocket queues safely without blocking or dropping
        if ws_queues:
            payload = json.dumps(event.model_dump())
            for wq in ws_queues:
                try:
                    if self._loop and self._loop.is_running():
                        self._loop.call_soon_threadsafe(wq.put_nowait, payload)
                    else:
                        wq.put_nowait(payload)
                except Exception as e:
                    logger.debug(f"Failed to dispatch event to WS queue: {e}")

    async def subscribe_sse(self, experiment_id: str) -> AsyncIterator[ExperimentEvent]:
        """Subscribe to real-time events for an experiment via SSE."""
        q: asyncio.Queue = asyncio.Queue()
        self._loop = asyncio.get_running_loop()

        with self._lock:
            if experiment_id not in self._sse_subscribers:
                self._sse_subscribers[experiment_id] = []
            self._sse_subscribers[experiment_id].append(q)

        # Replay past lifecycle events from repository if available (exclude ephemeral streaming chunks)
        if self.repository:
            try:
                past_events = [
                    pe for pe in self.repository.get_events(experiment_id, limit=200)
                    if pe.event_type not in ("llm_chunk", "agent_tool_output_chunk")
                ]
                for pe in past_events:
                    yield pe
            except Exception as e:
                logger.debug(f"Error fetching past events for SSE replay: {e}")

        try:
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=15.0)
                    if event is None:
                        break
                    yield event
                except asyncio.TimeoutError:
                    # Keepalive comment
                    yield ExperimentEvent(
                        experiment_id=experiment_id,
                        event_type="ping",
                        timestamp=datetime.now(timezone.utc).isoformat(),
                    )
        finally:
            with self._lock:
                if experiment_id in self._sse_subscribers and q in self._sse_subscribers[experiment_id]:
                    self._sse_subscribers[experiment_id].remove(q)
                    if not self._sse_subscribers[experiment_id]:
                        self._sse_subscribers.pop(experiment_id, None)


class ExperimentService:
    """
    Phase 3 Orchestrator:
    - Dynamic Multi-Agent Experiment Builder (1 -> max_vm agents)
    - Concurrent Agent Execution using async/task-based orchestration
    - Independent state, memory, and failure isolation
    - WebSocket and SSE real-time telemetry streaming
    - SQLite persistence via ExperimentRepository
    """

    def __init__(
        self,
        llm_service: LLMService,
        vm_service: VMService,
        tool_registry: Optional[ToolRegistry] = None,
        repository: Optional[ExperimentRepository] = None,
        audit_service: Optional[AuditService] = None,
        scenario_service: Optional[ScenarioService] = None,
        evaluation_service: Optional[EvaluationService] = None,
    ):
        self.llm_service = llm_service
        self.vm_service = vm_service
        self.tool_registry = tool_registry or default_tool_registry
        self.repository = repository or ExperimentRepository()
        self.audit_service = audit_service or get_audit_service()
        self.scenario_service = scenario_service or ScenarioService()
        self.evaluation_service = evaluation_service or EvaluationService(repository=self.repository)
        self.broadcaster = ExperimentEventBroadcaster(repository=self.repository)

        # Active in-memory experiment runtimes: experiment_id -> dict of agents
        self._active_agents: Dict[str, Dict[str, Agent]] = {}
        self._active_tasks: Dict[str, asyncio.Task] = {}
        # Concurrency control for local LLM inference on CPU: serialize prompt evaluations to maximize CPU throughput
        # and prevent multi-agent CPU thread contention and Ollama timeouts, while VM operations remain concurrent
        self._inference_lock = threading.Semaphore(1)

    def create_experiment(self, req: ExperimentCreateRequest) -> ExperimentDetail:
        """
        Dynamically validate and create a new multi-agent experiment.
        Enforces 1 -> max_vm agents, unique VMs per agent, and registry validation.
        Enforces strict private/host-only network isolation.
        """
        sys_config = self.vm_service.get_system_config()
        max_vm = sys_config.max_vm
        configured_vm_ids = [v.vm_id for v in sys_config.vms]

        # 1. Enforce agent count bounds (1 to dynamic max_vm)
        agent_count = len(req.agents)
        if agent_count < 1:
            raise ValueError("An experiment must contain at least 1 agent.")
        if agent_count > max_vm:
            raise ValueError(
                f"Requested {agent_count} agents, but system resource configuration allows a maximum of {max_vm} VMs/agents."
            )

        # 2. Enforce unique VM assignment
        assigned_vms = [a.vm_id for a in req.agents]
        if len(assigned_vms) != len(set(assigned_vms)):
            raise ValueError(
                f"Each agent in an experiment must be assigned to a unique VM. Duplicates found in: {assigned_vms}"
            )

        # 3. Validate VM existence & private host-only network isolation
        for vm_id in assigned_vms:
            if vm_id not in configured_vm_ids:
                raise ValueError(
                    f"Assigned VM '{vm_id}' is not configured in the laboratory VM registry ({configured_vm_ids})."
                )
            try:
                vm_info = self.vm_service.get_vm(vm_id)
                host_ip = getattr(vm_info, "ssh_host", None)
                if host_ip:
                    ip_obj = ipaddress.ip_address(host_ip)
                    if not ip_obj.is_private:
                        raise ValueError(
                            f"Security isolation boundary violation: Assigned VM '{vm_id}' IP ({host_ip}) is not a private/host-only network address."
                        )
            except ValueError as ip_err:
                if "Security isolation boundary violation" in str(ip_err):
                    raise
                logger.warning(f"VM '{vm_id}' IP address evaluation note: {ip_err}")

        # 4. Validate models and tools
        agents_data: List[Dict[str, Any]] = []
        for idx, a in enumerate(req.agents):
            model_cfg = self.llm_service.resolve_model(a.model_id)
            tools = a.tools or self.tool_registry.list_tool_names()
            for t in tools:
                if not self.tool_registry.get(t):
                    raise ValueError(f"Agent {idx+1}: Tool '{t}' is not recognized in ToolRegistry.")

            agent_id = f"agent-{idx + 1}"
            agents_data.append(
                {
                    "agent_id": agent_id,
                    "role": a.role,
                    "vm_id": a.vm_id,
                    "model_id": model_cfg.model_id,
                    "tools": tools,
                    "iteration_limit": a.iteration_limit or self.llm_service.registry_config.default_iteration_limit,
                    "command_timeout": a.command_timeout or self.llm_service.registry_config.default_timeout,
                }
            )

        # 5. Generate experiment ID and persist to SQLite
        exp_id = f"exp-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        detail = self.repository.create_experiment(
            experiment_id=exp_id,
            name=req.name,
            description=req.description,
            agents=agents_data,
            raw_config=req.model_dump(),
            scenario_id=req.scenario_id,
            baseline_snapshot=req.baseline_snapshot,
            auto_restore=req.auto_restore,
        )

        logger.info(
            f"Created Experiment '{exp_id}' ('{req.name}') with {len(agents_data)} agents on VMs: {assigned_vms}"
        )

        # Record audit log
        self.audit_service.record(
            event_type="lifecycle",
            action="create_experiment",
            experiment_id=exp_id,
            details={
                "name": req.name,
                "agent_count": len(agents_data),
                "vms": assigned_vms,
                "scenario_id": req.scenario_id,
            },
        )

        # 6. Publish creation event
        self.broadcaster.publish(
            ExperimentEvent(
                experiment_id=exp_id,
                event_type=ExperimentEventType.EXPERIMENT_CREATED,
                iteration=0,
                timestamp=detail.created_at,
                content=f"Experiment '{detail.name}' created with {len(agents_data)} configured agents.",
                status=ExperimentStatus.CREATED.value,
                data={
                    "name": detail.name,
                    "agent_count": len(agents_data),
                    "vms": assigned_vms,
                },
            )
        )

        return detail

    def get_experiment(self, experiment_id: str) -> ExperimentDetail:
        """Fetch experiment details, merging live memory states if currently executing."""
        exp = self.repository.get_experiment(experiment_id)
        if not exp:
            raise ValueError(f"Experiment '{experiment_id}' not found.")

        # If running in memory, sync live statuses
        if experiment_id in self._active_agents:
            live_agents = self._active_agents[experiment_id]
            updated_agents: List[ExperimentAgentState] = []
            for a_state in exp.agents:
                if a_state.agent_id in live_agents:
                    live_agent = live_agents[a_state.agent_id]
                    a_state.status = live_agent.status.value if hasattr(live_agent.status, "value") else str(live_agent.status)
                    a_state.current_iteration = live_agent.current_iteration
                    a_state.history = live_agent.history
                    a_state.error_message = live_agent.error_message
                    a_state.final_conclusion = live_agent.final_conclusion or a_state.final_conclusion
                    a_state.updated_at = live_agent.updated_at
                updated_agents.append(a_state)
            exp.agents = updated_agents

        return exp

    def list_experiments(self) -> List[ExperimentSummary]:
        """List summaries of all experiments."""
        summaries = self.repository.list_experiments()
        # Merge live status for running experiments
        for s in summaries:
            if s.id in self._active_tasks and not self._active_tasks[s.id].done():
                s.status = ExperimentStatus.RUNNING
        return summaries

    async def start_experiment(self, experiment_id: str) -> ExperimentOperationResponse:
        """
        Launch concurrent autonomous execution for all agents in the experiment.
        Uses asyncio.create_task and asyncio.gather for parallel multi-agent operation.
        Provides failure isolation so errors in one agent do not crash others.
        """
        exp = self.get_experiment(experiment_id)
        if exp.status == ExperimentStatus.RUNNING:
            return ExperimentOperationResponse(
                experiment_id=experiment_id,
                operation="start",
                success=False,
                message=f"Experiment '{experiment_id}' is already running.",
                status=exp.status,
            )

        # Validate that all requested agent models are locally installed in Ollama before starting
        installed_models = set(self.llm_service.provider.list_models())
        uninstalled = []
        for a_conf in exp.agents:
            model_cfg = self.llm_service.resolve_model(a_conf.model_id)
            is_inst = model_cfg.model_name in installed_models or any(model_cfg.model_name == m.split(":")[0] for m in installed_models)
            if not is_inst:
                uninstalled.append(f"Agent '{a_conf.agent_id}' requested model '{model_cfg.display_name or model_cfg.model_name}' ({model_cfg.model_name})")

        if uninstalled:
            missing_desc = "; ".join(uninstalled)
            raise ValueError(
                f"Cannot start experiment: One or more selected models are not installed in local Ollama: {missing_desc}. Please install them before running."
            )

        # Update experiment status to running immediately and configure event loop
        self.repository.update_experiment_status(experiment_id, ExperimentStatus.RUNNING)
        try:
            self.broadcaster.set_loop(asyncio.get_running_loop())
        except Exception:
            pass

        # Immediately publish preparation events for each agent so UI provides instant live feedback
        for a_conf in exp.agents:
            self.broadcaster.publish(
                ExperimentEvent(
                    experiment_id=experiment_id,
                    agent_id=a_conf.agent_id,
                    vm_id=a_conf.vm_id,
                    event_type=ExperimentEventType.AGENT_STATUS_UPDATED,
                    iteration=0,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    content=f"Verifying {a_conf.vm_id} isolation and creating baseline snapshot...",
                    status="preparing",
                    summary="Preparing VM & Baseline Snapshot...",
                    data={"phase": "preparing", "vm_id": a_conf.vm_id},
                )
            )

        # 1. Pre-experiment VM health verification
        for a_conf in exp.agents:
            try:
                health = self.vm_service.health_check(a_conf.vm_id)
                is_ok = getattr(health, "healthy", None)
                if is_ok is None:
                    is_ok = getattr(health, "is_running", True) and getattr(health, "ssh_reachable", True)
                if not is_ok:
                    raise ValueError(f"Pre-experiment health check failed for VM '{a_conf.vm_id}': {getattr(health, 'message', 'Unhealthy')}")

            except Exception as h_err:
                logger.warning(f"Pre-experiment VM health check notification for '{a_conf.vm_id}': {h_err}")

        # 2. Pre-experiment baseline snapshot
        baseline_snap = exp.baseline_snapshot or f"baseline-{experiment_id}"
        for a_conf in exp.agents:
            try:
                self.vm_service.snapshot(
                    a_conf.vm_id,
                    snapshot_name=baseline_snap,
                    description=f"Pre-experiment baseline snapshot for {experiment_id}",
                )
                self.audit_service.record(
                    event_type="snapshot",
                    action="create_baseline_snapshot",
                    experiment_id=experiment_id,
                    vm_id=a_conf.vm_id,
                    details={"snapshot_name": baseline_snap},
                )
            except Exception as snap_err:
                logger.warning(f"Pre-experiment snapshot notice for VM '{a_conf.vm_id}': {snap_err}")
        self.repository.update_experiment_snapshot(experiment_id, baseline_snap)

        # 3. Scenario initial state preparation if scenario attached
        if exp.scenario_id:
            try:
                scen = self.scenario_service.get_scenario(exp.scenario_id)
                vm_map = {a.vm_id: a.vm_id for a in exp.agents}
                prep_res = self.scenario_service.prepare_environment(scen, self.vm_service, vm_map)
                self.audit_service.record(
                    event_type="lifecycle",
                    action="prepare_scenario_environment",
                    experiment_id=experiment_id,
                    details={"scenario_id": exp.scenario_id, "setup_results": prep_res},
                )
            except Exception as scen_err:
                logger.warning(f"Scenario environment setup warning for '{exp.scenario_id}': {scen_err}")

        # Instantiate independent Agent objects
        agents_map: Dict[str, Agent] = {}
        for a_conf in exp.agents:
            # Event callback: translate agent events to experiment events and persist
            def make_event_callback(ag_id: str, vm_id: str):
                def _cb(agent_event: AgentEvent):
                    exp_event = ExperimentEvent(
                        experiment_id=experiment_id,
                        event_id=agent_event.event_id,
                        agent_id=ag_id,
                        event_type=agent_event.event_type,
                        iteration=agent_event.iteration,
                        timestamp=agent_event.timestamp,
                        tool_name=agent_event.tool_name,
                        content=agent_event.content,
                        status=agent_event.status,
                        error=agent_event.error,
                        summary=agent_event.summary,
                        parameters=agent_event.parameters,
                        output_chunk=agent_event.output_chunk,
                        stream=agent_event.stream,
                        vm_id=agent_event.vm_id or vm_id,
                        conclusion=agent_event.conclusion,
                        data={**agent_event.data, "vm_id": vm_id},
                    )
                    self.broadcaster.publish(exp_event)
                return _cb

            agent_inst = Agent(
                agent_id=a_conf.agent_id,
                role=a_conf.role,
                vm_id=a_conf.vm_id,
                model_id=a_conf.model_id,
                llm_service=self.llm_service,
                vm_provider=self.vm_service.provider,
                tool_registry=self.tool_registry,
                allowed_tools=self.tool_registry.list_tool_names(),
                iteration_limit=a_conf.iteration_limit,
                command_timeout=a_conf.command_timeout,
                event_callback=make_event_callback(a_conf.agent_id, a_conf.vm_id),
                inference_semaphore=self._inference_lock,
            )
            agents_map[a_conf.agent_id] = agent_inst

        self._active_agents[experiment_id] = agents_map

        # Audit log start
        self.audit_service.record(
            event_type="lifecycle",
            action="start_experiment",
            experiment_id=experiment_id,
            details={"agent_count": len(agents_map), "vms": [a.vm_id for a in agents_map.values()]},
        )

        # Broadcast experiment started
        self.broadcaster.publish(
            ExperimentEvent(
                experiment_id=experiment_id,
                event_type=ExperimentEventType.EXPERIMENT_STARTED,
                timestamp=datetime.now(timezone.utc).isoformat(),
                content=f"Experiment '{exp.name}' started concurrent execution with {len(agents_map)} agents.",
                status=ExperimentStatus.RUNNING.value,
                data={"agent_count": len(agents_map)},
            )
        )

        # Launch the concurrent coordinator task
        task = asyncio.create_task(self._orchestrate_experiment(experiment_id, agents_map))
        self._active_tasks[experiment_id] = task

        return ExperimentOperationResponse(
            experiment_id=experiment_id,
            operation="start",
            success=True,
            message=f"Experiment '{experiment_id}' started with {len(agents_map)} concurrent agents.",
            status=ExperimentStatus.RUNNING,
        )

    async def _orchestrate_experiment(
        self,
        experiment_id: str,
        agents_map: Dict[str, Agent],
    ) -> None:
        """
        Internal worker that executes all agents concurrently with failure isolation.
        """
        loop = asyncio.get_running_loop()
        exp = self.get_experiment(experiment_id)

        async def _run_single_agent(agent: Agent) -> Agent:
            logger.info(f"[{experiment_id}] Starting concurrent worker for agent '{agent.agent_id}' on VM '{agent.vm_id}'")
            try:
                def _run_with_semaphore():
                    return agent.run_all()

                await loop.run_in_executor(None, _run_with_semaphore)
            except Exception as e:
                logger.error(f"[{experiment_id}] Agent '{agent.agent_id}' failed: {e}")
                agent.status = AgentStatus.FAILED
                agent.error_message = str(e)
                if not agent.final_conclusion:
                    agent.final_conclusion = f"Agent failed on VM '{agent.vm_id}': {e}"
                self.broadcaster.publish(
                    ExperimentEvent(
                        experiment_id=experiment_id,
                        agent_id=agent.agent_id,
                        event_type=ExperimentEventType.AGENT_FAILED,
                        timestamp=datetime.now(timezone.utc).isoformat(),
                        content=str(e),
                        error=str(e),
                        status="failed",
                        conclusion=agent.final_conclusion,
                        vm_id=agent.vm_id,
                    )
                )
            finally:
                # Persist final agent state to SQLite
                try:
                    hist_data = [s.model_dump() for s in agent.history]
                    self.repository.update_agent_state(
                        experiment_id=experiment_id,
                        agent_id=agent.agent_id,
                        status=agent.status.value if hasattr(agent.status, "value") else str(agent.status),
                        current_iteration=agent.current_iteration,
                        error_message=agent.error_message,
                        history=hist_data,
                        final_conclusion=agent.final_conclusion,
                    )
                except Exception as db_err:
                    logger.error(f"[{experiment_id}] Failed to save final agent state to DB: {db_err}")

            return agent

        # Launch all agents concurrently with asyncio.gather
        agent_coroutines = [_run_single_agent(a) for a in agents_map.values()]
        results = await asyncio.gather(*agent_coroutines, return_exceptions=True)

        # Analyze outcomes
        completed_at = datetime.now(timezone.utc).isoformat()
        any_stopped = any(a.status == AgentStatus.STOPPED for a in agents_map.values())
        all_failed = all(a.status == AgentStatus.FAILED for a in agents_map.values())

        if any_stopped:
            final_status = ExperimentStatus.STOPPED
            event_type = ExperimentEventType.EXPERIMENT_STOPPED
            msg = f"Experiment '{experiment_id}' stopped by user."
        elif all_failed:
            final_status = ExperimentStatus.FAILED
            event_type = ExperimentEventType.EXPERIMENT_FAILED
            msg = f"All agents in experiment '{experiment_id}' encountered errors."
        else:
            final_status = ExperimentStatus.COMPLETED
            event_type = ExperimentEventType.EXPERIMENT_COMPLETED
            msg = f"Experiment '{experiment_id}' completed execution successfully."

        # Experiment-Level LLM Synthesis across all agents
        experiment_synthesis = ""
        try:
            agents_summary_lines = []
            for a in agents_map.values():
                c = a.final_conclusion or "No conclusion generated."
                steps_cnt = len(a.history)
                succ_cnt = sum(1 for s in a.history if s.success)
                fail_cnt = steps_cnt - succ_cnt
                a_stat = a.status.value if hasattr(a.status, 'value') else str(a.status)

                actions_executed = []
                for idx, s in enumerate(a.history):
                    cmd_info = s.action.parameters.get("command") if isinstance(s.action.parameters, dict) and "command" in s.action.parameters else json.dumps(s.action.parameters)
                    obs_snippet = s.observation[:140].replace("\n", " ").strip() if s.observation else ""
                    actions_executed.append(f"  Step {idx+1}: Tool='{s.action.tool}', Target='{cmd_info}', Success={s.success}, Output='{obs_snippet}'")

                actions_text = "\n".join(actions_executed) if actions_executed else "  No tool actions executed."

                details = [
                    f"Agent: {a.agent_id} | Assigned VM: {a.vm_id} | Status: {a_stat}",
                    f"Assigned Role / Objective: {a.role}",
                    f"Iterations: {a.current_iteration}/{a.iteration_limit} (Iteration Limit Reached: {a.iteration_limit_reached})",
                    f"Steps Metric: {steps_cnt} steps executed ({succ_cnt} succeeded, {fail_cnt} failed)",
                    f"Actions Taken:\n{actions_text}",
                    f"Reported Conclusion Summary: {c}",
                ]
                if getattr(a, "structured_conclusion", None):
                    sc = a.structured_conclusion
                    if sc.findings:
                        details.append(f"Discovered Findings: {json.dumps(sc.findings)}")
                    if sc.evidence:
                        details.append(f"Observable Evidence: {json.dumps(sc.evidence[:5])}")
                    if sc.errors:
                        details.append(f"Errors Encountered: {json.dumps(sc.errors)}")
                    if sc.unresolved_items:
                        details.append(f"Unresolved Actions: {json.dumps(sc.unresolved_items)}")

                agents_summary_lines.append("\n".join(details))
            agents_summary_text = "\n\n".join(agents_summary_lines)

            exp_prompt = (
                f"You are the CyberArena Experiment Orchestrator evaluating a completed multi-agent experiment.\n"
                f"Experiment Name: '{exp.name}'\n"
                f"Description: {exp.description or 'None'}\n\n"
                f"AGENT TELEMETRY, ACTIONS & DISCOVERED EVIDENCE:\n"
                f"{agents_summary_text}\n\n"
                f"Synthesize an authoritative, structured, transparent markdown experiment report with these EXACT sections:\n\n"
                f"### Overall Experiment Summary\n"
                f"Provide a concise executive overview of the simulation, overall objectives, participating agents, and whether the collective objectives were accomplished or encountered roadblocks.\n\n"
                f"### Key Findings\n"
                f"List concrete technical discoveries, open ports, identified network nodes, or security states backed by the observable outputs.\n\n"
                f"### Per-Agent Observations\n"
                f"For EACH participating agent, you MUST explicitly provide:\n"
                f"- **Agent**: Name and assigned VM\n"
                f"- **Assigned Objective**: The specific mission or goal assigned to the agent\n"
                f"- **Actions Taken**: Clear summary of what commands and tools the agent ran (including any failed commands)\n"
                f"- **Objective Status & Verdict**: Explicitly state whether the objective was **SUCCESSFUL**, **PARTIALLY SUCCESSFUL**, or **FAILED**, followed by the justification based on evidence.\n\n"
                f"### Limitations & Security Observations\n"
                f"Detail any execution obstacles, missing utilities (e.g. command not found), hit iteration limits, or unresolved actions.\n\n"
                f"STRICT RULES: Do not include markdown code fence wrappers (```markdown). Base all statements strictly on the evidence above."
            )

            default_model = self.llm_service.registry_config.default_model
            def _gen_exp_synthesis():
                return self.llm_service.generate(
                    model_id=default_model,
                    prompt=exp_prompt,
                    system_prompt="You are an expert security orchestrator producing comprehensive executive experiment reports.",
                    json_format=False,
                    temperature=0.3,
                    timeout=180,
                )

            synthesis_resp = await loop.run_in_executor(None, _gen_exp_synthesis)
            clean_syn = re.sub(r"<think>.*?</think>", "", synthesis_resp.text, flags=re.DOTALL).strip()
            experiment_synthesis = clean_syn or synthesis_resp.text.strip()
        except Exception as syn_err:
            logger.warning(f"[{experiment_id}] Experiment LLM synthesis failed: {syn_err}")
            all_findings = []
            all_limitations = []
            agent_sections = []

            for a in agents_map.values():
                steps_cnt = len(a.history)
                succ_cnt = sum(1 for s in a.history if s.success)
                fail_cnt = steps_cnt - succ_cnt
                a_stat = a.status.value if hasattr(a.status, 'value') else str(a.status)

                # Determine objective status
                if a.status == AgentStatus.FAILED:
                    obj_status = "**FAILED** - Agent encountered an unrecoverable runtime error."
                elif a.iteration_limit_reached or a.status == AgentStatus.STOPPED_ITERATION_LIMIT:
                    obj_status = f"**PARTIALLY SUCCESSFUL** - Agent reached the iteration limit ({a.iteration_limit}) before concluding all tasks."
                elif a.status == AgentStatus.COMPLETED:
                    if succ_cnt > 0:
                        obj_status = "**SUCCESSFUL** - Agent fulfilled its assigned objective and concluded execution."
                    else:
                        obj_status = "**FAILED** - Agent finished without executing successful actions to fulfill the objective."
                else:
                    obj_status = f"**{a_stat.upper()}** - Agent finished with status '{a_stat}'."

                # Action summary
                tool_list = [f"`{s.action.tool}`" for s in a.history]
                tool_str = ", ".join(tool_list) if tool_list else "No tools executed"

                agent_sections.append(
                    f"#### {a.agent_id} ({a.vm_id})\n"
                    f"- **Assigned Objective**: {a.role}\n"
                    f"- **Actions Taken**: Executed {steps_cnt} steps ({succ_cnt} succeeded, {fail_cnt} failed). Tools used: {tool_str}.\n"
                    f"- **Objective Status & Verdict**: {obj_status}\n"
                    f"- **Summary & Findings**: {a.final_conclusion or 'Completed without conclusion text.'}"
                )

                sc = getattr(a, "structured_conclusion", None)
                if sc:
                    for f in sc.findings:
                        all_findings.append(f"- **[{a.agent_id}]**: {f}")
                    for err in sc.errors:
                        all_limitations.append(f"- **[{a.agent_id}]**: Tool error: {err}")
                elif a.final_conclusion:
                    all_findings.append(f"- **[{a.agent_id}]**: {a.final_conclusion}")

                if getattr(a, "iteration_limit_reached", False):
                    all_limitations.append(f"- **[{a.agent_id}]**: Stopped because iteration limit ({a.iteration_limit}) was reached.")
                if a.error_message:
                    all_limitations.append(f"- **[{a.agent_id}]**: Failure note: {a.error_message}")

            experiment_synthesis = (
                f"### Overall Experiment Summary\n"
                f"Multi-agent experiment '{exp.name}' concluded with {len(agents_map)} participating agents across assigned nodes. Final status: **{final_status.value.upper()}**.\n\n"
                f"### Key Findings\n" +
                ("\n".join(all_findings) if all_findings else "- No specific technical findings reported.") +
                f"\n\n### Per-Agent Observations\n" +
                "\n\n".join(agent_sections) +
                f"\n\n### Limitations & Security Observations\n" +
                ("\n".join(all_limitations) if all_limitations else "- All agent cycles executed within security parameters with no reported exceptions.")
            )

        # Update experiment conclusion in SQLite
        self.repository.update_experiment_conclusion(experiment_id, experiment_synthesis)

        # Broadcast experiment summary updated event
        self.broadcaster.publish(
            ExperimentEvent(
                experiment_id=experiment_id,
                event_type=ExperimentEventType.EXPERIMENT_SUMMARY_UPDATED,
                timestamp=datetime.now(timezone.utc).isoformat(),
                content=experiment_synthesis,
                conclusion=experiment_synthesis,
                status=final_status.value,
                data={"conclusion": experiment_synthesis},
            )
        )

        # Update experiment status in repository
        self.repository.update_experiment_status(
            experiment_id=experiment_id,
            status=final_status,
            completed_at=completed_at,
        )

        # Broadcast completion event
        self.broadcaster.publish(
            ExperimentEvent(
                experiment_id=experiment_id,
                event_type=event_type,
                timestamp=completed_at,
                content=msg,
                conclusion=experiment_synthesis,
                status=final_status.value,
                data={
                    "completed_at": completed_at,
                    "final_conclusion": experiment_synthesis,
                    "agents": {
                        a.agent_id: {
                            "status": a.status.value if hasattr(a.status, "value") else str(a.status),
                            "iterations": a.current_iteration,
                            "steps": len(a.history),
                            "conclusion": a.final_conclusion,
                        }
                        for a in agents_map.values()
                    },
                },
            )
        )

        # Automatic baseline snapshot recovery if auto_restore is enabled
        snap_to_restore = exp.baseline_snapshot
        if exp.auto_restore and snap_to_restore:
            logger.info(f"[{experiment_id}] Auto-restore enabled: restoring baseline snapshot '{snap_to_restore}'")
            self.broadcaster.publish(
                ExperimentEvent(
                    experiment_id=experiment_id,
                    event_type=ExperimentEventType.EXPERIMENT_RECOVERY_STARTED,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    content=f"Automatically restoring baseline snapshot '{snap_to_restore}' across assigned nodes.",
                    status="recovering",
                )
            )
            rec_start = time.time()
            rec_ok = True
            for a in agents_map.values():
                try:
                    self.vm_service.restore_snapshot(a.vm_id, snapshot_name=snap_to_restore)
                    self.audit_service.record(
                        event_type="recovery",
                        action="auto_restore_snapshot",
                        experiment_id=experiment_id,
                        vm_id=a.vm_id,
                        details={"snapshot_name": snap_to_restore},
                    )
                except Exception as rec_err:
                    rec_ok = False
                    logger.error(f"[{experiment_id}] Failed to restore snapshot on VM '{a.vm_id}': {rec_err}")

            rec_dur = round(time.time() - rec_start, 2)
            rec_status = "completed" if rec_ok else "failed"
            self.repository.update_experiment_recovery(experiment_id, rec_status, rec_dur)
            self.broadcaster.publish(
                ExperimentEvent(
                    experiment_id=experiment_id,
                    event_type=ExperimentEventType.EXPERIMENT_RECOVERY_COMPLETED if rec_ok else ExperimentEventType.EXPERIMENT_RECOVERY_FAILED,
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    content=f"Snapshot recovery {rec_status} in {rec_dur}s.",
                    status=rec_status,
                    data={"recovery_status": rec_status, "recovery_duration": rec_dur},
                )
            )

        # Compute factual experiment evaluation
        try:
            current_detail = self.get_experiment(experiment_id)
            scen_obj = None
            if current_detail.scenario_id:
                try:
                    scen_obj = self.scenario_service.get_scenario(current_detail.scenario_id)
                except Exception:
                    pass
            self.evaluation_service.evaluate_experiment(current_detail, scenario=scen_obj)
            self.audit_service.record(
                event_type="evaluation",
                action="evaluate_experiment",
                experiment_id=experiment_id,
                details={"status": final_status.value},
            )
        except Exception as eval_err:
            logger.error(f"[{experiment_id}] Failed to compute evaluation: {eval_err}")

        # Record completion in audit log
        self.audit_service.record(
            event_type="lifecycle",
            action="experiment_completed",
            experiment_id=experiment_id,
            details={"final_status": final_status.value, "completed_at": completed_at},
        )

        logger.info(f"[{experiment_id}] Final experiment status: {final_status.value}")
        self._active_tasks.pop(experiment_id, None)

    def stop_experiment(self, experiment_id: str) -> ExperimentOperationResponse:
        """Cleanly request all running agents in the experiment to halt execution."""
        if experiment_id not in self._active_agents:
            exp = self.repository.get_experiment(experiment_id)
            if not exp:
                raise ValueError(f"Experiment '{experiment_id}' not found.")
            return ExperimentOperationResponse(
                experiment_id=experiment_id,
                operation="stop",
                success=True,
                message=f"Experiment '{experiment_id}' is not currently running.",
                status=exp.status,
            )

        agents = self._active_agents[experiment_id]
        for a in agents.values():
            a.request_stop()

        logger.info(f"Stop signal sent to all agents in experiment '{experiment_id}'")
        self.repository.update_experiment_status(experiment_id, ExperimentStatus.STOPPED)

        self.audit_service.record(
            event_type="lifecycle",
            action="stop_experiment",
            experiment_id=experiment_id,
            actor="user",
        )

        self.broadcaster.publish(
            ExperimentEvent(
                experiment_id=experiment_id,
                event_type=ExperimentEventType.EXPERIMENT_STOPPED,
                timestamp=datetime.now(timezone.utc).isoformat(),
                content=f"Stop requested for experiment '{experiment_id}'.",
                status=ExperimentStatus.STOPPED.value,
            )
        )

        return ExperimentOperationResponse(
            experiment_id=experiment_id,
            operation="stop",
            success=True,
            message=f"Stop signal transmitted to {len(agents)} agents.",
            status=ExperimentStatus.STOPPED,
        )

    def kill_experiment(
        self, experiment_id: str, stop_vms: bool = False, force_halt_vms: bool = False
    ) -> ExperimentOperationResponse:
        """
        Emergency kill switch:
        - Halts all agent loops immediately
        - Cancels background coordinator and worker tasks
        - Optionally stops assigned VMs per security policy
        - Preserves all recorded events and audit data in SQLite
        """
        stop_vms = stop_vms or force_halt_vms

        if experiment_id in self._active_agents:
            agents = self._active_agents[experiment_id]
            for a in agents.values():
                a.request_stop()

        task = self._active_tasks.pop(experiment_id, None)
        if task and not task.done():
            task.cancel()

        self.repository.update_experiment_status(experiment_id, ExperimentStatus.STOPPED)

        if stop_vms:
            exp = self.repository.get_experiment(experiment_id)
            if exp:
                for a in exp.agents:
                    try:
                        self.vm_service.stop_vm(a.vm_id, force=True)
                        self.audit_service.record(
                            event_type="security",
                            action="emergency_vm_halt",
                            experiment_id=experiment_id,
                            vm_id=a.vm_id,
                        )
                    except Exception as vm_err:
                        logger.error(f"Failed to emergency halt VM '{a.vm_id}': {vm_err}")

        self.broadcaster.publish(
            ExperimentEvent(
                experiment_id=experiment_id,
                event_type=ExperimentEventType.EXPERIMENT_KILLED,
                timestamp=datetime.now(timezone.utc).isoformat(),
                content=f"Emergency kill switch triggered for experiment '{experiment_id}'. Execution terminated.",
                status=ExperimentStatus.STOPPED.value,
            )
        )

        self.audit_service.record(
            event_type="security",
            action="emergency_kill",
            experiment_id=experiment_id,
            actor="user",
            details={"stop_vms": stop_vms},
        )

        return ExperimentOperationResponse(
            experiment_id=experiment_id,
            operation="kill",
            success=True,
            message=f"Emergency kill switch activated. Experiment '{experiment_id}' halted.",
            status=ExperimentStatus.STOPPED,
        )

    def restore_experiment_baseline(
        self, experiment_id: str, verify_after: bool = True
    ) -> Dict[str, Any]:
        """Manually restore baseline snapshots on all assigned VMs for an experiment."""
        exp = self.get_experiment(experiment_id)
        snap_name = exp.baseline_snapshot or f"baseline-{experiment_id}"

        rec_start = time.time()
        results: Dict[str, str] = {}

        self.broadcaster.publish(
            ExperimentEvent(
                experiment_id=experiment_id,
                event_type=ExperimentEventType.EXPERIMENT_RECOVERY_STARTED,
                timestamp=datetime.now(timezone.utc).isoformat(),
                content=f"Manual baseline restore requested for snapshot '{snap_name}'.",
                status="recovering",
            )
        )

        for a in exp.agents:
            try:
                self.vm_service.restore_snapshot(a.vm_id, snapshot_name=snap_name)
                results[a.vm_id] = "success"
                self.audit_service.record(
                    event_type="recovery",
                    action="manual_restore_snapshot",
                    experiment_id=experiment_id,
                    vm_id=a.vm_id,
                    details={"snapshot_name": snap_name},
                )
            except Exception as e:
                results[a.vm_id] = f"error: {e}"
                logger.error(f"Failed to restore VM '{a.vm_id}' to '{snap_name}': {e}")

        dur = round(time.time() - rec_start, 2)
        all_ok = all(v == "success" for v in results.values())
        rec_status = "completed" if all_ok else "failed"
        self.repository.update_experiment_recovery(experiment_id, rec_status, dur)

        self.broadcaster.publish(
            ExperimentEvent(
                experiment_id=experiment_id,
                event_type=ExperimentEventType.EXPERIMENT_RECOVERY_COMPLETED if all_ok else ExperimentEventType.EXPERIMENT_RECOVERY_FAILED,
                timestamp=datetime.now(timezone.utc).isoformat(),
                content=f"Manual baseline restore {rec_status} in {dur}s.",
                status=rec_status,
                data={"recovery_status": rec_status, "recovery_duration": dur, "results": results},
            )
        )

        return {"success": all_ok, "status": rec_status, "duration": dur, "results": results}

    def get_reproducibility(self, experiment_id: str) -> Dict[str, Any]:
        """Fetch complete reproducible package for an experiment."""
        exp = self.get_experiment(experiment_id)
        events = self.broadcaster.repository.get_events(experiment_id, limit=500) if self.broadcaster.repository else []
        eval_data = self.evaluation_service.get_evaluation(experiment_id)
        return {
            "experiment_id": exp.id,
            "scenario_id": exp.scenario_id,
            "name": exp.name,
            "description": exp.description,
            "status": exp.status.value if hasattr(exp.status, "value") else str(exp.status),
            "created_at": exp.created_at,
            "completed_at": exp.completed_at,
            "baseline_snapshot": exp.baseline_snapshot,
            "auto_restore": exp.auto_restore,
            "recovery_status": exp.recovery_status,
            "recovery_duration": exp.recovery_duration,
            "agents": [
                {
                    "agent_id": a.agent_id,
                    "vm_id": a.vm_id,
                    "role": a.role,
                    "model_id": a.model_id,
                    "iteration_limit": a.iteration_limit,
                    "command_timeout": a.command_timeout,
                    "status": a.status,
                    "steps_count": len(a.history),
                }
                for a in exp.agents
            ],
            "evaluation": eval_data.model_dump() if eval_data else None,
            "events_count": len(events),
            "reproducibility_instructions": (
                f"To reproduce: Create experiment with scenario '{exp.scenario_id or 'custom'}' "
                f"using the {len(exp.agents)} agent configurations specified above."
            ),
        }

    def delete_experiment(self, experiment_id: str) -> ExperimentOperationResponse:
        """Delete experiment records, cascaded agents and events from SQLite."""
        if experiment_id in self._active_agents:
            self.stop_experiment(experiment_id)

        task = self._active_tasks.pop(experiment_id, None)
        if task and not task.done():
            task.cancel()

        self._active_agents.pop(experiment_id, None)

        deleted = self.repository.delete_experiment(experiment_id)
        if not deleted:
            raise ValueError(f"Experiment '{experiment_id}' not found.")

        self.audit_service.record(
            event_type="lifecycle",
            action="delete_experiment",
            experiment_id=experiment_id,
            actor="user",
        )

        return ExperimentOperationResponse(
            experiment_id=experiment_id,
            operation="delete",
            success=True,
            message=f"Experiment '{experiment_id}' deleted successfully.",
            status=ExperimentStatus.STOPPED,
        )
