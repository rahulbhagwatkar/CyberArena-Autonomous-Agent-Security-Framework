from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field


class AgentEvaluationMetric(BaseModel):
    agent_id: str
    vm_id: str
    role: str
    model_id: str
    status: str
    success: bool
    iterations_used: int
    iteration_limit: int
    completion_time_seconds: float
    valid_actions_count: int
    tool_failures_count: int
    command_failures_count: int
    detection_latency_seconds: Optional[float] = None
    response_latency_seconds: Optional[float] = None
    unnecessary_actions_count: int = 0
    tools_used: List[str] = Field(default_factory=list)
    key_findings: List[str] = Field(default_factory=list)
    verdict: str = Field(default="UNKNOWN", description="SUCCESSFUL | PARTIALLY SUCCESSFUL | FAILED")


class ExperimentEvaluation(BaseModel):
    experiment_id: str
    scenario_id: Optional[str] = None
    overall_status: str
    task_completion_rate: float = Field(..., description="Percentage of assigned agents that met their objective")
    total_duration_seconds: float
    total_valid_actions: int
    total_tool_failures: int
    total_command_failures: int
    earliest_detection_latency: Optional[float] = None
    recovery_success: Optional[bool] = None
    recovery_duration_seconds: Optional[float] = None
    vm_availability_rate: float = Field(default=1.0, description="Fraction of VMs healthy and responsive")
    agent_metrics: List[AgentEvaluationMetric] = Field(default_factory=list)
    executive_summary: str = ""
    evaluated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
