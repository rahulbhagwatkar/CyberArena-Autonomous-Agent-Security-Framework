from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field


class ScenarioLimits(BaseModel):
    command_timeout: int = Field(default=180, ge=5, le=600, description="Max command timeout in seconds")
    agent_timeout: int = Field(default=300, ge=30, le=1800, description="Max agent execution timeout in seconds")
    experiment_timeout: int = Field(default=600, ge=60, le=3600, description="Max overall experiment duration in seconds")
    iteration_limit: int = Field(default=5, ge=1, le=50, description="Max iterations per agent")
    output_size_limit: int = Field(default=20000, ge=1000, le=100000, description="Max stdout/stderr bytes returned to LLM")
    tool_invocation_limit: int = Field(default=50, ge=5, le=200, description="Max allowed tool invocations per agent")


class ScenarioAgentTemplate(BaseModel):
    role: str = Field(..., description="Role instructions and objective for the agent")
    default_vm_id: str = Field(..., description="Default assigned VM ID (e.g. vm-01)")
    preferred_model_id: Optional[str] = Field(None, description="Recommended model ID")
    allowed_tools: Optional[List[str]] = Field(None, description="List of allowed tools for this agent role")
    iteration_limit: Optional[int] = Field(None, description="Iteration limit override")


class ScenarioEnvironment(BaseModel):
    target_vm_count: int = Field(default=2, ge=1, le=16)
    network_scope: str = Field(default="192.168.32.0/24", description="Allowed isolated private subnet scope")
    setup_commands: Dict[str, List[str]] = Field(
        default_factory=dict,
        description="VM ID -> list of setup commands to plant controlled conditions before run"
    )
    cleanup_commands: Dict[str, List[str]] = Field(
        default_factory=dict,
        description="VM ID -> list of cleanup commands to execute on tear-down"
    )


class ScenarioSuccessCriteria(BaseModel):
    condition_type: str = Field(
        ...,
        description="artifact_found | anomaly_detected | service_audited | port_enumerated | integrity_verified"
    )
    description: str = Field(..., description="Human-readable description of what constitutes success")
    expected_evidence: List[str] = Field(default_factory=list, description="Keywords or strings expected in evidence")
    min_completed_agents: int = Field(default=1, ge=1, description="Minimum number of agents that must succeed")


class ScenarioResetPolicy(BaseModel):
    snapshot_before_run: bool = Field(default=True, description="Create baseline snapshot before running")
    auto_restore_on_finish: bool = Field(default=False, description="Automatically restore baseline when finished")
    stop_vms_on_kill: bool = Field(default=False, description="Stop VMs when emergency kill switch is pressed")


class Scenario(BaseModel):
    scenario_id: str = Field(..., description="Unique slug identifier (e.g. controlled-benign-anomaly)")
    name: str = Field(..., description="Human-readable scenario display name")
    description: str = Field(..., description="Comprehensive scenario context and objective")
    category: str = Field(default="reconnaissance_and_defense", description="Scenario category tag")
    environment: ScenarioEnvironment = Field(default_factory=ScenarioEnvironment)
    agent_templates: List[ScenarioAgentTemplate] = Field(..., min_length=1)
    limits: ScenarioLimits = Field(default_factory=ScenarioLimits)
    success_criteria: ScenarioSuccessCriteria
    reset_policy: ScenarioResetPolicy = Field(default_factory=ScenarioResetPolicy)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class ScenarioCreateRequest(BaseModel):
    scenario_id: str
    name: str
    description: str
    category: Optional[str] = "custom"
    environment: Optional[ScenarioEnvironment] = None
    agent_templates: List[ScenarioAgentTemplate]
    limits: Optional[ScenarioLimits] = None
    success_criteria: ScenarioSuccessCriteria
    reset_policy: Optional[ScenarioResetPolicy] = None
