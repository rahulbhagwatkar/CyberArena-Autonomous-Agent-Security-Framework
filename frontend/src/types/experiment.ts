import { AgentStep } from './agent';

export type ExperimentStatus = 'created' | 'running' | 'completed' | 'failed' | 'stopped';

export interface ExperimentAgentConfig {
  role: string;
  vm_id: string;
  model_id?: string;
  tools?: string[];
  iteration_limit?: number;
  command_timeout?: number;
}

export interface ExperimentCreateRequest {
  name: string;
  description?: string;
  scenario_id?: string;
  agents: ExperimentAgentConfig[];
  baseline_snapshot?: string;
  snapshot_before_run?: boolean;
  auto_restore?: boolean;
  agent_timeout?: number;
  experiment_timeout?: number;
  output_size_limit?: number;
  tool_invocation_limit?: number;
}

export interface ExperimentAgentState {
  agent_id: string;
  role: string;
  vm_id: string;
  model_id: string;
  status: string;
  current_iteration: number;
  iteration_limit: number;
  command_timeout: number;
  error_message?: string | null;
  final_conclusion?: string | null;
  history: AgentStep[];
  created_at: string;
  updated_at: string;
}

export interface ExperimentSummary {
  id: string;
  name: string;
  description?: string | null;
  scenario_id?: string | null;
  status: ExperimentStatus;
  agent_count: number;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
  duration_seconds?: number | null;
  recovery_status?: string | null;
}

export interface ExperimentDetail {
  id: string;
  name: string;
  description?: string | null;
  scenario_id?: string | null;
  status: ExperimentStatus;
  agents: ExperimentAgentState[];
  baseline_snapshot?: string | null;
  auto_restore?: boolean;
  recovery_status?: string | null;
  recovery_duration?: number | null;
  final_conclusion?: string | null;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
  error_message?: string | null;
  total_events: number;
}

export interface ExperimentEvent {
  id?: number;
  event_id?: string;
  experiment_id: string;
  agent_id?: string | null;
  event_type: string;
  iteration: number;
  timestamp: string;
  tool_name?: string | null;
  content?: string | null;
  status?: string | null;
  error?: string | null;
  summary?: string | null;
  parameters?: Record<string, any> | null;
  output_chunk?: string | null;
  stream?: string | null;
  vm_id?: string | null;
  conclusion?: string | null;
  thinking?: string | null;
  data: Record<string, any>;
}

export interface ExperimentOperationResponse {
  experiment_id: string;
  operation: string;
  success: boolean;
  message: string;
  status: ExperimentStatus;
  timestamp?: string;
}

// =========================================================================
// Phase 4 Types: Scenarios, Evaluation, Audit, and Reproducibility
// =========================================================================

export interface ScenarioAgentTemplate {
  role: string;
  default_vm_id: string;
  preferred_model_id?: string;
  allowed_tools: string[];
  iteration_limit: number;
}

export interface ScenarioEnvironment {
  target_vm_count: number;
  network_scope: string;
  setup_commands: Record<string, string[]>;
  cleanup_commands: Record<string, string[]>;
}

export interface ScenarioLimits {
  command_timeout: number;
  agent_timeout: number;
  experiment_timeout: number;
  iteration_limit: number;
  output_size_limit: number;
  tool_invocation_limit: number;
}

export interface ScenarioSuccessCriteria {
  condition_type: string;
  description: string;
  expected_evidence: string[];
  min_completed_agents: number;
}

export interface ScenarioResetPolicy {
  snapshot_before_run: boolean;
  auto_restore_on_finish: boolean;
  stop_vms_on_kill: boolean;
}

export interface Scenario {
  scenario_id: string;
  name: string;
  description: string;
  category: string;
  environment: ScenarioEnvironment;
  agent_templates: ScenarioAgentTemplate[];
  limits: ScenarioLimits;
  success_criteria?: ScenarioSuccessCriteria;
  reset_policy: ScenarioResetPolicy;
  created_at: string;
}

export interface ScenarioCreateRequest {
  scenario_id: string;
  name: string;
  description: string;
  category?: string;
  environment?: ScenarioEnvironment;
  agent_templates: ScenarioAgentTemplate[];
  limits?: ScenarioLimits;
  success_criteria?: ScenarioSuccessCriteria;
  reset_policy?: ScenarioResetPolicy;
}

export interface AgentEvaluationMetric {
  agent_id: string;
  vm_id: string;
  role: string;
  model_id: string;
  status: string;
  success: boolean;
  iterations_used: number;
  iteration_limit: number;
  completion_time_seconds: number;
  valid_actions_count: number;
  tool_failures_count: number;
  command_failures_count: number;
  detection_latency_seconds?: number | null;
  response_latency_seconds?: number | null;
  unnecessary_actions_count: number;
  tools_used: string[];
  key_findings: string[];
  verdict: string;
}

export interface ExperimentEvaluation {
  experiment_id: string;
  scenario_id?: string | null;
  overall_status: string;
  task_completion_rate: number;
  total_duration_seconds: number;
  total_valid_actions: number;
  total_tool_failures: number;
  total_command_failures: number;
  earliest_detection_latency?: number | null;
  recovery_success?: boolean | null;
  recovery_duration_seconds?: number | null;
  vm_availability_rate: number;
  agent_metrics: AgentEvaluationMetric[];
  executive_summary: string;
  evaluated_at: string;
}

export interface AuditRecord {
  id?: number;
  experiment_id?: string | null;
  agent_id?: string | null;
  vm_id?: string | null;
  event_type: string;
  action: string;
  actor: string;
  details: Record<string, any>;
  timestamp: string;
}

export interface ExperimentReproducibility {
  experiment_id: string;
  scenario_id?: string | null;
  name: string;
  description?: string | null;
  status: string;
  created_at: string;
  completed_at?: string | null;
  baseline_snapshot?: string | null;
  auto_restore: boolean;
  recovery_status?: string | null;
  recovery_duration?: number | null;
  agents: Array<{
    agent_id: string;
    vm_id: string;
    role: string;
    model_id: string;
    iteration_limit: number;
    command_timeout: number;
    status: string;
    steps_count: number;
  }>;
  evaluation?: ExperimentEvaluation | null;
  events_count: number;
  reproducibility_instructions: string;
}
