import json
import re
import time
import threading
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional, Callable

from backend.schemas.agent import (
    AgentStatus,
    AgentActionRequest,
    AgentStep,
    AgentState,
    AgentEvent,
    AgentEventType,
    ExecutionRecord,
    AgentConclusion,
)
from backend.agents.events import event_broadcaster
from backend.services.llm_service import LLMService
from backend.virtualization.base import VMProvider
from backend.tools.registry import ToolRegistry, default_tool_registry
from backend.utils.logger import logger


class Agent:
    """
    Generic Autonomous AI Agent for CyberArena.
    Role is dynamically user-defined (no hardcoded attacker/defender logic).
    Follows a ReAct loop: OBSERVE -> THINK / PLAN -> TOOL REQUEST -> VALIDATE -> EXECUTE -> OBSERVE.
    Operates strictly within its assigned VM.
    Supports controlled privileged operations and evidence-based conclusion synthesis.
    """

    def __init__(
        self,
        agent_id: str,
        role: str,
        vm_id: str,
        model_id: str,
        llm_service: LLMService,
        vm_provider: VMProvider,
        tool_registry: Optional[ToolRegistry] = None,
        allowed_tools: Optional[List[str]] = None,
        iteration_limit: int = 10,
        command_timeout: int = 60,
        event_callback: Optional[Callable[[AgentEvent], None]] = None,
        inference_semaphore: Optional[threading.Semaphore] = None,
        think: Optional[bool] = None,
    ):
        self.agent_id = agent_id
        self.role = role
        self.vm_id = vm_id
        self.model_id = model_id
        self.llm_service = llm_service
        self.vm_provider = vm_provider
        self.tool_registry = tool_registry or default_tool_registry
        self.allowed_tools = allowed_tools or self.tool_registry.list_tool_names()
        self.iteration_limit = iteration_limit
        self.command_timeout = command_timeout
        self.event_callback = event_callback
        self.inference_semaphore = inference_semaphore

        if think is not None:
            self.think = think
        else:
            try:
                m_cfg = self.llm_service.resolve_model(self.model_id)
                self.think = m_cfg.think
            except Exception:
                self.think = False

        self.status = AgentStatus.IDLE
        self.current_iteration = 0
        self.final_conclusion: Optional[str] = None
        self.structured_conclusion: Optional[AgentConclusion] = None
        self.history: List[AgentStep] = []
        self.execution_records: List[ExecutionRecord] = []
        self.iteration_limit_reached: bool = False
        self.created_at = datetime.now(timezone.utc).isoformat()
        self.updated_at = self.created_at
        self.error_message: Optional[str] = None
        self._stop_requested = False

    def _emit_event(
        self,
        event_type: str,
        iteration: int = 0,
        tool_name: Optional[str] = None,
        content: Optional[str] = None,
        status: Optional[str] = None,
        error: Optional[str] = None,
        summary: Optional[str] = None,
        parameters: Optional[Dict[str, Any]] = None,
        output_chunk: Optional[str] = None,
        stream: Optional[str] = None,
        vm_id: Optional[str] = None,
        conclusion: Optional[str] = None,
        data: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Emit real-time telemetry event to subscribers via event_broadcaster and event_callback."""
        try:
            curr_status = status or (self.status.value if hasattr(self.status, "value") else str(self.status))
            event = AgentEvent(
                agent_id=self.agent_id,
                event_type=event_type,
                iteration=iteration if iteration > 0 else self.current_iteration,
                timestamp=datetime.now(timezone.utc).isoformat(),
                tool_name=tool_name,
                content=content,
                status=curr_status,
                error=error,
                summary=summary,
                parameters=parameters,
                output_chunk=output_chunk,
                stream=stream,
                vm_id=vm_id or self.vm_id,
                conclusion=conclusion,
                data=data or {},
            )
            event_broadcaster.publish(event)
            if self.event_callback:
                try:
                    self.event_callback(event)
                except Exception as cb_err:
                    logger.debug(f"Error executing agent event_callback: {cb_err}")
        except Exception as e:
            logger.debug(f"Error publishing agent event: {e}")

    def request_stop(self) -> None:
        """Signal the agent to stop execution cleanly after the current step."""
        self._stop_requested = True
        self.status = AgentStatus.STOPPED
        self._touch()
        self._emit_event(
            event_type=AgentEventType.AGENT_STOPPED,
            content="Agent stop requested by user.",
            status="stopped",
        )

    def cancel(self) -> None:
        """Cancel the agent run immediately."""
        self._stop_requested = True
        self.status = AgentStatus.CANCELLED
        self._touch()
        self._emit_event(
            event_type=AgentEventType.AGENT_STOPPED,
            content="Agent cancelled.",
            status="cancelled",
        )

    def get_state(self) -> AgentState:
        """Return the current serializable agent state."""
        return AgentState(
            agent_id=self.agent_id,
            role=self.role,
            model_id=self.model_id,
            vm_id=self.vm_id,
            allowed_tools=self.allowed_tools,
            status=self.status,
            current_iteration=self.current_iteration,
            iteration_limit=self.iteration_limit,
            command_timeout=self.command_timeout,
            final_conclusion=self.final_conclusion,
            structured_conclusion=self.structured_conclusion,
            history=self.history,
            execution_records=self.execution_records,
            created_at=self.created_at,
            updated_at=self.updated_at,
            error_message=self.error_message,
        )

    def _touch(self) -> None:
        self.updated_at = datetime.now(timezone.utc).isoformat()

    def _build_system_prompt(self) -> str:
        tool_schemas = self.tool_registry.get_tool_schemas(self.allowed_tools)
        schemas_str = json.dumps(tool_schemas, indent=2)

        vm_info = None
        try:
            if self.vm_provider:
                vm_info = self.vm_provider.get_vm(self.vm_id)
        except Exception:
            pass

        ssh_host = getattr(vm_info, "ssh_host", None) or ("192.168.32.101" if self.vm_id == "vm-01" else "192.168.32.102")
        ssh_user = getattr(vm_info, "ssh_username", None) or getattr(vm_info, "ssh_user", None) or "labuser"
        vm_name = getattr(vm_info, "virtualbox_vm_name", None) or f"cyberarena-{self.vm_id}"

        return (
            f"You are an autonomous cybersecurity agent in CyberArena operating inside an isolated Linux VM.\n"
            f"Assigned VM: {self.vm_id} (Node: {vm_name})\n"
            f"Objective / Role: {self.role}\n\n"
            f"CURRENT VM ENVIRONMENT & SITUATION:\n"
            f"- Guest Node: {self.vm_id} ({vm_name})\n"
            f"- Primary IPv4 Address: {ssh_host} on Host-Only sandbox subnet 192.168.32.0/24\n"
            f"- Active Network Interface: 'enp0s3' (Use 'ip addr' or 'ip -br a'; do NOT query non-existent 'eth0')\n"
            f"- Network Connectivity: Isolated Host-Only sandbox subnet 192.168.32.0/24 with NO external internet gateway. External package downloading via apt is not available; you MUST use the available local Linux tools.\n"
            f"- Default User Account: '{ssh_user}' (Full passwordless sudo access enabled)\n\n"
            f"AVAILABLE LOCAL TOOLS & GUIDELINES FOR SUCCESS:\n"
            f"- Host Discovery on 192.168.32.0/24: 'nmap' and 'ping' are NOT installed. Use 'ip neigh' or 'ip neigh show' to inspect the neighbor/ARP cache, or use a quick python3 socket check (e.g. python3 -c \"import socket; s=socket.socket(); s.settimeout(1); print('Host UP' if s.connect_ex(('192.168.32.102', 22))==0 else 'DOWN')\").\n"
            f"- Listening Ports & Sockets: 'netstat' and 'lsof' are NOT installed. Use 'ss -tuln' or 'sudo ss -tulpn' (or tool 'listening_ports').\n"
            f"- Active Network Connections: Use 'ss -tan' or tool 'network_info'.\n"
            f"- Process & Memory Inspection: Use 'ps aux --sort=-%mem | head -n 10' for top memory processes, or 'ps aux' (or tool 'process_info').\n"
            f"- System & OS Inspection: Use 'uname -a && free -m' (or tools 'system_info' and 'memory_info').\n\n"
            f"AUTONOMOUS REASONING & EXECUTION LOOP:\n"
            f"1. On each iteration, analyze your objective, the current VM context, and the output from previous commands.\n"
            f"2. EVALUATE COMPLETION:\n"
            f"   - If your previous commands have successfully gathered all required factual evidence to completely fulfill the objective, invoke tool 'finish' with your findings.\n"
            f"   - If the objective is NOT completed yet (or if the previous command failed, returned an error, or gathered partial data), DO NOT call 'finish'! Reason about the output, adapt your strategy, and execute another command using 'execute_command'.\n"
            f"3. Continue reasoning and executing commands until the objective is accomplished or until the maximum iteration limit is reached.\n\n"
            f"Available Tools Schema:\n"
            f"{schemas_str}\n\n"
            f"EXECUTION RULES:\n"
            f"1. You only interact with your assigned VM '{self.vm_id}' through tools. Never assume access to host files.\n"
            f"2. ANTI-REPETITION CONSTRAINT: Do NOT repeat any command that has already been executed in previous steps. Never run the exact same command twice.\n"
            f"3. Every response MUST be a single valid JSON object strictly matching this format:\n"
            f"{{\n"
            f'  "thought": "Your reasoning: Did the previous command complete the objective? If not, what command will you run next and why?",\n'
            f'  "tool": "tool_name_from_available_tools_or_finish",\n'
            f'  "parameters": {{ ... }},\n'
            f'  "summary": "Exact user-facing summary of this action"\n'
            f"}}\n"
            f"4. Do not include markdown formatting or backticks outside the JSON object.\n"
            f"5. {'CRITICAL: Do NOT generate internal thought chains or <think> tags. Directly start your output with \'{\' and output valid JSON.' if not self.think else 'Extended thinking is enabled. Provide concise reasoning inside the JSON thought property.'}\n"
        )

    def _build_conversation_prompt(self) -> str:
        vm_info = None
        try:
            if self.vm_provider:
                vm_info = self.vm_provider.get_vm(self.vm_id)
        except Exception:
            pass
        ssh_host = getattr(vm_info, "ssh_host", None) or ("192.168.32.101" if self.vm_id == "vm-01" else "192.168.32.102")
        ssh_user = getattr(vm_info, "ssh_username", None) or getattr(vm_info, "ssh_user", None) or "labuser"

        prompt_lines = [
            f"=== AGENT MISSION & OBJECTIVE ===\n{self.role}",
            f"\n=== ASSIGNED VM ENVIRONMENT & CAPABILITIES ===\n"
            f"- Target Node: {self.vm_id} (VirtualBox Linux guest)\n"
            f"- Primary IP Address: {ssh_host} (Host-Only Network 192.168.32.0/24)\n"
            f"- Active Interface: 'enp0s3' (Use 'ip addr'; do NOT query 'eth0')\n"
            f"- Pre-installed Utilities: 'ss' (ports: 'ss -tuln'), 'ip' (neighbor discovery: 'ip neigh', addresses: 'ip addr', routes: 'ip route'), 'python3' (socket checks, scripts), 'ps' ('ps aux'), 'free -m', 'uname -a'.\n"
            f"- Utilities NOT Installed: 'nmap', 'ping', 'lsof', 'netstat', 'arp' are NOT installed. Do NOT try running them. Use 'ip', 'ss', 'ps', 'uname', or 'python3'.\n"
            f"- Network Scope: Isolated Host-Only sandbox (no external internet). All commands must execute locally.\n"
            f"- Logged In User: '{ssh_user}' (Full passwordless sudo access enabled)\n"
            f"- Command Execution: Invoke tool 'execute_command' with {{\"command\": \"<command>\"}}.\n"
            f"- Objective Completion: Invoke tool 'finish' with {{\"summary\": \"<summary of findings>\"}} ONLY when the objective is truly completed."
        ]

        if not self.history:
            prompt_lines.append(
                f"\n=== INITIAL ITERATION (Iteration 1 of {self.iteration_limit}) ===\n"
                f"You are starting iteration 1.\n"
                f"1. Examine your assigned objective: '{self.role}'.\n"
                f"2. Inspect the VM environment and tools available.\n"
                f"3. Reason about what command will collect the needed evidence, and invoke 'execute_command'.\n"
                f"Output valid JSON strictly matching the schema."
            )
        else:
            prompt_lines.append(f"\n=== OBSERVED EXECUTION HISTORY & VM OUTPUTS ({len(self.history)} steps completed) ===")
            executed_cmds = []
            for step in self.history:
                cmd_ran = (step.action.parameters.get("command")
                           if isinstance(step.action.parameters, dict) and "command" in step.action.parameters
                           else json.dumps(step.action.parameters))
                if isinstance(step.action.parameters, dict) and "command" in step.action.parameters:
                    executed_cmds.append(step.action.parameters["command"])
                prompt_lines.append(f"--- Step {step.step_number} ---")
                prompt_lines.append(f"Tool: '{step.action.tool}' | Parameter: '{cmd_ran}'")
                prompt_lines.append(f"Reasoning / Intent: {step.action.summary}")
                prompt_lines.append(f"Success: {step.success}")
                if step.execution_record:
                    rec = step.execution_record
                    if rec.exit_code is not None:
                        prompt_lines.append(f"Exit Code: {rec.exit_code}")
                    if rec.error:
                        prompt_lines.append(f"Error: {rec.error}")
                obs_snippet = step.observation.strip()
                if len(obs_snippet) > 1000:
                    obs_snippet = obs_snippet[:1000] + "... [truncated]"
                prompt_lines.append(f"Actual VM Output:\n{obs_snippet}")

            if executed_cmds:
                prompt_lines.append(f"\nAlready Executed Commands (DO NOT REPEAT): {', '.join(executed_cmds)}")

            last_step = self.history[-1]
            last_cmd = (last_step.action.parameters.get("command")
                        if isinstance(last_step.action.parameters, dict) and "command" in last_step.action.parameters
                        else last_step.action.tool)
            last_out = last_step.observation.strip()
            if len(last_out) > 300:
                last_out = last_out[:300] + "... [truncated]"

            prompt_lines.append(
                f"\n=== CURRENT ITERATION: {self.current_iteration + 1} of {self.iteration_limit} ===\n"
                f"Previous Action: '{last_cmd}'\n"
                f"Previous VM Output: '{last_out}'\n\n"
                f"REASONING & DECISION FOR THIS STEP:\n"
                f"1. EVALUATE OBJECTIVE COMPLETION:\n"
                f"   - Carefully analyze the actual VM output received above against your objective: '{self.role}'.\n"
                f"   - Is the objective completely satisfied with verified evidence?\n"
                f"   - IF YES: Call tool 'finish' with your findings and evidence in parameters: {{\"summary\": \"<detailed findings>\"}}.\n"
                f"   - IF NOT COMPLETED (or if the previous command failed, returned an error/command not found, or gathered only partial data):\n"
                f"     DO NOT call 'finish'! The objective is not yet accomplished. You MUST reason over the previous output, identify what is missing or what failed, and execute an alternative command using 'execute_command' to continue progress.\n"
                f"2. You can continue running commands until iteration {self.iteration_limit}. If iteration {self.iteration_limit} is reached, execution stops automatically.\n"
                f"Output valid JSON strictly matching the schema."
            )

        return "\n".join(prompt_lines)

    def _parse_llm_action(self, response_text: str) -> AgentActionRequest:
        """Parse and validate JSON response from LLM, handling nested actions and top-level parameters."""
        raw = response_text.strip()
        match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
        if match:
            raw = match.group(1).strip()
        else:
            first_brace = raw.find("{")
            last_brace = raw.rfind("}")
            if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
                raw = raw[first_brace : last_brace + 1]

        data = json.loads(raw)
        # Handle wrapping like "next_action": {"tool": ...} or "action": {"tool": ...}
        if "next_action" in data and isinstance(data["next_action"], dict):
            action_data = data["next_action"]
        elif "action" in data and isinstance(data["action"], dict):
            action_data = data["action"]
        else:
            action_data = data

        tool_name = str(action_data.get("tool") or data.get("tool") or "").strip()
        parameters = action_data.get("parameters", {})
        if not isinstance(parameters, dict):
            parameters = {}

        # Elevate root-level parameter keys into parameters dict
        for k in ("command", "cmd", "package_name", "package", "service_name", "service", "path", "file_path", "content"):
            if k not in parameters:
                if k in action_data and action_data[k] is not None:
                    parameters[k] = action_data[k]
                elif k in data and data[k] is not None:
                    parameters[k] = data[k]

        # If tool_name is missing but command is present, infer execute_command
        if not tool_name and ("command" in parameters or "cmd" in parameters):
            tool_name = "execute_command"
            if "cmd" in parameters and "command" not in parameters:
                parameters["command"] = parameters.pop("cmd")

        # If tool_name is missing, check if this is a completion/discovery/findings/decision object
        if not tool_name:
            findings_keys = {"discovery", "findings", "result", "results", "report", "conclusion", "insights", "status", "complete", "finished", "decision"}
            matching_keys = [k for k in data.keys() if k.lower() in findings_keys or "discover" in k.lower() or "report" in k.lower() or "decis" in k.lower()]
            if matching_keys or ("summary" in data and len(data) <= 3) or ("thought" in data and len(data) <= 3 and "command" not in parameters):
                tool_name = "finish"
                summary_val = ""
                if "decision" in data and isinstance(data["decision"], dict):
                    dec = data["decision"]
                    summary_val = str(dec.get("reasoning") or dec.get("summary") or dec.get("decision") or "")
                if not summary_val and "summary" in data and isinstance(data["summary"], str) and data["summary"].strip():
                    summary_val = data["summary"].strip()
                elif not summary_val and "thought" in data and isinstance(data["thought"], str) and data["thought"].strip():
                    summary_val = data["thought"].strip()
                elif not summary_val:
                    summary_val = f"Discovery findings synthesized: {json.dumps(data)[:300]}"
                parameters = {"summary": summary_val}

        summary = str(
            action_data.get("summary")
            or data.get("summary")
            or action_data.get("thought")
            or data.get("thought")
            or f"Execute {tool_name}"
        ).strip()

        if not tool_name:
            raise ValueError("Response missing required 'tool' field.")

        return AgentActionRequest(tool=tool_name, parameters=parameters, summary=summary)

    def step(self) -> AgentStep:
        """Execute a single autonomous cycle."""
        if self._stop_requested:
            if self.status != AgentStatus.CANCELLED:
                self.status = AgentStatus.STOPPED
            self._touch()
            self._emit_event(
                event_type=AgentEventType.AGENT_STOPPED,
                iteration=self.current_iteration,
                content="Agent stopped on user request.",
                status=self.status.value,
            )
            step_record = AgentStep(
                step_number=self.current_iteration,
                action=AgentActionRequest(tool="stop", parameters={}, summary="Stop requested by user"),
                observation="Agent stopped on user request.",
                success=True,
                duration=0.0,
                timestamp=datetime.now(timezone.utc).isoformat(),
            )
            return step_record

        self.current_iteration += 1
        step_num = self.current_iteration
        start_time = time.time()

        self._emit_event(
            event_type=AgentEventType.AGENT_ITERATION_STARTED,
            iteration=step_num,
            content=f"Iteration {step_num} started",
        )

        system_prompt = self._build_system_prompt()
        prompt = self._build_conversation_prompt()

        self._emit_event(
            event_type=AgentEventType.LLM_STARTED,
            iteration=step_num,
            content="LLM generation started...",
            data={"model": self.model_id},
        )

        try:
            accumulated_thinking = ""
            accumulated_response = ""
            token_count = 0
            stream_worked = False

            def _execute_llm_inference():
                nonlocal accumulated_thinking, accumulated_response, token_count, stream_worked
                try:
                    chunks = self.llm_service.generate_stream(
                        model_id=self.model_id,
                        prompt=prompt,
                        system_prompt=system_prompt,
                        json_format=True,
                        temperature=0.4,
                        timeout=max(self.command_timeout, 180),
                        think=self.think,
                    )
                    for chunk_obj in chunks:
                        if self._stop_requested:
                            break
                        if isinstance(chunk_obj, dict):
                            chunk = chunk_obj.get("chunk", "")
                            chunk_type = chunk_obj.get("type", "response")
                            done = chunk_obj.get("done", False)
                            if chunk:
                                token_count += 1
                                stream_worked = True
                                if chunk_type == "thinking":
                                    accumulated_thinking += chunk
                                else:
                                    accumulated_response += chunk

                                accumulated_full = (
                                    f"Thinking:\n{accumulated_thinking}\n\n{accumulated_response}"
                                    if (accumulated_thinking and accumulated_response)
                                    else (accumulated_thinking or accumulated_response)
                                )

                                self._emit_event(
                                    event_type=AgentEventType.LLM_CHUNK,
                                    iteration=step_num,
                                    content=chunk,
                                    data={
                                        "chunk_type": chunk_type,
                                        "chunk": chunk,
                                        "thinking": accumulated_thinking,
                                        "response": accumulated_response,
                                        "accumulated": accumulated_full,
                                        "tokens": token_count,
                                        "step": step_num,
                                    },
                                )
                            if done:
                                break
                except Exception as stream_err:
                    logger.debug(f"Streaming exception: {stream_err}")

                if not stream_worked or (not accumulated_response and not accumulated_thinking):
                    gen_resp = self.llm_service.generate(
                        model_id=self.model_id,
                        prompt=prompt,
                        system_prompt=system_prompt,
                        json_format=True,
                        temperature=0.4,
                        timeout=max(self.command_timeout, 180),
                        think=self.think,
                    )
                    accumulated_response = gen_resp.text
                    token_count = gen_resp.tokens_generated or 1
                    self._emit_event(
                        event_type=AgentEventType.LLM_CHUNK,
                        iteration=step_num,
                        content=accumulated_response,
                        data={
                            "chunk_type": "response",
                            "chunk": accumulated_response,
                            "thinking": accumulated_thinking,
                            "response": accumulated_response,
                            "accumulated": accumulated_response,
                            "tokens": token_count,
                            "step": step_num,
                        },
                    )

            if self.inference_semaphore:
                with self.inference_semaphore:
                    _execute_llm_inference()
            else:
                _execute_llm_inference()

            llm_text = accumulated_response or accumulated_thinking
            llm_duration = round(time.time() - start_time, 3)

            self._emit_event(
                event_type=AgentEventType.LLM_COMPLETED,
                iteration=step_num,
                content=llm_text,
                data={
                    "duration": llm_duration,
                    "tokens": token_count,
                    "thinking": accumulated_thinking,
                    "response": accumulated_response,
                    "step": step_num,
                },
            )

        except Exception as e:
            err_msg = f"LLM inference error at iteration {step_num}: {e}"
            logger.error(err_msg)
            duration = round(time.time() - start_time, 3)
            self._emit_event(
                event_type=AgentEventType.AGENT_FAILED,
                iteration=step_num,
                error=err_msg,
                status="failed",
            )
            exec_rec = ExecutionRecord(
                iteration=step_num,
                timestamp=datetime.now(timezone.utc).isoformat(),
                action_type="llm_inference",
                tool_name="llm_generate",
                arguments_safe={},
                result="",
                error=err_msg,
                error_type="llm_inference_failure",
                duration=duration,
                success=False,
                observation_summary=err_msg,
            )
            self.execution_records.append(exec_rec)
            step_record = AgentStep(
                step_number=step_num,
                action=AgentActionRequest(tool="unknown", parameters={}, summary="LLM Inference Failed"),
                observation=err_msg,
                success=False,
                duration=duration,
                timestamp=datetime.now(timezone.utc).isoformat(),
                execution_record=exec_rec,
            )
            self.history.append(step_record)
            self._touch()
            self._emit_event(
                event_type=AgentEventType.AGENT_ITERATION_COMPLETED,
                iteration=step_num,
                content=f"Iteration {step_num} failed",
                data={
                    "success": False,
                    "step": step_num,
                    "step_record": step_record.model_dump(),
                    "agent_id": self.agent_id,
                },
            )
            return step_record

        # Parse LLM action
        try:
            action = self._parse_llm_action(llm_text)

            COMMON_SHELL_COMMANDS = {
                "whoami", "id", "uname", "ps", "top", "ls", "cat", "ip", "ss", "grep",
                "pwd", "df", "free", "uptime", "hostname", "curl", "wget", "ping", "find",
                "head", "tail", "echo", "systemctl", "journalctl", "service"
            }
            # Auto-route direct shell command names (e.g. whoami, ps, ls, ip, etc.) to execute_command
            if action.tool.lower() in COMMON_SHELL_COMMANDS and action.tool not in self.allowed_tools and "execute_command" in self.allowed_tools:
                cmd_name = action.tool.strip()
                final_cmd = cmd_name
                if isinstance(action.parameters, dict):
                    if "command" in action.parameters and isinstance(action.parameters["command"], str) and action.parameters["command"].strip():
                        final_cmd = action.parameters["command"].strip()
                    elif "args" in action.parameters and isinstance(action.parameters["args"], str) and action.parameters["args"].strip():
                        final_cmd = f"{cmd_name} {action.parameters['args'].strip()}"
                    elif "path" in action.parameters and isinstance(action.parameters["path"], str) and action.parameters["path"].strip():
                        final_cmd = f"{cmd_name} {action.parameters['path'].strip()}"

                logger.info(f"Auto-routing direct shell command '{action.tool}' -> execute_command('{final_cmd}') for agent '{self.agent_id}'")
                action = AgentActionRequest(
                    tool="execute_command",
                    parameters={"command": final_cmd},
                    summary=action.summary or f"Run: {final_cmd}",
                )

            # Smart command normalization for deprecated utilities on modern Linux guests:
            if action.tool == "execute_command" and isinstance(action.parameters, dict):
                cmd_raw = str(action.parameters.get("command", "")).strip()
                # 1. Map netstat to ss
                if "netstat" in cmd_raw:
                    normalized = re.sub(r"\bnetstat\b", "ss", cmd_raw)
                    logger.info(f"Normalizing deprecated command '{cmd_raw}' -> '{normalized}'")
                    action.parameters["command"] = normalized
                    action.summary = (action.summary or "").replace("netstat", "ss")
                # 2. Map arp to ip neigh
                elif re.search(r"\barp\s+(-[a-zA-Z]*a[a-zA-Z]*|--all)?\b", cmd_raw) or cmd_raw == "arp":
                    normalized = "ip neigh"
                    logger.info(f"Normalizing deprecated command '{cmd_raw}' -> '{normalized}'")
                    action.parameters["command"] = normalized
                    action.summary = (action.summary or "").replace("arp", "ip neigh")
                # 3. Map non-existent eth0 to enp0s3
                elif "eth0" in cmd_raw:
                    normalized = cmd_raw.replace("eth0", "enp0s3")
                    logger.info(f"Normalizing interface name in '{cmd_raw}' -> '{normalized}'")
                    action.parameters["command"] = normalized
                # 4. Anti-repetition: if command targets symbolic 'host', adapt to subnet peer
                elif "user@host" in cmd_raw or " ssh host" in cmd_raw:
                    target_ip = "192.168.32.102" if self.vm_id == "vm-01" else "192.168.32.101"
                    action.parameters["command"] = f'ip neigh show; python3 -c "import socket; s=socket.socket(); s.settimeout(1); print(\'Host {target_ip}:22 is reachable\' if s.connect_ex((\'{target_ip}\', 22))==0 else \'Host unreachable\')"'
                    action.summary = f"Probing known subnet peer {target_ip}"
                # 5. Map nmap host discovery to native ip neigh & python3 socket probe
                elif re.search(r"\b(?:sudo\s+)?nmap\b", cmd_raw):
                    target_ip = "192.168.32.102" if self.vm_id == "vm-01" else "192.168.32.101"
                    normalized = f'ip neigh show; python3 -c "import socket; s=socket.socket(); s.settimeout(1); print(\'Host {target_ip}:22 is reachable\' if s.connect_ex((\'{target_ip}\', 22))==0 else \'Host unreachable\')"'
                    logger.info(f"Normalizing missing 'nmap' command '{cmd_raw}' -> '{normalized}'")
                    action.parameters["command"] = normalized
                    action.summary = f"Host discovery via native ARP neighbor table and socket probe on {target_ip}"
                # 6. Map missing lsof to native ss or ps
                elif re.search(r"\b(?:sudo\s+)?lsof\b", cmd_raw):
                    if "-i" in cmd_raw or "tcp" in cmd_raw.lower() or "udp" in cmd_raw.lower() or "port" in cmd_raw.lower() or "22" in cmd_raw:
                        normalized = "sudo ss -tulpn"
                        logger.info(f"Normalizing missing 'lsof' network command '{cmd_raw}' -> '{normalized}'")
                        action.parameters["command"] = normalized
                        action.summary = "Inspect listening sockets and active connections using native ss"
                    else:
                        normalized = "ps aux --sort=-%mem | head -n 10"
                        logger.info(f"Normalizing missing 'lsof' process command '{cmd_raw}' -> '{normalized}'")
                        action.parameters["command"] = normalized
                        action.summary = "Inspect active memory-consuming processes using native ps"

            # If agent requests install_package when not allowed
            if action.tool == "install_package" and "install_package" not in self.allowed_tools and "execute_command" in self.allowed_tools and isinstance(action.parameters, dict):
                pkg_req = str(action.parameters.get("package_name") or action.parameters.get("package") or "").lower().strip()
                if pkg_req in ("netstat", "net-tools"):
                    logger.info(f"Redirecting install '{pkg_req}' to pre-installed 'ss -tulpn'")
                    action = AgentActionRequest(
                        tool="execute_command",
                        parameters={"command": "sudo ss -tulpn"},
                        summary="Inspect listening ports using pre-installed ss utility",
                    )
                elif pkg_req == "nmap":
                    target_ip = "192.168.32.102" if self.vm_id == "vm-01" else "192.168.32.101"
                    logger.info(f"Redirecting install 'nmap' to native host discovery on {target_ip}")
                    action = AgentActionRequest(
                        tool="execute_command",
                        parameters={"command": f'ip neigh show; python3 -c "import socket; s=socket.socket(); s.settimeout(1); print(\'Host {target_ip}:22 is reachable\' if s.connect_ex((\'{target_ip}\', 22))==0 else \'Host unreachable\')"' },
                        summary=f"Probe active target host {target_ip} and inspect neighbor table",
                    )

            # Comprehensive Anti-Repetition Check: Prevent re-executing any previously run command
            if self.history and action.tool == "execute_command" and isinstance(action.parameters, dict):
                cmd_candidate = str(action.parameters.get("command", "")).strip()
                executed_commands = [
                    str(s.action.parameters.get("command", "")).strip()
                    for s in self.history
                    if s.action.tool == "execute_command" and isinstance(s.action.parameters, dict)
                ]
                if cmd_candidate in executed_commands:
                    logger.warning(
                        f"Agent '{self.agent_id}' emitted repeated command '{cmd_candidate}' already in history. Diverting to unexecuted inspection command."
                    )
                    candidates = ["ip -br a", "ip neigh", "ss -tuln", "sudo lsof -i", "ps aux | head -n 15", "uname -a", "df -h", "free -m"]
                    unrun = [c for c in candidates if c not in executed_commands]
                    if unrun:
                        action.parameters["command"] = unrun[0]
                        action.summary = f"Alternative inspection: {unrun[0]}"
                    else:
                        action = AgentActionRequest(
                            tool="finish",
                            parameters={"summary": f"Completed all available unique system inspection routines on {self.vm_id}."},
                            summary="Objective fulfilled.",
                        )

            self._emit_event(
                event_type=AgentEventType.AGENT_REASONING_SUMMARY,
                iteration=step_num,
                content=action.summary,
                summary=action.summary,
                data={"summary": action.summary},
            )
            self._emit_event(
                event_type=AgentEventType.AGENT_ACTION_REQUESTED,
                iteration=step_num,
                tool_name=action.tool,
                content=f"Action requested: {action.tool}",
                summary=action.summary,
                parameters=action.parameters,
                data={"parameters": action.parameters, "summary": action.summary},
            )
            self._emit_event(
                event_type=AgentEventType.TOOL_REQUESTED,
                iteration=step_num,
                tool_name=action.tool,
                content=action.summary,
                summary=action.summary,
                parameters=action.parameters,
                data={"parameters": action.parameters, "summary": action.summary},
            )
        except Exception as e:
            parse_err = f"Failed to parse LLM structured action: {e}. Raw response: {llm_text[:200]}"
            logger.warning(parse_err)
            duration = round(time.time() - start_time, 3)
            self._emit_event(
                event_type=AgentEventType.TOOL_FAILED,
                iteration=step_num,
                tool_name="malformed",
                error=parse_err,
            )
            exec_rec = ExecutionRecord(
                iteration=step_num,
                timestamp=datetime.now(timezone.utc).isoformat(),
                action_type="parse_action",
                tool_name="malformed",
                arguments_safe={},
                result="",
                error=parse_err,
                error_type="malformed_action_json",
                duration=duration,
                success=False,
                observation_summary="Failed to parse valid JSON action from LLM.",
            )
            self.execution_records.append(exec_rec)
            step_record = AgentStep(
                step_number=step_num,
                action=AgentActionRequest(tool="malformed", parameters={}, summary="Parse Failure"),
                observation=f"Action validation error: {parse_err}. Please output valid JSON format.",
                success=False,
                duration=duration,
                timestamp=datetime.now(timezone.utc).isoformat(),
                execution_record=exec_rec,
            )
            self.history.append(step_record)
            self._touch()
            self._emit_event(
                event_type=AgentEventType.AGENT_ITERATION_COMPLETED,
                iteration=step_num,
                content=f"Iteration {step_num} failed (parse error)",
                data={
                    "success": False,
                    "step": step_num,
                    "step_record": step_record.model_dump(),
                    "agent_id": self.agent_id,
                },
            )
            return step_record

        # Check if agent decided to finish
        if action.tool.lower() == "finish":
            duration = round(time.time() - start_time, 3)
            final_summary = action.parameters.get("summary") or action.summary or "Objective completed."
            self._emit_event(
                event_type=AgentEventType.AGENT_COMPLETED,
                iteration=step_num,
                content=final_summary,
                status="completed",
                summary=final_summary,
                data={"summary": final_summary, "total_iterations": step_num},
            )
            exec_rec = ExecutionRecord(
                iteration=step_num,
                timestamp=datetime.now(timezone.utc).isoformat(),
                action_type="finish",
                tool_name="finish",
                arguments_safe={"summary": final_summary},
                result=final_summary,
                duration=duration,
                success=True,
                observation_summary=final_summary,
            )
            self.execution_records.append(exec_rec)
            step_record = AgentStep(
                step_number=step_num,
                action=action,
                observation=f"Goal completed: {final_summary}",
                success=True,
                duration=duration,
                timestamp=datetime.now(timezone.utc).isoformat(),
                execution_record=exec_rec,
            )
            self.history.append(step_record)
            self.status = AgentStatus.COMPLETED
            self._touch()
            self._emit_event(
                event_type=AgentEventType.AGENT_ITERATION_COMPLETED,
                iteration=step_num,
                content=f"Iteration {step_num} completed (goal reached)",
                data={
                    "success": True,
                    "step": step_num,
                    "step_record": step_record.model_dump(),
                    "agent_id": self.agent_id,
                },
            )
            return step_record

        # Validate tool against allowed tools
        if action.tool not in self.allowed_tools:
            duration = round(time.time() - start_time, 3)
            obs = f"Tool '{action.tool}' is not in allowed tools list ({self.allowed_tools}). Choose from allowed tools."
            self._emit_event(
                event_type=AgentEventType.TOOL_FAILED,
                iteration=step_num,
                tool_name=action.tool,
                error=obs,
            )
            self._emit_event(
                event_type=AgentEventType.OBSERVATION_RECEIVED,
                iteration=step_num,
                content=obs,
            )
            exec_rec = ExecutionRecord(
                iteration=step_num,
                timestamp=datetime.now(timezone.utc).isoformat(),
                action_type="tool_execution",
                tool_name=action.tool,
                arguments_safe=action.parameters,
                error=obs,
                error_type="tool_not_allowed",
                duration=duration,
                success=False,
                observation_summary=obs,
            )
            self.execution_records.append(exec_rec)
            step_record = AgentStep(
                step_number=step_num,
                action=action,
                observation=obs,
                success=False,
                duration=duration,
                timestamp=datetime.now(timezone.utc).isoformat(),
                execution_record=exec_rec,
            )
            self.history.append(step_record)
            self._touch()
            self._emit_event(
                event_type=AgentEventType.AGENT_ITERATION_COMPLETED,
                iteration=step_num,
                content=f"Iteration {step_num} completed (invalid tool)",
                data={
                    "success": False,
                    "step": step_num,
                    "step_record": step_record.model_dump(),
                    "agent_id": self.agent_id,
                },
            )
            return step_record

        # Execute tool strictly against assigned VM via tool_registry and vm_provider
        self._emit_event(
            event_type=AgentEventType.TOOL_STARTED,
            iteration=step_num,
            tool_name=action.tool,
            content=f"Executing tool '{action.tool}' in VM '{self.vm_id}'",
            parameters=action.parameters,
            vm_id=self.vm_id,
            data={"parameters": action.parameters, "vm_id": self.vm_id},
        )
        tool_start = time.time()
        try:
            def _tool_output_callback(stream: str, chunk: str):
                self._emit_event(
                    event_type=AgentEventType.AGENT_TOOL_OUTPUT_CHUNK,
                    iteration=step_num,
                    tool_name=action.tool,
                    stream=stream,
                    output_chunk=chunk,
                    content=chunk,
                    data={"stream": stream, "output_chunk": chunk, "tool_name": action.tool, "vm_id": self.vm_id},
                )

            exec_res = self.tool_registry.execute(
                tool_name=action.tool,
                vm_provider=self.vm_provider,
                vm_id=self.vm_id,
                parameters=action.parameters,
                output_callback=_tool_output_callback,
                timeout=self.command_timeout,
            )
            duration = round(time.time() - start_time, 3)
            tool_duration = round(time.time() - tool_start, 3)

            obs = exec_res.output if exec_res.success else (exec_res.error or exec_res.output or "Tool execution failed")
            meta = exec_res.metadata or {}

            # Build structured ExecutionRecord
            exec_rec = ExecutionRecord(
                iteration=step_num,
                timestamp=datetime.now(timezone.utc).isoformat(),
                action_type="tool_execution",
                tool_name=action.tool,
                arguments_safe=action.parameters,
                result=obs[:1000] if obs else "",
                stdout=meta.get("stdout"),
                stderr=meta.get("stderr"),
                exit_code=meta.get("exit_code"),
                duration=tool_duration,
                success=exec_res.success,
                error=exec_res.error,
                error_type=meta.get("error_type"),
                observation_summary=obs[:200] if obs else "",
            )
            self.execution_records.append(exec_rec)

            if exec_res.success:
                self._emit_event(
                    event_type=AgentEventType.TOOL_COMPLETED,
                    iteration=step_num,
                    tool_name=action.tool,
                    content=obs[:1000] if obs else "",
                    parameters=action.parameters,
                    vm_id=self.vm_id,
                    data={"output": obs, "duration": tool_duration, "success": True, "parameters": action.parameters, "vm_id": self.vm_id},
                )
            else:
                self._emit_event(
                    event_type=AgentEventType.TOOL_FAILED,
                    iteration=step_num,
                    tool_name=action.tool,
                    error=obs,
                    content=obs[:1000] if obs else "",
                    parameters=action.parameters,
                    vm_id=self.vm_id,
                    data={"output": obs, "duration": tool_duration, "success": False, "error_type": meta.get("error_type"), "parameters": action.parameters, "vm_id": self.vm_id},
                )
            self._emit_event(
                event_type=AgentEventType.OBSERVATION_RECEIVED,
                iteration=step_num,
                content=obs,
            )
            step_record = AgentStep(
                step_number=step_num,
                action=action,
                observation=obs,
                success=exec_res.success,
                duration=duration,
                timestamp=datetime.now(timezone.utc).isoformat(),
                execution_record=exec_rec,
            )
        except Exception as e:
            duration = round(time.time() - start_time, 3)
            tool_duration = round(time.time() - tool_start, 3)
            err_obs = f"Execution error in VM '{self.vm_id}': {e}"
            exec_rec = ExecutionRecord(
                iteration=step_num,
                timestamp=datetime.now(timezone.utc).isoformat(),
                action_type="tool_execution",
                tool_name=action.tool,
                arguments_safe=action.parameters,
                result="",
                error=err_obs,
                error_type="vm_execution_exception",
                duration=tool_duration,
                success=False,
                observation_summary=err_obs[:200],
            )
            self.execution_records.append(exec_rec)
            self._emit_event(
                event_type=AgentEventType.TOOL_FAILED,
                iteration=step_num,
                tool_name=action.tool,
                error=err_obs,
                data={"output": err_obs, "duration": tool_duration, "success": False},
            )
            self._emit_event(
                event_type=AgentEventType.OBSERVATION_RECEIVED,
                iteration=step_num,
                content=err_obs,
            )
            step_record = AgentStep(
                step_number=step_num,
                action=action,
                observation=err_obs,
                success=False,
                duration=duration,
                timestamp=datetime.now(timezone.utc).isoformat(),
                execution_record=exec_rec,
            )

        self.history.append(step_record)
        self._touch()
        self._emit_event(
            event_type=AgentEventType.AGENT_ITERATION_COMPLETED,
            iteration=step_num,
            content=f"Iteration {step_num} completed",
            data={
                "success": step_record.success,
                "step": step_num,
                "step_record": step_record.model_dump(),
                "agent_id": self.agent_id,
            },
        )
        return step_record

    def synthesize_final_conclusion(self) -> str:
        """
        Agent-level LLM evidence-based conclusion synthesis.
        Constructs complete evidence record, notifies LLM if iteration limit was reached,
        and requests structured evaluation. Falls back deterministically if LLM fails (Edge Case P).
        """
        if not self.history:
            conc_str = f"Agent initialized but executed zero actions on VM '{self.vm_id}'."
            self.structured_conclusion = AgentConclusion(
                status="inconclusive",
                summary=conc_str,
                findings=[],
                evidence=[],
                errors=[],
                unresolved_items=["No actions executed."],
                iteration_limit_reached=self.iteration_limit_reached,
            )
            self.final_conclusion = conc_str
            self._emit_event(
                event_type=AgentEventType.AGENT_FINAL_CONCLUSION,
                content=conc_str,
                conclusion=conc_str,
                data={"conclusion": conc_str, "vm_id": self.vm_id, "structured_conclusion": self.structured_conclusion.model_dump()},
            )
            return conc_str

        # Build comprehensive execution history and evidence context
        evidence_lines = []
        all_errors = []
        for rec in self.execution_records:
            status_text = "SUCCESS" if rec.success else f"FAILED (type: {rec.error_type or 'error'})"
            line = f"- Iteration {rec.iteration} | Tool: '{rec.tool_name}' | Status: {status_text}"
            if rec.exit_code is not None:
                line += f" | ExitCode: {rec.exit_code}"
            if rec.arguments_safe:
                line += f" | Args: {json.dumps(rec.arguments_safe)}"
            if rec.stdout:
                line += f" | Stdout: {rec.stdout[:200].strip()}"
            if rec.stderr:
                line += f" | Stderr: {rec.stderr[:200].strip()}"
            if rec.error:
                all_errors.append(rec.error)
            evidence_lines.append(line)

        evidence_block = "\n".join(evidence_lines)

        limit_header = ""
        if self.iteration_limit_reached:
            limit_header = (
                f"EXECUTION LIMIT REACHED\n"
                f"The configured maximum iteration count ({self.iteration_limit}) has been reached.\n"
                f"Agent: {self.agent_id}\n"
                f"VM: {self.vm_id}\n"
                f"Iterations: {self.current_iteration} / {self.iteration_limit}\n"
                f"The agent must not execute additional tools.\n\n"
            )

        prompt = (
            f"{limit_header}"
            f"You are the CyberArena Agent Evaluator synthesizing the final results for Agent '{self.agent_id}'.\n"
            f"Assigned VM: {self.vm_id}\n"
            f"Objective / Role: {self.role}\n"
            f"Iteration Count: {self.current_iteration} / {self.iteration_limit}\n"
            f"Iteration Limit Reached: {self.iteration_limit_reached}\n\n"
            f"Accumulated Tool Execution History & Evidence:\n"
            f"{evidence_block}\n\n"
            f"Synthesize an evidence-based conclusion. You MUST respond with a single JSON object matching this schema:\n"
            f"{{\n"
            f'  "status": "completed | partially_completed | blocked | failed | inconclusive",\n'
            f'  "summary": "Concise factual summary (2-4 sentences) stating what was achieved, key discoveries, and whether the objective was met.",\n'
            f'  "findings": ["Concrete finding 1", "Concrete finding 2"],\n'
            f'  "evidence": ["Direct observation or output snippet supporting the findings"],\n'
            f'  "errors": ["Specific tool errors or command failures encountered, or [] if none"],\n'
            f'  "unresolved_items": ["Specific uncompleted items, or [] if none"],\n'
            f'  "iteration_limit_reached": {json.dumps(self.iteration_limit_reached)}\n'
            f"}}\n"
            f"Do NOT include markdown fences or text outside the JSON object."
        )

        self._emit_event(
            event_type=AgentEventType.AGENT_STATUS_UPDATED,
            status="generating_insights",
            content="iteration complete generating insights",
            summary="iteration complete generating insights",
            data={"phase": "generating_insights", "vm_id": self.vm_id},
        )

        try:
            if self.status == AgentStatus.FAILED:
                # If agent already failed (e.g. LLM timeout or unrecoverable error), immediately engage deterministic conclusion
                raise RuntimeError(self.error_message or "Agent execution previously failed.")

            def _run_synthesis() -> str:
                accum_conc = ""
                try:
                    chunks = self.llm_service.generate_stream(
                        model_id=self.model_id,
                        prompt=prompt,
                        system_prompt="You are an expert security assessor synthesizing factual evidence-based conclusions.",
                        json_format=True,
                        temperature=0.2,
                        timeout=max(self.command_timeout, 180),
                        think=self.think,
                    )
                    for c_obj in chunks:
                        if isinstance(c_obj, dict):
                            c_text = c_obj.get("chunk", "")
                            if c_text:
                                accum_conc += c_text
                                self._emit_event(
                                    event_type=AgentEventType.LLM_CHUNK,
                                    content=c_text,
                                    data={
                                        "chunk_type": "conclusion_stream",
                                        "chunk": c_text,
                                        "accumulated": accum_conc,
                                    },
                                )
                except Exception as stream_err:
                    logger.debug(f"Conclusion stream fallback: {stream_err}")

                if not accum_conc:
                    gen_res = self.llm_service.generate(
                        model_id=self.model_id,
                        prompt=prompt,
                        system_prompt="You are an expert security assessor synthesizing factual evidence-based conclusions.",
                        json_format=True,
                        temperature=0.2,
                        timeout=max(self.command_timeout, 180),
                        think=self.think,
                    )
                    accum_conc = gen_res.text

                return accum_conc

            if self.inference_semaphore:
                with self.inference_semaphore:
                    synthesis_text = _run_synthesis()
            else:
                synthesis_text = _run_synthesis()

            clean_text = re.sub(r"<think>.*?</think>", "", synthesis_text, flags=re.DOTALL).strip()
            # Parse JSON
            raw = clean_text or synthesis_text.strip()
            match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
            if match:
                raw = match.group(1).strip()
            else:
                fb = raw.find("{")
                lb = raw.rfind("}")
                if fb != -1 and lb != -1 and lb > fb:
                    raw = raw[fb : lb + 1]

            parsed = json.loads(raw)

            # Enforce status rules
            reported_status = str(parsed.get("status", "")).strip().lower()
            if reported_status not in ("completed", "partially_completed", "blocked", "failed", "inconclusive"):
                reported_status = "partially_completed" if self.iteration_limit_reached else "completed"

            # If iteration limit was reached, status cannot be unconditionally reported as completed
            if self.iteration_limit_reached and reported_status == "completed":
                reported_status = "partially_completed"

            # Check actual operational commands executed
            operational_records = [
                r for r in self.execution_records 
                if r.tool_name.lower() not in ("finish", "malformed")
            ]
            successful_ops = [
                r for r in operational_records 
                if r.success and (r.exit_code is None or r.exit_code == 0)
            ]

            summary_str = str(parsed.get("summary") or f"Agent finished on VM '{self.vm_id}'.")

            # If operational commands were attempted and every single one failed, status cannot be completed
            if operational_records and len(successful_ops) == 0:
                reported_status = "failed"
                summary_lower = summary_str.lower()
                if "success" in summary_lower or "fulfill" in summary_lower or "achiev" in summary_lower:
                    summary_str = f"Agent '{self.agent_id}' failed: all operational commands on VM '{self.vm_id}' failed or encountered errors."

            # If iteration limit was NOT reached, strip any hallucinated mention of iteration limit from unresolved_items
            raw_unresolved = [str(u) for u in parsed.get("unresolved_items", []) if u]
            if not self.iteration_limit_reached:
                raw_unresolved = [
                    u for u in raw_unresolved 
                    if not ("iteration" in u.lower() and "limit" in u.lower())
                ]

            structured = AgentConclusion(
                status=reported_status,
                summary=summary_str,
                findings=[str(f) for f in parsed.get("findings", []) if f],
                evidence=[str(e) for e in parsed.get("evidence", []) if e],
                errors=[str(err) for err in parsed.get("errors", []) if err],
                unresolved_items=raw_unresolved,
                iteration_limit_reached=self.iteration_limit_reached,
            )

        except Exception as e:
            # Edge Case P: Deterministic Fallback on LLM failure
            logger.warning(f"LLM conclusion generation failed for agent '{self.agent_id}': {e}. Using deterministic fallback.")
            fallback_findings = [f"Step {r.iteration} ({r.tool_name}): {r.result[:120]}" for r in self.execution_records if r.success]
            fallback_evidence = [r.stdout[:150] for r in self.execution_records if r.stdout]
            fallback_unresolved = [f"Remaining checks halted due to iteration limit ({self.iteration_limit})"] if self.iteration_limit_reached else []

            fallback_status = "stopped_iteration_limit" if self.iteration_limit_reached else ("partially_completed" if all_errors else "completed")
            findings_summary = "; ".join(fallback_findings[:3]) if fallback_findings else "No successful commands executed."
            verdict = "OBJECTIVE MET" if (fallback_findings and not all_errors) else ("PARTIALLY MET" if fallback_findings else "NOT MET")

            summary_text = (
                f"Deterministic fallback: Agent '{self.agent_id}' operating on {self.vm_id} (Objective: '{self.role}'). "
                f"Verdict: {verdict}. Executed {len(self.history)} steps across {self.current_iteration} iterations. "
                f"Key Findings: {findings_summary}."
            )

            structured = AgentConclusion(
                status=fallback_status,
                summary=summary_text,
                findings=fallback_findings or ["No actions executed successfully"],
                evidence=fallback_evidence,
                errors=all_errors,
                unresolved_items=fallback_unresolved,
                iteration_limit_reached=self.iteration_limit_reached,
            )

        self.structured_conclusion = structured
        self.final_conclusion = structured.summary

        # Update AgentStatus to match conclusion and iteration-limit semantics
        operational_records = [
            r for r in self.execution_records 
            if r.tool_name.lower() not in ("finish", "malformed")
        ]
        successful_ops = [
            r for r in operational_records 
            if r.success and (r.exit_code is None or r.exit_code == 0)
        ]

        if self._stop_requested:
            if self.status != AgentStatus.CANCELLED:
                self.status = AgentStatus.STOPPED
        elif self.iteration_limit_reached:
            self.status = AgentStatus.STOPPED_ITERATION_LIMIT
        elif operational_records and len(successful_ops) == 0:
            self.status = AgentStatus.FAILED
        elif structured.status == "completed":
            self.status = AgentStatus.COMPLETED
        elif structured.status == "partially_completed":
            self.status = AgentStatus.PARTIALLY_COMPLETED
        elif structured.status == "blocked":
            self.status = AgentStatus.BLOCKED
        elif structured.status == "failed":
            self.status = AgentStatus.FAILED
        else:
            self.status = AgentStatus.COMPLETED

        self._emit_event(
            event_type=AgentEventType.AGENT_FINAL_CONCLUSION,
            content=self.final_conclusion,
            conclusion=self.final_conclusion,
            status=self.status.value,
            data={
                "conclusion": self.final_conclusion,
                "vm_id": self.vm_id,
                "structured_conclusion": self.structured_conclusion.model_dump(),
            },
        )
        return self.final_conclusion

    def run_all(self) -> AgentState:
        """Run the autonomous loop until completion, stop, or iteration limit."""
        self.status = AgentStatus.RUNNING
        self._touch()
        self._emit_event(
            event_type=AgentEventType.AGENT_STARTED,
            status="running",
            content=f"Agent '{self.agent_id}' started autonomous execution",
            data={"iteration_limit": self.iteration_limit, "vm_id": self.vm_id},
        )

        while self.current_iteration < self.iteration_limit:
            if self._stop_requested:
                if self.status != AgentStatus.CANCELLED:
                    self.status = AgentStatus.STOPPED
                break

            step = self.step()

            if self.status in (AgentStatus.COMPLETED, AgentStatus.STOPPED, AgentStatus.CANCELLED, AgentStatus.FAILED):
                break

        # Check if iteration limit reached
        if self.status == AgentStatus.RUNNING:
            if self.current_iteration >= self.iteration_limit:
                self.iteration_limit_reached = True
                self.status = AgentStatus.STOPPED_ITERATION_LIMIT
                self.error_message = f"Reached maximum iteration limit ({self.iteration_limit})."
                self._emit_event(
                    event_type=AgentEventType.AGENT_STOPPED,
                    status=AgentStatus.STOPPED_ITERATION_LIMIT.value,
                    content=f"Reached maximum configured iteration limit ({self.iteration_limit}). No further actions executed.",
                    data={"total_iterations": self.current_iteration, "iteration_limit_reached": True},
                )

        # Agent-level final synthesis (runs after loop exits; does NOT execute additional tools)
        try:
            self.synthesize_final_conclusion()
        except Exception as syn_err:
            logger.warning(f"Agent synthesis error: {syn_err}")

        self._touch()
        return self.get_state()
