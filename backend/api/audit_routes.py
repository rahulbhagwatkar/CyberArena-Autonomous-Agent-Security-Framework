from typing import List, Optional
from fastapi import APIRouter, Depends, Query, HTTPException

from backend.api.deps import get_audit_service
from backend.services.audit_service import AuditService
from backend.schemas.audit import AuditRecord
from backend.utils.logger import logger

router = APIRouter(tags=["Audit Logs"])


@router.get("/audit-logs", response_model=List[AuditRecord])
def list_audit_logs(
    experiment_id: Optional[str] = None,
    limit: int = Query(default=500, ge=1, le=2000),
    service: AuditService = Depends(get_audit_service),
):
    """Retrieve laboratory audit logs, optionally filtered by experiment ID."""
    try:
        return service.list_logs(experiment_id=experiment_id, limit=limit)
    except Exception as e:
        logger.error(f"Failed to fetch audit logs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/experiments/{experiment_id}/audit-logs", response_model=List[AuditRecord])
def get_experiment_audit_logs(
    experiment_id: str,
    limit: int = Query(default=500, ge=1, le=2000),
    service: AuditService = Depends(get_audit_service),
):
    """Retrieve audit logs strictly scoped to a single experiment."""
    try:
        return service.list_logs(experiment_id=experiment_id, limit=limit)
    except Exception as e:
        logger.error(f"Failed to fetch audit logs for experiment '{experiment_id}': {e}")
        raise HTTPException(status_code=500, detail=str(e))
