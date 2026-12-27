import { ActionRecord, DecisionRecord } from "../api/client";
import { formatAbsoluteTime, formatRelativeTime, formatScore } from "../lib/format";
import { EmptyState, Panel, StatusBadge, TableSkeleton } from "./ui";

export function DecisionsAndReclaim({
  decisions,
  actions,
  isLoading,
  selectedDecisionId,
  onSelectDecision,
}: {
  decisions: DecisionRecord[];
  actions: ActionRecord[];
  isLoading: boolean;
  selectedDecisionId: string | null;
  onSelectDecision: (d: DecisionRecord) => void;
}) {
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      <Panel
        title="Scheduling decisions"
        subtitle="Recent placements · click any row to inspect candidates, score parts, and safety verdict"
        className="lg:col-span-7"
      >
        {isLoading ? (
          <TableSkeleton rows={5} cols={6} />
        ) : decisions.length === 0 ? (
          <EmptyState message="No decisions yet. Deploy a pod with schedulerName kubespot-scheduler or click Run demo." />
        ) : (
          <div className="max-h-[340px] overflow-auto">
            <table className="w-full border-collapse text-left text-[12px]">
              <thead className="sticky top-0 border-b border-border bg-surface text-[11px] text-text-3">
                <tr>
                  <th className="py-2 pr-1.5 font-semibold">Pod</th>
                  <th className="py-2 pr-1.5 font-semibold">Selected node</th>
                  <th className="py-2 pr-1.5 font-semibold">Mode</th>
                  <th className="py-2 pr-1.5 text-right font-semibold">Score</th>
                  <th className="py-2 pr-1.5 font-semibold">Status</th>
                  <th className="py-2 text-right font-semibold">When</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {decisions.map((d) => {
                  const isSelected = d.decision_id === selectedDecisionId;
                  return (
                    <tr
                      key={d.decision_id}
                      onClick={() => onSelectDecision(d)}
                      className={`h-10 cursor-pointer hover:bg-surface-2 ${
                        isSelected ? "bg-accent-soft" : ""
                      }`}
                    >
                      <td className="max-w-[155px] py-1.5 pr-1.5">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onSelectDecision(d);
                          }}
                          className="font-mono-id block max-w-full truncate text-left font-semibold text-accent hover:underline"
                          title={`${d.pod_namespace}/${d.pod_name} (${d.decision_id})`}
                        >
                          {d.pod_namespace}/{d.pod_name}
                        </button>
                      </td>
                      <td
                        className="font-mono-id max-w-[140px] truncate py-1.5 pr-1.5 text-text"
                        title={d.selected_node || "unassigned"}
                      >
                        {d.selected_node || "—"}
                      </td>
                      <td className="py-1.5 pr-1.5 whitespace-nowrap">
                        <StatusBadge
                          label={d.scoring_mode}
                          tooltip={
                            d.scoring_mode === "ml"
                              ? "Scored with live ML 5m CPU/memory predictions"
                              : "Fallback heuristic scoring (ML unavailable)"
                          }
                        />
                      </td>
                      <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums text-text">
                        {formatScore(d.winning_score)}
                      </td>
                      <td className="py-1.5 pr-2 whitespace-nowrap">
                        <StatusBadge label={d.status} />
                      </td>
                      <td
                        className="py-1.5 text-right text-[12px] text-text-3 whitespace-nowrap tabular-nums"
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
        title="Reclamation timeline"
        subtitle="Safe evictions when a critical workload cannot fit in current capacity"
        className="lg:col-span-5"
      >
        {isLoading ? (
          <TableSkeleton rows={4} cols={3} />
        ) : actions.length === 0 ? (
          <EmptyState message="No reclamation actions yet. Triggered when a critical pod lacks node capacity." />
        ) : (
          <div className="max-h-[340px] space-y-2.5 overflow-y-auto pr-1">
            {actions.map((a) => (
              <div
                key={a.action_id}
                className="rounded-sm border border-border bg-surface-2 p-3 text-[12px]"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <span
                      className="font-mono-id font-semibold text-text"
                      title={a.action_id}
                    >
                      {a.target_workload}
                    </span>
                    {a.target_node && (
                      <span className="ml-1.5 font-mono-id text-text-3">
                        on {a.target_node}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <StatusBadge label={a.status} />
                    <span
                      className="text-text-3 tabular-nums"
                      title={formatAbsoluteTime(a.updated_at)}
                    >
                      {formatRelativeTime(a.updated_at)}
                    </span>
                  </div>
                </div>

                {a.safety_reason && (
                  <p className="mt-1 text-text-2">{a.safety_reason}</p>
                )}

                {a.timeline && a.timeline.length > 0 && (
                  <ol className="mt-2 flex flex-wrap items-center gap-1.5">
                    {a.timeline.map((t, idx) => (
                      <li
                        key={`${a.action_id}-${t.step}-${idx}`}
                        title={`${formatAbsoluteTime(t.ts)}${t.detail ? ` — ${t.detail}` : ""}`}
                        className="inline-flex items-center gap-1 rounded-sm border border-border bg-surface px-2 py-0.5 text-[11px] text-text-2"
                      >
                        <span className="font-semibold text-text">{t.step}</span>
                        <span className="text-text-3 tabular-nums">
                          {formatRelativeTime(t.ts)}
                        </span>
                      </li>
                    ))}
                  </ol>
                )}
              </div>
            ))}
          </div>
        )}
      </Panel>
    </div>
  );
}
