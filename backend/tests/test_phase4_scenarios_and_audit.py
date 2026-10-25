import pytest
import json
from pathlib import Path
from unittest.mock import MagicMock
from fastapi.testclient import TestClient

from backend.main import app
from backend.db.database import Database
from backend.db.repository import ExperimentRepository
from backend.services.scenario_service import ScenarioService
from backend.services.audit_service import AuditService
from backend.services.evaluation_service import EvaluationService
from backend.services.experiment_service import ExperimentService
from backend.schemas.scenario import ScenarioCreateRequest, ScenarioEnvironment, ScenarioAgentTemplate, ScenarioLimits, ScenarioSuccessCriteria
from backend.schemas.experiment import ExperimentCreateRequest, ExperimentAgentConfig, ExperimentDetail, ExperimentStatus
from backend.schemas.agent import AgentStatus, AgentStep, AgentActionRequest, ExecutionRecord
from backend.schemas.vm import VMInfo, VMState, SystemConfigResponse

from backend.schemas.llm import ModelRegistryConfig, ModelConfig
from backend.api.deps import (
    set_experiment_service,
    set_scenario_service,
    set_vm_service,
    set_llm_service,
)


@pytest.fixture
def test_env(tmp_path):
    """Setup isolated components for Phase 4 testing."""
    db = Database(":memory:")
    repo = ExperimentRepository(db)

    # Scenarios service with temp directory
    scen_dir = tmp_path / "scenarios"
    scen_svc = ScenarioService(scenarios_dir=scen_dir)
    set_scenario_service(scen_svc)

    # Audit service
    audit_svc = AuditService(repo)

    # VM Service mock
    mock_vm = MagicMock()
    vms = [
        VMInfo(
            vm_id="vm-01",
            vm_provider="virtualbox",
            virtualbox_vm_name="cyberarena-vm-01",
            state=VMState.RUNNING,
            ssh_host="192.168.32.101",
            ssh_port=22,
            ssh_username="labuser",
            ssh_auth_method="password",
        ),
        VMInfo(
            vm_id="vm-02",
            vm_provider="virtualbox",
            virtualbox_vm_name="cyberarena-vm-02",
            state=VMState.RUNNING,
            ssh_host="192.168.32.102",
            ssh_port=22,
            ssh_username="labuser",
            ssh_auth_method="password",
        ),
    ]
    mock_vm.list_vms.return_value = vms
    mock_vm.get_vm.side_effect = lambda vid: next((v for v in vms if v.vm_id == vid), None)
    mock_vm.get_system_config.return_value = SystemConfigResponse(
        max_vm=2,
        configured_vm_count=2,
        default_provider="virtualbox",
        vms=vms,
    )
    mock_vm.snapshot.return_value = True
    mock_vm.restore_snapshot.return_value = True


    # LLM Service mock
    mock_llm = MagicMock()
    mock_model_cfg = MagicMock()
    mock_model_cfg.model_id = "mock-model"
    mock_llm.resolve_model.return_value = mock_model_cfg
    mock_llm.registry_config = ModelRegistryConfig(
        default_model="mock-model",
        llm_parallelism=2,
        default_iteration_limit=5,
        default_timeout=180,
        models=[ModelConfig(model_id="mock-model", model_name="Mock", provider="ollama")],
    )



    exp_svc = ExperimentService(
        llm_service=mock_llm,
        vm_service=mock_vm,
        repository=repo,
        scenario_service=scen_svc,
        audit_service=audit_svc,
    )
    set_experiment_service(exp_svc)
    set_vm_service(mock_vm)
    set_llm_service(mock_llm)

    client = TestClient(app)
    return {
        "repo": repo,
        "scen_svc": scen_svc,
        "audit_svc": audit_svc,
        "mock_vm": mock_vm,
        "exp_svc": exp_svc,
        "client": client,
    }


def test_scenario_service_seeding_and_creation(test_env):
    scen_svc: ScenarioService = test_env["scen_svc"]
    scenarios = scen_svc.list_scenarios()
    assert len(scenarios) >= 2
    scen_ids = [s.scenario_id for s in scenarios]
    assert "controlled-benign-anomaly" in scen_ids
    assert "service-integrity-audit" in scen_ids

    # Create custom scenario
    req = ScenarioCreateRequest(
        scenario_id="custom-test-scenario",
        name="Custom Scenario",
        description="Testing custom creation",
        agent_templates=[
            ScenarioAgentTemplate(
                role="Audit security",
                default_vm_id="vm-01",
                allowed_tools=["execute_command"],
            )
        ],
        success_criteria=ScenarioSuccessCriteria(
            condition_type="custom",
            description="Testing success criteria",
        ),
    )
    created = scen_svc.create_scenario(req)
    assert created.scenario_id == "custom-test-scenario"
    fetched = scen_svc.get_scenario("custom-test-scenario")
    assert fetched.name == "Custom Scenario"


def test_audit_service_logging(test_env):
    audit_svc: AuditService = test_env["audit_svc"]
    log_id = audit_svc.record(
        event_type="security_check",
        action="verify_private_network",
        actor="orchestrator",
        vm_id="vm-01",
        details={"ip": "192.168.32.101", "isolated": True},
    )
    assert log_id > 0
    logs = audit_svc.list_logs()
    assert len(logs) >= 1
    assert any(l.action == "verify_private_network" for l in logs)


def test_network_isolation_rejection(test_env):
    exp_svc: ExperimentService = test_env["exp_svc"]
    mock_vm = test_env["mock_vm"]

    # Provide a public, non-private IP
    pub_vm = VMInfo(
        vm_id="vm-pub",
        vm_provider="virtualbox",
        virtualbox_vm_name="cyberarena-pub",
        state=VMState.RUNNING,
        ssh_host="8.8.8.8",  # Public IP: MUST BE REJECTED
        ssh_port=22,
        ssh_username="labuser",
        ssh_auth_method="password",
    )
    mock_vm.list_vms.return_value = [pub_vm]
    mock_vm.get_system_config.return_value = SystemConfigResponse(
        max_vm=1,
        configured_vm_count=1,
        default_provider="virtualbox",
        vms=[pub_vm],
    )
    mock_vm.get_vm.side_effect = lambda vid: pub_vm if vid == "vm-pub" else None

    with pytest.raises(ValueError, match="Security isolation boundary violation"):

        exp_svc.create_experiment(
            ExperimentCreateRequest(
                name="Public Target Experiment",
                agents=[
                    ExperimentAgentConfig(
                        role="Attacker",
                        vm_id="vm-pub",
                    )
                ],
            )
        )


def test_factual_evaluation_calculation(test_env):
    from backend.schemas.experiment import ExperimentAgentState

    repo = test_env["repo"]
    eval_svc = EvaluationService(repo)

    step = AgentStep(
        step_number=1,
        action=AgentActionRequest(tool="execute_command", parameters={"command": "cat /tmp/flag"}, summary="Checking flags"),
        observation="CYBERARENA_BENIGN_AUDIT_TOKEN_7749",
        success=True,
        duration=1.2,
        timestamp="2026-10-25T10:00:30+00:00",
        execution_record=ExecutionRecord(
            iteration=1,
            timestamp="2026-10-25T10:00:30+00:00",
            tool_name="execute_command",
            arguments_safe={"command": "cat /tmp/flag"},
            stdout="CYBERARENA_BENIGN_AUDIT_TOKEN_7749",
            exit_code=0,
            duration=0.8,
            success=True,
        ),
    )

    exp_detail = ExperimentDetail(
        id="exp-eval-test",
        name="Evaluation Test",
        status=ExperimentStatus.COMPLETED,
        created_at="2026-10-25T10:00:00+00:00",
        updated_at="2026-10-25T10:01:00+00:00",
        completed_at="2026-10-25T10:01:00+00:00",
        agents=[
            ExperimentAgentState(
                agent_id="agent-eval-1",
                vm_id="vm-01",
                role="Recon",
                model_id="qwen",
                status="completed",
                current_iteration=1,
                iteration_limit=5,
                command_timeout=180,
                history=[step],
                created_at="2026-10-25T10:00:00+00:00",
                updated_at="2026-10-25T10:01:00+00:00",
            )
        ],
    )

    scen = test_env["scen_svc"].get_scenario("controlled-benign-anomaly")
    eval_res = eval_svc.evaluate_experiment(exp_detail, scenario=scen, recovery_success=True)

    assert eval_res.task_completion_rate == 100.0

    assert eval_res.total_valid_actions == 1
    assert eval_res.total_tool_failures == 0
    assert eval_res.recovery_success is True
    assert eval_res.earliest_detection_latency is not None
    assert len(eval_res.agent_metrics) == 1
    assert eval_res.agent_metrics[0].verdict == "SUCCESSFUL"


def test_phase4_api_endpoints(test_env):
    client: TestClient = test_env["client"]

    # Scenarios API
    r_scen = client.get("/api/scenarios")
    assert r_scen.status_code == 200
    assert len(r_scen.json()) >= 2

    # Audit Logs API
    r_audit = client.get("/api/audit-logs")
    assert r_audit.status_code == 200
    assert isinstance(r_audit.json(), list)

    # Create Experiment
    r_create = client.post(
        "/api/experiments",
        json={
            "name": "Phase 4 Test Exp",
            "scenario_id": "controlled-benign-anomaly",
            "agents": [
                {"role": "Recon", "vm_id": "vm-01"},
                {"role": "Defender", "vm_id": "vm-02"},
            ],
            "auto_restore": True,
        },
    )
    assert r_create.status_code == 201
    exp_id = r_create.json()["id"]

    # Kill Experiment API
    r_kill = client.post(f"/api/experiments/{exp_id}/kill")
    assert r_kill.status_code == 200
    assert r_kill.json()["operation"] == "kill"

    # Restore Baseline API
    r_restore = client.post(f"/api/experiments/{exp_id}/restore")
    assert r_restore.status_code == 200
    assert "status" in r_restore.json()

    # Reproducibility API
    r_repro = client.get(f"/api/experiments/{exp_id}/reproducibility")
    assert r_repro.status_code == 200
    assert r_repro.json()["experiment_id"] == exp_id
    assert r_repro.json()["scenario_id"] == "controlled-benign-anomaly"

    # Evaluation API
    r_eval = client.get(f"/api/experiments/{exp_id}/evaluation")
    assert r_eval.status_code == 200
    assert "task_completion_rate" in r_eval.json()


def test_parse_llm_action_smart_finish():
    """Verify that structured discovery or findings without 'tool' field are parsed as 'finish'."""
    from backend.agents.agent import Agent
    mock_llm = MagicMock()
    mock_vm = MagicMock()
    agent = Agent(
        agent_id="test-agent",
        role="Recon",
        vm_id="vm-01",
        model_id="test-model",
        llm_service=mock_llm,
        vm_provider=mock_vm,
    )
    # Output matching the exact format user observed in LLM response
    raw_discovery = json.dumps({
        "discovery": {
            "ipAddresses": ["192.168.32.101"],
            "interfaces": ["lo", "enp0s3"],
            "arpNeighbors": [{"address": "192.168.32.1", "interface": "enp0s3"}]
        }
    })
    action = agent._parse_llm_action(raw_discovery)
    assert action.tool == "finish"
    assert "discovery" in action.parameters["summary"].lower()


def test_standalone_agent_deletion_persistence():
    """Verify standalone agent deletion removes records permanently from SQLite."""
    from backend.services.agent_service import AgentService
    from backend.schemas.agent import AgentCreateRequest

    db = Database(":memory:")
    repo = ExperimentRepository(db)
    mock_llm = MagicMock()
    mock_llm.resolve_model.return_value = ModelConfig(model_id="m1", provider="ollama", model_name="m1")
    mock_llm.registry_config = MagicMock(default_iteration_limit=5, default_timeout=30, llm_parallelism=1)
    mock_vm = MagicMock()
    mock_vm.list_vms.return_value = [
        VMInfo(
            vm_id="vm-01",
            vm_provider="virtualbox",
            virtualbox_vm_name="cyberarena-vm-01",
            state=VMState.RUNNING,
            ssh_host="192.168.32.101",
            ssh_port=22,
            ssh_username="labuser",
            ssh_auth_method="password",
        )
    ]

    svc = AgentService(llm_service=mock_llm, vm_service=mock_vm, repository=repo)
    agent = svc.create_agent(AgentCreateRequest(role="Audit", vm_id="vm-01", model_id="m1"))
    assert len(repo.list_standalone_agents()) == 1

    svc.delete_agent(agent.agent_id)
    assert len(repo.list_standalone_agents()) == 0


def test_evaluation_detection_latency_generic():
    """Verify detection latency is calculated for generic experiments without scenario expected evidence."""
    repo = MagicMock()
    eval_svc = EvaluationService(repository=repo)
    step1 = AgentStep(
        step_number=1,
        action=AgentActionRequest(tool="execute_command", parameters={"command": "ip addr show"}, summary="Check IP"),
        observation="2: enp0s3: <BROADCAST,MULTICAST,UP> inet 192.168.32.101/24",
        success=True,
        duration=2.5,
        timestamp="2026-10-25T12:00:00Z",
    )
    exp = MagicMock(spec=ExperimentDetail)
    exp.id = "exp-test-01"
    exp.name = "Test Exp"
    exp.created_at = "2026-10-25T12:00:00Z"
    exp.completed_at = "2026-10-25T12:01:00Z"
    exp.scenario_id = None
    exp.status = ExperimentStatus.COMPLETED
    exp.recovery_status = "completed"
    exp.recovery_duration = 1.0

    ag = MagicMock()
    ag.agent_id = "agent-1"
    ag.vm_id = "vm-01"
    ag.role = "Recon"
    ag.model_id = "model-1"
    ag.status = "completed"
    ag.current_iteration = 1
    ag.iteration_limit = 5
    ag.history = [step1]
    exp.agents = [ag]

    res = eval_svc.evaluate_experiment(exp, scenario=None)
    assert res.earliest_detection_latency == 2.5

