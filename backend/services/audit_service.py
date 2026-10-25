import json
from typing import Dict, Any, Optional, List
from backend.db.repository import ExperimentRepository
from backend.schemas.audit import AuditRecord
from backend.utils.logger import logger


class AuditService:
    """
    Manages structured, immutable audit log records across the CyberArena laboratory.
    Audits lifecycle events, security checks, VM operations, snapshots, recoveries, and evaluations.
    """

    def __init__(self, repository: Optional[ExperimentRepository] = None):
        self.repository = repository or ExperimentRepository()

    def record(
        self,
        event_type: str,
        action: str,
        actor: str = "system",
        experiment_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        vm_id: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Create and persist an audit record in SQLite."""
        try:
            log_id = self.repository.add_audit_log(
                event_type=event_type,
                action=action,
                actor=actor,
                experiment_id=experiment_id,
                agent_id=agent_id,
                vm_id=vm_id,
                details=details or {},
            )
            logger.info(
                f"[AUDIT] {event_type.upper()}:{action} by '{actor}' "
                f"(exp={experiment_id or '-'}, agent={agent_id or '-'}, vm={vm_id or '-'})"
            )
            return log_id
        except Exception as e:
            logger.error(f"Failed to record audit log: {e}")
            return -1

    def list_logs(
        self, experiment_id: Optional[str] = None, limit: int = 500
    ) -> List[AuditRecord]:
        """Fetch audit log records ordered chronologically."""
        rows = self.repository.get_audit_logs(experiment_id=experiment_id, limit=limit)
        return [
            AuditRecord(
                id=r.get("id"),
                experiment_id=r.get("experiment_id"),
                agent_id=r.get("agent_id"),
                vm_id=r.get("vm_id"),
                event_type=r.get("event_type", "lifecycle"),
                action=r.get("action", ""),
                actor=r.get("actor", "system"),
                details=r.get("details", {}),
                timestamp=r.get("timestamp", ""),
            )
            for r in rows
        ]


# Singleton instance
_audit_service: Optional[AuditService] = None


def get_audit_service() -> AuditService:
    global _audit_service
    if _audit_service is None:
        _audit_service = AuditService()
    return _audit_service
