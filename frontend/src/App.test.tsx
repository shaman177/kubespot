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
      labels: {},
      pod_count: 6,
      updated_at: "2026-12-14T11:00:00Z",
      metrics: {
        ts: "2026-12-14T11:00:00Z",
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
        created_at: "2026-12-14T11:00:00Z",
        target_at: "2026-12-14T11:05:00Z",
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
      created_at: "2026-12-14T11:00:00Z",
      pod_namespace: "default",
      pod_name: "kubespot-demo-critical-1",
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
            priority: 100,
            deadline: 50,
            fairness: 12,
            efficiency: 32.9,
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
      created_at: "2026-12-14T10:59:50Z",
      updated_at: "2026-12-14T11:00:00Z",
      action_type: "reclaim",
      source_component: "controller",
      target_workload: "default/kubespot-demo-batch-1",
      target_node: "kubespot-cluster-worker",
      requested_resources: { cpu_cores: 4 },
      status: "verified",
      safety_reason_code: "approved",
      safety_reason: "Approved under rate limit",
      timeline: [
        { step: "proposed", ts: "2026-12-14T10:59:50Z" },
        { step: "approved", ts: "2026-12-14T10:59:51Z" },
        { step: "evicted", ts: "2026-12-14T10:59:52Z" },
        { step: "verified", ts: "2026-12-14T10:59:55Z" },
      ],
    },
  ],
  evaluation: {
    total_checks: 40,
    real_checks: 40,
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
    critical_placement: null,
    steps: [
      { step: 1, name: "forecast_capacity", label: "Forecast & spare capacity", status: "pending" },
      { step: 2, name: "place_batch", label: "Place 3 batch pods", status: "pending" },
      { step: 3, name: "reclaim_critical", label: "Reclaim for critical pod", status: "pending" },
      { step: 4, name: "refresh_accuracy", label: "Update accuracy & comparison", status: "pending" },
    ],
  },
  updated_at: "2026-12-14T11:00:00Z",
};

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
        else if (url.includes("/api/v1/evaluation"))
          payload = {
            summary: SAMPLE_STATE.evaluation,
            models: {
              xgboost: { checks: 40, cpu_mae: 3.2, cpu_rmse: 4.1, memory_mae: 1.5, memory_rmse: 2.0 },
              baseline: { checks: 40, cpu_mae: 6.4, cpu_rmse: 7.8, memory_mae: 2.2, memory_rmse: 3.1 },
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

  it("renders all single-page sections and opens the decision drawer on row click", async () => {
    const root = createRoot(container);
    await act(async () => {
      root.render(<App />);
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30));
    });

    const text = container.textContent || "";
    expect(text).toContain("KubeSpot operations console");
    expect(text).toContain("Cluster ready. Run demo to start.");
    expect(text).toContain("Run demo");
    expect(text).toContain("kubespot-cluster-worker");
    expect(text).toContain("default/kubespot-demo-critical-1");
    expect(text).toContain("Policy Assistant");
    expect(text).toContain("Scheduler comparison");
    expect(text).toContain("No runs yet.");
    expect(text).toContain("Audit tail");

    const podBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("default/kubespot-demo-critical-1")
    );
    expect(podBtn).toBeDefined();
    await act(async () => {
      podBtn!.click();
    });

    const dialog = container.querySelector('[role="dialog"]');
    expect(dialog).not.toBeNull();
    expect(dialog?.textContent).toContain("dec-demo-001");
    expect(dialog?.textContent).toContain("Filtered out (1)");
    expect(dialog?.textContent).toContain("control-plane taint");

    await act(async () => {
      root.unmount();
    });
  });
});
