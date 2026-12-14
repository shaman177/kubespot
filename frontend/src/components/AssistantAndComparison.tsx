import React, { useMemo, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { api, AssistantResponse, EvaluationRunItem } from "../api/client";
import { EmptyState, ErrorBanner, Panel, StatusBadge, TableSkeleton } from "./ui";

const QUICK_PROMPTS = [
  "Why was kubespot-demo-critical-1 placed on its node?",
  "Which batch workloads are eligible for reclamation first?",
  "How does KubeSpot score candidate nodes?",
];

function summarizeRuns(runs: EvaluationRunItem[]) {
  const groups: Record<"default" | "kubespot", EvaluationRunItem[]> = {
    default: [],
    kubespot: [],
  };
  for (const r of runs) {
    if (r.scheduler_type === "default" || r.scheduler_type === "kubespot") {
      groups[r.scheduler_type].push(r);
    }
  }

  const stat = (
    items: EvaluationRunItem[],
    getter: (r: EvaluationRunItem) => number | null,
    unit: string,
    decimals = 1
  ) => {
    const vals = items.map(getter).filter((v): v is number => v !== null && !Number.isNaN(v));
    if (vals.length === 0) return "—";
    const mean = vals.reduce((a, b) => a + b, 0) / vals.length;
    if (vals.length === 1) return `${mean.toFixed(decimals)} ${unit}`.trim();
    const min = Math.min(...vals);
    const max = Math.max(...vals);
    return `${mean.toFixed(decimals)} ${unit} (${min.toFixed(decimals)}–${max.toFixed(decimals)})`;
  };

  return (["default", "kubespot"] as const)
    .filter((k) => groups[k].length > 0)
    .map((k) => {
      const list = groups[k];
      return {
        scheduler: k === "kubespot" ? "KubeSpot" : "Default kube-scheduler",
        count: list.length,
        cpuUtil: stat(list, (r) => r.cpu_util_avg_pct, "%"),
        memUtil: stat(list, (r) => r.mem_util_avg_pct, "%"),
        idleUsed: stat(list, (r) => r.idle_capacity_used_pct, "%"),
        deadlineMiss: stat(list, (r) => r.deadline_miss_rate, "%"),
        latencyMs: stat(list, (r) => r.prod_scheduling_latency_ms, "ms", 0),
        reclaimMs: stat(list, (r) => r.reclamation_time_ms, "ms", 0),
        cpuMae: stat(list, (r) => r.forecast_cpu_mae, "%", 2),
      };
    });
}

export function PolicyAssistantPanel({
  selectedDecisionId,
}: {
  selectedDecisionId: string | null;
}) {
  const [question, setQuestion] = useState("");
  const [response, setResponse] = useState<AssistantResponse | null>(null);

  const askMut = useMutation({
    mutationFn: (q: string) => api.askAssistant(q, selectedDecisionId || undefined),
    onSuccess: (data) => setResponse(data),
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = question.trim();
    if (!trimmed) return;
    askMut.mutate(trimmed);
  };

  const askQuick = (q: string) => {
    setQuestion(q);
    askMut.mutate(q);
  };

  const live = response?.live_state || {};

  return (
    <Panel
      title="Policy Assistant"
      subtitle="Ask why a placement or reclamation occurred · answers combine structured records, policy docs, and measured cluster state"
    >
      <form onSubmit={handleSubmit} className="flex flex-wrap items-center gap-2">
        <label htmlFor="ask-why-input" className="sr-only">
          Ask a scheduling or policy question
        </label>
        <input
          id="ask-why-input"
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder='Ask why (e.g. "Why did pod kubespot-demo-critical-1 land on worker-2?")'
          className="h-9 min-w-[260px] flex-1 rounded-sm border border-border-strong bg-surface px-3 text-[13px] text-text placeholder:text-text-3"
        />
        <button
          type="submit"
          disabled={askMut.isPending || !question.trim()}
          className="inline-flex h-9 items-center rounded-sm border border-border-strong bg-surface px-4 text-[13px] font-semibold text-text hover:bg-surface-2 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {askMut.isPending ? "Asking..." : "Ask"}
        </button>
      </form>

      <div className="mt-2.5 flex flex-wrap items-center gap-2">
        {QUICK_PROMPTS.map((q) => (
          <button
            key={q}
            type="button"
            onClick={() => askQuick(q)}
            disabled={askMut.isPending}
            className="rounded-sm border border-border bg-surface-2 px-2.5 py-1 text-[12px] text-text-2 hover:border-border-strong hover:text-text"
          >
            {q}
          </button>
        ))}
      </div>

      {askMut.isError && (
        <div className="mt-3">
          <ErrorBanner
            message={`Assistant request failed: ${(askMut.error as Error).message}`}
            onRetry={() => question.trim() && askMut.mutate(question.trim())}
          />
        </div>
      )}

      {response && (
        <div className="mt-3 space-y-2.5 rounded-sm border border-border bg-surface-2 p-3 text-[13px]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2 text-[12px] text-text-3">
              <span>Engine:</span>
              <StatusBadge
                label={response.engine_used}
                tone={response.engine_used.includes("template") ? "warn" : "ok"}
              />
              {typeof live.ready_nodes === "number" && typeof live.nodes === "number" && (
                <span className="font-mono-id tabular-nums">
                  live: {live.ready_nodes}/{live.nodes} nodes · {String(live.pods ?? "—")} pods
                </span>
              )}
              {typeof live.forecast_checks === "number" && (
                <span className="font-mono-id tabular-nums">
                  · checks: {live.forecast_checks}
                </span>
              )}
            </div>
          </div>

          <div className="space-y-1.5 leading-relaxed text-text">
            {response.answer.split(/\r?\n/).map((line, idx) => {
              const cleaned = line
                .replace(/\*\*(.*?)\*\*/g, "$1")
                .replace(/:\s*#+\s*/g, ": ")
                .trim();
              if (!cleaned) return <div key={idx} className="h-1" />;
              return (
                <p key={idx} className={cleaned.startsWith("-") ? "pl-3 text-text-2" : ""}>
                  {cleaned}
                </p>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-1.5 pt-1 text-[11px]">
            <span className="text-text-3">Sources:</span>
            {response.sources.length === 0 ? (
              <span className="text-text-3">none</span>
            ) : (
              response.sources.map((s, idx) => (
                <span
                  key={`${s.source}-${idx}`}
                  title={s.excerpt}
                  className="font-mono-id rounded-sm border border-border bg-surface px-2 py-0.5 text-text-2"
                >
                  {s.source}
                </span>
              ))
            )}
          </div>
        </div>
      )}
    </Panel>
  );
}

export function ComparisonStrip({
  runs,
  isLoading,
}: {
  runs: EvaluationRunItem[];
  isLoading: boolean;
}) {
  const rows = useMemo(() => summarizeRuns(runs), [runs]);

  return (
    <Panel
      title="Scheduler comparison"
      subtitle="Default Kubernetes scheduler vs KubeSpot benchmark runs stored in PostgreSQL"
    >
      {isLoading ? (
        <TableSkeleton rows={2} cols={8} />
      ) : rows.length === 0 ? (
        <EmptyState message="No runs yet. Run .\venv\Scripts\python.exe eval/run_scenario.py to compare against default-scheduler." />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-[13px]">
            <thead className="border-b border-border text-[12px] text-text-3">
              <tr>
                <th className="py-2 pr-3 font-semibold">Scheduler</th>
                <th className="py-2 pr-3 text-right font-semibold">Runs</th>
                <th className="py-2 pr-3 text-right font-semibold">CPU util avg</th>
                <th className="py-2 pr-3 text-right font-semibold">Mem util avg</th>
                <th className="py-2 pr-3 text-right font-semibold">Idle cap used</th>
                <th className="py-2 pr-3 text-right font-semibold">Deadline miss</th>
                <th className="py-2 pr-3 text-right font-semibold">Prod latency</th>
                <th className="py-2 pr-3 text-right font-semibold">Reclaim time</th>
                <th className="py-2 text-right font-semibold">Forecast CPU MAE</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((r) => (
                <tr key={r.scheduler} className="h-10 hover:bg-surface-2">
                  <td className="py-1.5 pr-3 font-semibold text-text">{r.scheduler}</td>
                  <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">{r.count}</td>
                  <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">{r.cpuUtil}</td>
                  <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">{r.memUtil}</td>
                  <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">{r.idleUsed}</td>
                  <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">{r.deadlineMiss}</td>
                  <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">{r.latencyMs}</td>
                  <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">{r.reclaimMs}</td>
                  <td className="font-mono-id py-1.5 text-right tabular-nums">{r.cpuMae}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
