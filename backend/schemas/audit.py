from datetime import datetime, timezone
from typing import Optional, Dict, Any
from pydantic import BaseModel, Field


class AuditRecord(BaseModel):
    id: Optional[int] = None
    experiment_id: Optional[str] = None
    agent_id: Optional[str] = None
    vm_id: Optional[str] = None
    event_type: str = Field(..., description="lifecycle | command | tool | snapshot | recovery | evaluation | security")
    action: str = Field(..., description="Action name (e.g. create_experiment, execute_command, kill_experiment)")
    actor: str = Field(default="system", description="Initiator of the action (user | system | agent-N)")
    details: Dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
