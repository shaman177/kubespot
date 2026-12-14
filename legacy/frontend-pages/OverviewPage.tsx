import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api/client";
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

export function OverviewPage() {
  const healthQ = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 15000 });
  const nodesQ = useQuery({ queryKey: ["nodes"], queryFn: api.nodes, refetchInterval: 15000 });
  const decisionsQ = useQuery({ queryKey: ["decisions"], queryFn: () => api.decisions(), refetchInterval: 15000 });
  const actionsQ = useQuery({ queryKey: ["actions"], queryFn: () => api.actions("reclaim"), refetchInterval: 15000 });

  const nodes = nodesQ.data?.nodes || [];
  const decisions = (decisionsQ.data?.decisions || []).slice(0, 8);
  const reclamations = (actionsQ.data?.actions || []).slice(0, 6);
  const services = healthQ.data?.services || {};

  return (
    <div className="space-y-4">
      <PageHeader
        title="Cluster overview"
        description="Real-time node utilization vs 5-minute forecasts, recent scheduling placements, and capacity reclamations."
      />

      {nodesQ.isError && (
        <ErrorBanner
          message={`Unable to load cluster nodes: ${(nodesQ.error as Error).message}`}
          onRetry={() => nodesQ.refetch()}
        />
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <Panel
          title="Node current vs predicted load (5 min)"
          subtitle={
            nodes.length
              ? `${nodes.length} nodes tracked, updated ${formatRelativeTime(nodes[0]?.updated_at)}`
              : undefined
          }
          className="lg:col-span-8"
        >
          {nodesQ.isLoading ? (
            <TableSkeleton rows={4} cols={6} />
          ) : nodes.length === 0 ? (
            <EmptyState message="No nodes reported yet. Start the Monitoring service against your kind cluster." />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-[13px]">
                <thead className="sticky top-0 border-b border-border bg-surface text-[12px] text-text-3">
                  <tr>
                    <th className="py-2 pr-3 font-semibold">Node</th>
                    <th className="py-2 pr-3 font-semibold">State</th>
                    <th className="py-2 pr-3 text-right font-semibold">CPU now</th>
                    <th className="py-2 pr-3 text-right font-semibold">CPU +5m</th>
                    <th className="py-2 pr-3 text-right font-semibold">Mem now</th>
                    <th className="py-2 pr-3 text-right font-semibold">Mem +5m</th>
                    <th className="py-2 text-right font-semibold">Spare RAM</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {nodes.map((n) => (
                    <tr key={n.name} className="h-10 hover:bg-surface-2">
                      <td className="font-mono-id py-2 pr-3 font-semibold">{n.name}</td>
                      <td className="py-2 pr-3">
                        <StatusBadge label={n.unschedulable ? "Cordoned" : n.status} tone={n.unschedulable ? "warn" : undefined} />
                      </td>
                      <td
                        className="font-mono-id py-2 pr-3 text-right tabular-nums"
                        title={n.metrics?.unavailable_reason || undefined}
                      >
                        {formatPct(n.metrics?.cpu_pct)}
                      </td>
                      <td className="font-mono-id py-2 pr-3 text-right tabular-nums text-accent">
                        {n.forecast ? (
                          <span className="inline-flex items-center gap-1.5">
                            <span>{formatPct(n.forecast.predicted_cpu_pct)}</span>
                            <StatusBadge label={n.forecast.model_name} />
                          </span>
                        ) : (
                          "no data"
                        )}
                      </td>
                      <td
                        className="font-mono-id py-2 pr-3 text-right tabular-nums"
                        title={n.metrics?.unavailable_reason || undefined}
                      >
                        {formatPct(n.metrics?.memory_pct)}
                      </td>
                      <td className="font-mono-id py-2 pr-3 text-right tabular-nums text-accent">
                        {n.forecast ? formatPct(n.forecast.predicted_memory_pct) : "no data"}
                      </td>
                      <td className="font-mono-id py-2 text-right tabular-nums">
                        {n.forecast ? formatMb(n.forecast.spare_memory_mb) : formatMb(n.metrics?.ram_avail_mb)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>

        <Panel title="Service health" subtitle="Control plane components" className="lg:col-span-4">
          {healthQ.isLoading ? (
            <TableSkeleton rows={5} cols={2} />
          ) : Object.keys(services).length === 0 ? (
            <EmptyState message="Health summary unavailable." />
          ) : (
            <div className="divide-y divide-border text-[13px]">
              {Object.entries(services).map(([name, info]) => (
                <div key={name} className="flex h-9 items-center justify-between">
                  <span className="font-mono-id text-text">{name}</span>
                  <StatusBadge label={info.ok ? "ok" : "error"} />
                </div>
              ))}
            </div>
          )}
        </Panel>

        <Panel
          title="Recent scheduling decisions"
          action={
            <Link to="/decisions" className="text-[12px] font-semibold text-accent hover:underline">
              View all
            </Link>
          }
          className="lg:col-span-7"
        >
          {decisionsQ.isLoading ? (
            <TableSkeleton rows={4} cols={5} />
          ) : decisions.length === 0 ? (
            <EmptyState message="No decisions yet. Deploy a pod with schedulerName kubespot." />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-[13px]">
                <thead className="border-b border-border text-[12px] text-text-3">
                  <tr>
                    <th className="py-2 pr-3 font-semibold">Pod</th>
                    <th className="py-2 pr-3 font-semibold">Status</th>
                    <th className="py-2 pr-3 font-semibold">Node</th>
                    <th className="py-2 pr-3 text-right font-semibold">Score</th>
                    <th className="py-2 pr-3 font-semibold">Mode</th>
                    <th className="py-2 text-right font-semibold">When</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {decisions.map((d) => (
                    <tr key={d.decision_id} className="h-9 hover:bg-surface-2">
                      <td className="font-mono-id py-1.5 pr-3">
                        {d.pod_namespace}/{d.pod_name}
                      </td>
                      <td className="py-1.5 pr-3">
                        <StatusBadge label={d.status} />
                      </td>
                      <td className="font-mono-id py-1.5 pr-3">{d.selected_node || "—"}</td>
                      <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">
                        {formatScore(d.winning_score)}
                      </td>
                      <td className="py-1.5 pr-3">
                        <StatusBadge label={d.scoring_mode} />
                      </td>
                      <td
                        className="py-1.5 text-right text-[12px] text-text-3 tabular-nums"
                        title={formatAbsoluteTime(d.created_at)}
                      >
                        {formatRelativeTime(d.created_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>

        <Panel
          title="Recent reclamations"
          action={
            <Link to="/reclamation" className="text-[12px] font-semibold text-accent hover:underline">
              View timeline
            </Link>
          }
          className="lg:col-span-5"
        >
          {actionsQ.isLoading ? (
            <TableSkeleton rows={4} cols={3} />
          ) : reclamations.length === 0 ? (
            <EmptyState message="No reclamation actions triggered yet." />
          ) : (
            <div className="divide-y divide-border text-[13px]">
              {reclamations.map((a) => (
                <div key={a.action_id} className="flex items-center justify-between gap-2 py-2">
                  <div className="min-w-0">
                    <div className="font-mono-id truncate font-semibold text-text">
                      {a.target_workload}
                    </div>
                    <div className="truncate text-[12px] text-text-3">
                      {a.target_node || "unassigned"} · {a.safety_reason || a.safety_reason_code || "pending"}
                    </div>
                  </div>
                  <StatusBadge label={a.status} />
                </div>
              ))}
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
