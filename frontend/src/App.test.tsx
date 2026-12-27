import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";

const SAMPLE_STATE = {
  cluster: { name: "kubespot-cluster", nodes: 4, ready_nodes: 4, pods: 27 },
  services: {
    postgres: { ok: true },
    monitoring: { ok: true, mode: "embedded" },
    ml: { ok: true },
    safety: { ok: true, mode: "embedded" },
    controller: { ok: true },
    rag: { ok: true, mode: "embedded" },
  },
  nodes: [
    {
      name: "kubespot-cluster-worker",
      internal_ip: "172.18.0.3",
      ready: true,
      unschedulable: false,
      status: "Ready",
      roles: "worker",
      kubelet_version: "v1.36.4",
      cpu_allocatable_cores: 8,
      memory_allocatable_mb: 7900,
      allocation: {
        cpu_requested_cores: 3.2,
        cpu_requested_pct: 40.0,
        cpu_unallocated_cores: 4.8,
        memory_requested_mb: 512,
        memory_requested_pct: 6.5,
        memory_unallocated_mb: 7388,
      },
      labels: {},
      pod_count: 6,
      updated_at: "2026-12-27T11:00:00Z",
      metrics: {
        ts: "2026-12-27T11:00:00Z",
        cpu_pct: 12.4,
        cpu_1m_ago_pct: 12.0,
        cpu_5m_avg_pct: 11.8,
        memory_pct: 38.2,
        memory_5m_avg_pct: 38.0,
        ram_avail_mb: 4880,
        pod_count: 6,
        unavailable_reason: null,
        source: "prometheus",
      },
      forecast: {
        created_at: "2026-12-27T11:00:00Z",
        target_at: "2026-12-27T11:05:00Z",
        predicted_cpu_pct: 14.1,
        predicted_memory_pct: 39.0,
        spare_cpu_pct: 85.9,
        spare_memory_mb: 4819,
        model_name: "xgboost",
        model_version: "1",
        source: "prometheus",
      },
    },
  ],
  pods: [],
  decisions: [
    {
      decision_id: "dec-demo-001",
      correlation_id: "corr-1",
      created_at: "2026-12-27T11:00:00Z",
      pod_namespace: "default",
      pod_name: "api-gateway-prod",
      status: "scheduled",
      selected_node: "kubespot-cluster-worker",
      winning_score: 194.9,
      scoring_mode: "ml",
      tie_break_rule: "lowest_cpu_now_then_name",
      safety_verdict: "approved",
      safety_reason: "Safety checks passed",
      candidates: [
        {
          node_name: "kubespot-cluster-worker",
          cpu_now: 12.4,
          predicted_cpu_5m: 14.1,
          ram_avail_mb: 4880,
          pod_count: 6,
          suitability_score: 194.9,
          scoring_mode: "ml",
          score_parts: {
            priority: 95,
            deadline: 90,
            fairness: 76,
            efficiency: 85,
            interruption_cost: 0,
            total: 194.9,
          },
        },
      ],
      filtered_out: [{ node_name: "kubespot-cluster-control-plane", reason: "control-plane taint" }],
      duration_ms: 42,
      explanation: "Placed on kubespot-cluster-worker with highest score 194.9.",
    },
  ],
  actions: [
    {
      action_id: "reclaim-001",
      correlation_id: "corr-1",
      decision_id: "dec-demo-001",
      created_at: "2026-12-27T10:59:50Z",
      updated_at: "2026-12-27T11:00:00Z",
      action_type: "reclaim",
      source_component: "reclaimer",
      target_workload: "default/api-gateway-prod",
      target_node: "kubespot-cluster-worker",
      requested_resources: { cpu_cores: 4 },
      status: "executed",
      safety_reason_code: "capacity_released",
      safety_reason: "Confirmed freed capacity on kubespot-cluster-worker",
      timeline: [
        { step: "proposed", ts: "2026-12-27T10:59:50Z" },
        { step: "approved", ts: "2026-12-27T10:59:51Z" },
        { step: "evicted", ts: "2026-12-27T10:59:52Z" },
        { step: "verified", ts: "2026-12-27T10:59:55Z" },
      ],
    },
  ],
  evaluation: {
    total_forecasts: 260,
    total_checks: 245,
    real_checks: 245,
    displayed_samples: 200,
    cpu_mae: 3.2,
    cpu_rmse: 4.1,
    memory_mae: 1.5,
    memory_rmse: 2.0,
  },
  demo: {
    status: "idle",
    step: 0,
    total_steps: 4,
    step_name: "idle",
    message: "Cluster ready. Run demo to start.",
    started_at: null,
    finished_at: null,
    error: null,
    batch_placements: {},
    critical_placements: {},
    steps: [
      { step: 1, name: "forecast_capacity", label: "Inspect forecasts & cluster headroom", status: "pending" },
      { step: 2, name: "place_workloads", label: "Place 5 batch & standard workloads", status: "pending" },
      { step: 3, name: "reclaim_critical", label: "Reclaim for 2 critical workloads", status: "pending" },
      { step: 4, name: "reschedule_and_verify", label: "Reschedule batch & verify state", status: "pending" },
    ],
  },
  updated_at: "2026-12-27T11:00:00Z",
};

const SAMPLE_TERMINAL = [
  {
    event_id: "term-1",
    ts: "2026-12-27T11:00:00Z",
    category: "BIND",
    source: "scheduler",
    workload: "default/api-gateway-prod",
    node: "kubespot-cluster-worker",
    operation: "CoreV1Api.create_namespaced_pod_binding",
    outcome: "bound",
    correlation_id: "sched-001",
    message: "Bound to kubespot-cluster-worker (score=194.9, mode=ml)",
  },
  {
    event_id: "term-2",
    ts: "2026-12-27T11:00:02Z",
    category: "EVICT",
    source: "reclaimer",
    workload: "default/etl-nightly-batch",
    node: "kubespot-cluster-worker",
    operation: "CoreV1Api.create_namespaced_pod_eviction (policy/v1)",
    outcome: "eviction_accepted",
    correlation_id: "recl-001",
    message: "Evicted interruptible workload for default/api-gateway-prod",
  },
];

class MockEventSource {
  addEventListener() {}
  close() {}
  onerror: (() => void) | null = null;
}

describe("KubeSpot single-page console", () => {
  let container: HTMLDivElement;

  beforeEach(() => {
    (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
    (globalThis as Record<string, unknown>).EventSource = MockEventSource;
    (globalThis as Record<string, unknown>).ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };

    vi.stubGlobal(
      "fetch",
      vi.fn((input: string | URL) => {
        const url = String(input);
        let payload: unknown = {};
        if (url.includes("/api/v1/state")) payload = SAMPLE_STATE;
        else if (url.includes("/api/v1/evaluation-runs")) payload = { runs: [] };
        else if (url.includes("/api/v1/terminal")) payload = { events: SAMPLE_TERMINAL };
        else if (url.includes("/api/v1/evaluation"))
          payload = {
            summary: SAMPLE_STATE.evaluation,
            models: {
              xgboost: { checks: 245, cpu_mae: 3.2, cpu_rmse: 4.1, memory_mae: 1.5, memory_rmse: 2.0 },
              baseline: { checks: 245, cpu_mae: 6.4, cpu_rmse: 7.8, memory_mae: 2.2, memory_rmse: 3.1 },
            },
            ml_meta: {
              source: "synthetic",
              model_version: "xgboost-v2",
              selection: { active_model: "xgboost", selection_reason: "bootstrap", comparable_pairs: 245, min_pairs: 20, hysteresis_mae_pct: 0.25, recent_xgb_cpu_mae: 3.2, recent_baseline_cpu_mae: 6.4 },
            },
            checks: [],
          };
        else if (url.includes("/api/v1/forecasts")) payload = { forecasts: [], actuals: [] };
        else if (url.includes("/api/v1/audit")) payload = { total: 0, items: [] };
        return Promise.resolve({
          ok: true,
          status: 200,
          json: () => Promise.resolve(payload),
        });
      })
    );

    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    container.remove();
  });

  it("renders allocation separation, uncapped checks, live terminal controls, and decision drawer", async () => {
    const root = createRoot(container);
    await act(async () => {
      root.render(<App />);
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 40));
    });

    const text = container.textContent || "";
    expect(text).toContain("KubeSpot operations console");
    expect(text).toContain("40%");
    expect(text).toContain("4.8c free");
    expect(text).toContain("checks 245");
    expect(text).toContain("Scheduler operations terminal");
    expect(text).toContain("CoreV1Api.create_namespaced_pod_binding");
    expect(text).toContain("default/etl-nightly-batch");
    expect(text).toContain("Retrain real");

    // Clear terminal view clears locally
    const clearBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Clear view")
    );
    expect(clearBtn).toBeDefined();
    await act(async () => {
      clearBtn!.click();
    });
    expect(container.textContent).toContain("No scheduler operations in view.");

    // Open decision drawer
    const podBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("default/api-gateway-prod")
    );
    expect(podBtn).toBeDefined();
    await act(async () => {
      podBtn!.click();
    });

    const dialog = container.querySelector('[role="dialog"]');
    expect(dialog).not.toBeNull();
    expect(dialog?.textContent).toContain("dec-demo-001");
    expect(dialog?.textContent).toContain("Spread");

    await act(async () => {
      root.unmount();
    });
  });
});
