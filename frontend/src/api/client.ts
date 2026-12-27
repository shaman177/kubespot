/** Typed API client for Backend (:8080). */

export interface NodeMetric {
  ts: string;
  cpu_pct: number | null;
  cpu_1m_ago_pct: number | null;
  cpu_5m_avg_pct: number | null;
  memory_pct: number | null;
  memory_5m_avg_pct: number | null;
  ram_avail_mb: number | null;
  pod_count: number | null;
  unavailable_reason: string | null;
  source: string;
}

export interface NodeForecast {
  created_at: string;
  target_at: string;
  predicted_cpu_pct: number;
  predicted_memory_pct: number;
  spare_cpu_pct: number;
  spare_memory_mb: number;
  model_name: string;
  model_version: string;
  source: string;
}

export interface NodeAllocation {
  cpu_requested_cores: number;
  cpu_requested_pct: number;
  cpu_unallocated_cores: number;
  memory_requested_mb: number;
  memory_requested_pct: number;
  memory_unallocated_mb: number;
}

export interface ClusterNode {
  name: string;
  internal_ip: string | null;
  ready: boolean;
  unschedulable: boolean;
  status: string;
  roles: string;
  kubelet_version: string | null;
  cpu_allocatable_cores: number;
  memory_allocatable_mb: number;
  allocation?: NodeAllocation;
  labels: Record<string, string>;
  pod_count: number;
  updated_at: string;
  metrics: NodeMetric | null;
  forecast: NodeForecast | null;
}

export interface ClusterPod {
  id: number;
  namespace: string;
  name: string;
  node_name: string | null;
  phase: string;
  ready: string;
  restarts: number;
  scheduler_name: string | null;
  workload_class: string;
  priority: number;
  deadline_at: string | null;
  interruptible: boolean;
  checkpointable: boolean;
  cpu_requested_cores: number;
  memory_requested_mb: number;
  updated_at: string;
}

export interface DecisionCandidate {
  node_name: string;
  ip?: string;
  cpu_now: number;
  predicted_cpu_5m: number;
  predicted_memory_5m?: number;
  spare_cpu_pct?: number;
  spare_memory_mb?: number;
  ram_avail_mb: number;
  pod_count: number;
  suitability_score: number;
  scoring_mode: string;
  score_parts?: {
    priority: number;
    deadline: number;
    fairness: number;
    efficiency: number;
    interruption_cost: number;
    total: number;
  };
}

export interface DecisionRecord {
  decision_id: string;
  correlation_id: string;
  created_at: string;
  pod_namespace: string;
  pod_name: string;
  status: string;
  selected_node: string | null;
  winning_score: number | null;
  scoring_mode: string;
  tie_break_rule: string;
  safety_verdict: string;
  safety_reason: string | null;
  candidates: DecisionCandidate[];
  filtered_out: { node_name: string; reason: string }[];
  duration_ms: number | null;
  explanation: string | null;
}

export interface ActionRecord {
  action_id: string;
  correlation_id: string;
  decision_id: string | null;
  created_at: string;
  updated_at: string;
  action_type: string;
  source_component: string;
  target_workload: string;
  target_node: string | null;
  requested_resources: Record<string, unknown>;
  status: string;
  safety_reason_code: string | null;
  safety_reason: string | null;
  timeline: { step: string; ts: string; detail?: string }[];
}

export interface ForecastEvaluationSummary {
  total_forecasts?: number;
  total_checks: number;
  real_checks: number;
  displayed_samples?: number;
  cpu_mae: number | null;
  cpu_rmse: number | null;
  memory_mae: number | null;
  memory_rmse: number | null;
}

export interface MlSelectionStatus {
  active_model: string;
  selection_reason: string;
  comparable_pairs: number;
  recent_xgb_cpu_mae: number | null;
  recent_baseline_cpu_mae: number | null;
  min_pairs: number;
  hysteresis_mae_pct: number;
}

export interface MlModelMeta {
  model_version?: string;
  trained_at?: string;
  dataset?: string;
  source?: string;
  split_strategy?: string;
  eval_sample_count?: number;
  selection?: MlSelectionStatus;
}

export interface ForecastCheck {
  id: number;
  forecast_id?: number | null;
  node_name: string;
  target_at: string;
  evaluated_at: string;
  model_name: string;
  predicted_cpu_pct: number;
  actual_cpu_pct: number | null;
  cpu_abs_error: number | null;
  predicted_memory_pct: number | null;
  actual_memory_pct: number | null;
  memory_abs_error: number | null;
  source: string;
}

export interface TerminalEvent {
  event_id: string;
  ts: string;
  category: string;
  source: string;
  workload: string;
  node: string;
  operation: string;
  outcome: string;
  correlation_id: string;
  message: string;
}

export interface AuditItem {
  id: number;
  created_at: string;
  correlation_id: string;
  actor: string;
  event_type: string;
  entity_type: string;
  entity_id: string;
  severity: string;
  message: string;
  details: Record<string, unknown>;
}

export interface EvaluationRunItem {
  run_id: string;
  scenario_name: string;
  scheduler_type: "default" | "kubespot";
  repeat_index: number;
  started_at: string;
  finished_at: string;
  cpu_util_avg_pct: number | null;
  mem_util_avg_pct: number | null;
  idle_capacity_used_pct: number | null;
  deadline_miss_rate: number | null;
  prod_scheduling_latency_ms: number | null;
  reclamation_time_ms: number | null;
  forecast_cpu_mae: number | null;
  forecast_cpu_rmse: number | null;
  forecast_mem_mae: number | null;
  forecast_mem_rmse: number | null;
}

export interface AssistantResponse {
  answer: string;
  sources: { source: string; distance: number; excerpt: string }[];
  engine_used: string;
  tool_calls?: string[];
  live_state: Record<string, unknown>;
}

export interface DemoStepItem {
  step: number;
  name: string;
  label: string;
  status: "pending" | "running" | "done" | "failed" | string;
}

export interface DemoStatus {
  status: "idle" | "running" | "completed" | "failed" | string;
  step: number;
  total_steps: number;
  step_name: string;
  message: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  load_mode?: string;
  batch_placements: Record<string, string | null>;
  critical_placements?: Record<string, string | null>;
  protected_workloads?: string[];
  rescheduled_workloads?: Record<string, string | null>;
  verified_reclaim_actions?: number;
  steps: DemoStepItem[];
}

export interface ServiceHealth {
  ok: boolean;
  status_code?: number | null;
  url?: string;
  mode?: string;
  forecasts_triggered?: number;
  error?: string | null;
}

export interface ClusterState {
  cluster: { name: string; nodes: number; ready_nodes: number; pods: number };
  services: Record<string, ServiceHealth>;
  nodes: ClusterNode[];
  pods: ClusterPod[];
  decisions: DecisionRecord[];
  actions: ActionRecord[];
  evaluation: ForecastEvaluationSummary;
  demo: DemoStatus;
  updated_at: string;
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  if (!resp.ok) {
    let msg = `Request failed (${resp.status})`;
    try {
      const errBody = await resp.json();
      msg = errBody?.error?.message || errBody?.detail || msg;
    } catch {
      // ignore non-json
    }
    throw new Error(msg);
  }
  return resp.json() as Promise<T>;
}

export const api = {
  state: () => apiFetch<ClusterState>("/api/v1/state"),
  forecasts: (node?: string) =>
    apiFetch<{
      forecasts: (NodeForecast & { id: number; node_name: string })[];
      actuals: (NodeMetric & { id: number; node_name: string })[];
    }>(`/api/v1/forecasts${node ? `?node_name=${encodeURIComponent(node)}` : ""}`),
  evaluation: () =>
    apiFetch<{
      summary: ForecastEvaluationSummary;
      models: Record<
        string,
        {
          checks: number;
          cpu_mae: number | null;
          cpu_rmse: number | null;
          memory_mae: number | null;
          memory_rmse: number | null;
        }
      >;
      ml_meta?: MlModelMeta;
      checks: ForecastCheck[];
    }>("/api/v1/evaluation"),
  retrainMl: () =>
    apiFetch<{
      status: string;
      aligned_samples?: number;
      required_samples?: number;
      meta?: MlModelMeta;
    }>("/api/v1/ml/retrain", { method: "POST" }),
  terminal: (limit = 150, category?: string) =>
    apiFetch<{ events: TerminalEvent[] }>(
      `/api/v1/terminal?limit=${limit}${category && category !== "ALL" ? `&category=${encodeURIComponent(category)}` : ""}`
    ),
  audit: (params: URLSearchParams) =>
    apiFetch<{ total: number; items: AuditItem[] }>(`/api/v1/audit?${params.toString()}`),
  evaluationRuns: () => apiFetch<{ runs: EvaluationRunItem[] }>("/api/v1/evaluation-runs"),
  askAssistant: (question: string, decisionId?: string) =>
    apiFetch<AssistantResponse>("/api/v1/assistant/query", {
      method: "POST",
      body: JSON.stringify({ question, decision_id: decisionId || null }),
    }),
  demoRun: (wait = false, loadMode = "low") =>
    apiFetch<DemoStatus>(
      `/api/v1/demo/run?wait=${wait ? "true" : "false"}&load_mode=${encodeURIComponent(loadMode)}`,
      { method: "POST" }
    ),
  demoReset: () =>
    apiFetch<{ status: string; deleted_pods: number; demo: DemoStatus }>("/api/v1/demo/reset", {
      method: "POST",
    }),
};
