import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, DecisionRecord } from "../api/client";
import {
  EmptyState,
  ErrorBanner,
  PageHeader,
  Panel,
  StatusBadge,
  TableSkeleton,
} from "../components/ui";
import {
  formatAbsoluteTime,
  formatMb,
  formatPct,
  formatRelativeTime,
  formatScore,
} from "../lib/format";

export function DecisionsPage() {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const decisionsQ = useQuery({ queryKey: ["decisions"], queryFn: () => api.decisions() });
  const decisions = decisionsQ.data?.decisions || [];
  const active: DecisionRecord | undefined =
    decisions.find((d) => d.decision_id === selectedId) || decisions[0];

  const explainMut = useMutation({
    mutationFn: (d: DecisionRecord) =>
      api.askAssistant(
        `Explain why decision ${d.decision_id} for pod ${d.pod_namespace}/${d.pod_name} selected ${d.selected_node || "no node"} with safety verdict ${d.safety_verdict}.`,
        d.decision_id
      ),
  });

  return (
    <div className="space-y-4">
      <PageHeader
        title="Scheduling decisions"
        description="Inspect candidate nodes, filter rejections, weighted score parts, safety validation, and policy explanations."
      />

      {decisionsQ.isError && (
        <ErrorBanner
          message={`Failed to load decisions: ${(decisionsQ.error as Error).message}`}
          onRetry={() => decisionsQ.refetch()}
        />
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <Panel title="Decision history" className="lg:col-span-5">
          {decisionsQ.isLoading ? (
            <TableSkeleton rows={6} cols={4} />
          ) : decisions.length === 0 ? (
            <EmptyState message="No decisions yet. Deploy a pod with schedulerName kubespot." />
          ) : (
            <div className="max-h-[520px] overflow-auto">
              <table className="w-full border-collapse text-left text-[13px]">
                <thead className="sticky top-0 border-b border-border bg-surface text-[12px] text-text-3">
                  <tr>
                    <th className="py-2 pr-2 font-semibold">Pod</th>
                    <th className="py-2 pr-2 font-semibold">Node</th>
                    <th className="py-2 pr-2 font-semibold">Status</th>
                    <th className="py-2 text-right font-semibold">When</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {decisions.map((d) => {
                    const isSelected = active?.decision_id === d.decision_id;
                    return (
                      <tr
                        key={d.decision_id}
                        onClick={() => {
                          setSelectedId(d.decision_id);
                          explainMut.reset();
                        }}
                        className={`h-10 cursor-pointer hover:bg-surface-2 ${
                          isSelected ? "bg-accent-soft" : ""
                        }`}
                      >
                        <td className="font-mono-id py-1.5 pr-2 font-semibold">
                          {d.pod_namespace}/{d.pod_name}
                        </td>
                        <td className="font-mono-id py-1.5 pr-2">{d.selected_node || "—"}</td>
                        <td className="py-1.5 pr-2">
                          <StatusBadge label={d.status} />
                        </td>
                        <td
                          className="py-1.5 text-right text-[12px] text-text-3 tabular-nums"
                          title={formatAbsoluteTime(d.created_at)}
                        >
                          {formatRelativeTime(d.created_at)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Panel>

        <Panel
          title={active ? `Decision ${active.decision_id}` : "Decision inspector"}
          subtitle={
            active
              ? `Correlation ${active.correlation_id} · Tie-break: ${active.tie_break_rule}`
              : undefined
          }
          action={
            active && (
              <button
                type="button"
                onClick={() => explainMut.mutate(active)}
                disabled={explainMut.isPending}
                className="h-8 rounded-sm bg-accent px-3 text-[13px] font-semibold text-white hover:bg-accent-hover disabled:opacity-60"
              >
                {explainMut.isPending ? "Explaining..." : "Ask Policy Assistant"}
              </button>
            )
          }
          className="lg:col-span-7"
        >
          {!active ? (
            <EmptyState message="Select a decision from the table to inspect candidate metrics and filters." />
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2 text-[13px]">
                <StatusBadge label={active.status} />
                <StatusBadge label={active.scoring_mode} />
                <StatusBadge label={`safety: ${active.safety_verdict}`} tone={active.safety_verdict === "approved" ? "ok" : "err"} />
                {active.duration_ms !== null && (
                  <span className="font-mono-id text-[12px] text-text-3 tabular-nums">
                    {active.duration_ms.toFixed(0)} ms
                  </span>
                )}
              </div>

              {active.safety_reason && (
                <p className="text-[13px] text-text-2">{active.safety_reason}</p>
              )}

              <div>
                <h3 className="mb-2 text-[13px] font-semibold text-text">Candidate nodes</h3>
                {active.candidates.length === 0 ? (
                  <EmptyState message="No candidate nodes passed placement filters." />
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full border-collapse text-left text-[13px]">
                      <thead className="border-b border-border text-[12px] text-text-3">
                        <tr>
                          <th className="py-1.5 pr-2 font-semibold">Node</th>
                          <th className="py-1.5 pr-2 text-right font-semibold">CPU now</th>
                          <th className="py-1.5 pr-2 text-right font-semibold">CPU +5m</th>
                          <th className="py-1.5 pr-2 text-right font-semibold">Free RAM</th>
                          <th className="py-1.5 pr-2 text-right font-semibold">Prio / Dead / Fair / Eff / Int</th>
                          <th className="py-1.5 text-right font-semibold">Total</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {active.candidates.map((c) => (
                          <tr
                            key={c.node_name}
                            className={`h-9 ${
                              c.node_name === active.selected_node ? "bg-ok-soft" : ""
                            }`}
                          >
                            <td className="font-mono-id py-1.5 pr-2 font-semibold">{c.node_name}</td>
                            <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">
                              {formatPct(c.cpu_now)}
                            </td>
                            <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">
                              {formatPct(c.predicted_cpu_5m)}
                            </td>
                            <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">
                              {formatMb(c.ram_avail_mb)}
                            </td>
                            <td className="font-mono-id py-1.5 pr-2 text-right text-[12px] tabular-nums text-text-2">
                              {c.score_parts
                                ? `${c.score_parts.priority.toFixed(0)} / ${c.score_parts.deadline.toFixed(0)} / ${c.score_parts.fairness.toFixed(0)} / ${c.score_parts.efficiency.toFixed(0)} / -${c.score_parts.interruption_cost.toFixed(0)}`
                                : "—"}
                            </td>
                            <td className="font-mono-id py-1.5 text-right font-semibold tabular-nums">
                              {formatScore(c.suitability_score)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              {active.filtered_out.length > 0 && (
                <div>
                  <h3 className="mb-1.5 text-[13px] font-semibold text-text">Filtered out</h3>
                  <ul className="space-y-1 text-[13px] text-text-2">
                    {active.filtered_out.map((f) => (
                      <li key={f.node_name} className="font-mono-id text-[12px]">
                        {f.node_name}: {f.reason}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {explainMut.data && (
                <div className="rounded-sm border border-border bg-surface-2 p-3 text-[13px]">
                  <div className="mb-1 flex items-center justify-between text-[12px] text-text-3">
                    <span className="font-semibold text-text">Policy Assistant explanation</span>
                    <StatusBadge label={explainMut.data.engine_used} />
                  </div>
                  <p className="whitespace-pre-wrap text-text">{explainMut.data.answer}</p>
                </div>
              )}
              {explainMut.isError && (
                <ErrorBanner
                  message={`Policy Assistant unavailable: ${(explainMut.error as Error).message}`}
                />
              )}
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
