from typing import List
from fastapi import APIRouter, Depends, HTTPException

from backend.api.deps import get_scenario_service
from backend.services.scenario_service import ScenarioService
from backend.schemas.scenario import Scenario, ScenarioCreateRequest
from backend.utils.logger import logger

router = APIRouter(tags=["Scenarios"])


@router.get("/scenarios", response_model=List[Scenario])
def list_scenarios(
    service: ScenarioService = Depends(get_scenario_service),
):
    """List all available laboratory test scenarios."""
    try:
        return service.list_scenarios()
    except Exception as e:
        logger.error(f"Failed to list scenarios: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/scenarios/{scenario_id}", response_model=Scenario)
def get_scenario(
    scenario_id: str,
    service: ScenarioService = Depends(get_scenario_service),
):
    """Retrieve details of a specific scenario definition."""
    try:
        return service.get_scenario(scenario_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to get scenario '{scenario_id}': {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/scenarios", response_model=Scenario, status_code=201)
def create_scenario(
    req: ScenarioCreateRequest,
    service: ScenarioService = Depends(get_scenario_service),
):
    """Create and persist a custom user-defined scenario."""
    try:
        return service.create_scenario(req)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Failed to create scenario: {e}")
        raise HTTPException(status_code=500, detail=str(e))
