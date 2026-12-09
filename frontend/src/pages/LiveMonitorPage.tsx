import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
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
  formatCores,
  formatMb,
  formatPct,
  formatRelativeTime,
  formatScore,
} from "../lib/format";

export function LiveMonitorPage() {
  const [nsFilter, setNsFilter] = useState("all");
  const nodesQ = useQuery({ queryKey: ["nodes"], queryFn: api.nodes });
  const podsQ = useQuery({ queryKey: ["pods"], queryFn: api.pods });
  const eventsQ = useQuery({ queryKey: ["events"], queryFn: () => api.events(30) });
  const decisionsQ = useQuery({ queryKey: ["decisions"], queryFn: () => api.decisions() });

  const nodes = nodesQ.data?.nodes || [];
  const allPods = podsQ.data?.pods || [];
  const namespaces = ["all", ...Array.from(new Set(allPods.map((p) => p.namespace))).sort()];
  const pods = allPods.filter((p) => nsFilter === "all" || p.namespace === nsFilter);
  const events = eventsQ.data?.events || [];
  const decisions = (decisionsQ.data?.decisions || []).slice(0, 12);

  return (
    <div className="space-y-4">
      <PageHeader
        title="Live monitor"
        description="Cluster nodes, pods, events, and scheduling feed updated in real time over SSE."
        actions={
          <select
            aria-label="Filter pods by namespace"
            value={nsFilter}
            onChange={(e) => setNsFilter(e.target.value)}
            className="h-8 rounded-sm border border-border-strong bg-surface px-2.5 text-[13px] text-text"
          >
            {namespaces.map((ns) => (
              <option key={ns} value={ns}>
                {ns === "all" ? "All namespaces" : ns}
              </option>
            ))}
          </select>
        }
      />

      {podsQ.isError && (
        <ErrorBanner
          message={`Failed to load cluster state: ${(podsQ.error as Error).message}`}
          onRetry={() => podsQ.refetch()}
        />
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <Panel title="Nodes" subtitle={`${nodes.length} nodes`} className="lg:col-span-5">
          {nodesQ.isLoading ? (
            <TableSkeleton rows={4} cols={4} />
          ) : nodes.length === 0 ? (
            <EmptyState message="No nodes synced from cluster yet." />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-[13px]">
                <thead className="border-b border-border text-[12px] text-text-3">
                  <tr>
                    <th className="py-2 pr-2 font-semibold">Name</th>
                    <th className="py-2 pr-2 font-semibold">Status</th>
                    <th className="py-2 pr-2 text-right font-semibold">CPU</th>
                    <th className="py-2 pr-2 text-right font-semibold">Mem</th>
                    <th className="py-2 text-right font-semibold">Pods</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {nodes.map((n) => (
                    <tr key={n.name} className="h-9 hover:bg-surface-2">
                      <td className="font-mono-id py-1.5 pr-2 font-semibold">{n.name}</td>
                      <td className="py-1.5 pr-2">
                        <StatusBadge label={n.status} />
                      </td>
                      <td
                        className="font-mono-id py-1.5 pr-2 text-right tabular-nums"
                        title={n.metrics?.unavailable_reason || undefined}
                      >
                        {formatPct(n.metrics?.cpu_pct)}
                      </td>
                      <td
                        className="font-mono-id py-1.5 pr-2 text-right tabular-nums"
                        title={n.metrics?.unavailable_reason || undefined}
                      >
                        {formatPct(n.metrics?.memory_pct)}
                      </td>
                      <td className="font-mono-id py-1.5 text-right tabular-nums">{n.pod_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>

        <Panel title="Pods" subtitle={`${pods.length} pods shown`} className="lg:col-span-7">
          {podsQ.isLoading ? (
            <TableSkeleton rows={5} cols={6} />
          ) : pods.length === 0 ? (
            <EmptyState message="No pods match this filter." />
          ) : (
            <div className="max-h-[340px] overflow-auto">
              <table className="w-full border-collapse text-left text-[13px]">
                <thead className="sticky top-0 border-b border-border bg-surface text-[12px] text-text-3">
                  <tr>
                    <th className="py-2 pr-2 font-semibold">Pod</th>
                    <th className="py-2 pr-2 font-semibold">Class</th>
                    <th className="py-2 pr-2 font-semibold">Phase</th>
                    <th className="py-2 pr-2 font-semibold">Node</th>
                    <th className="py-2 pr-2 text-right font-semibold">CPU req</th>
                    <th className="py-2 text-right font-semibold">Mem req</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {pods.map((p) => (
                    <tr key={`${p.namespace}/${p.name}`} className="h-9 hover:bg-surface-2">
                      <td className="font-mono-id max-w-[210px] truncate py-1.5 pr-2" title={`${p.namespace}/${p.name}`}>
                        {p.namespace}/{p.name}
                      </td>
                      <td className="py-1.5 pr-2">
                        <StatusBadge
                          label={p.workload_class}
                          tone={p.workload_class === "critical" ? "accent" : "unknown"}
                        />
                      </td>
                      <td className="py-1.5 pr-2">
                        <StatusBadge label={p.phase} />
                      </td>
                      <td className="font-mono-id py-1.5 pr-2">{p.node_name || "unassigned"}</td>
                      <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">
                        {formatCores(p.cpu_requested_cores)}
                      </td>
                      <td className="font-mono-id py-1.5 text-right tabular-nums">
                        {formatMb(p.memory_requested_mb)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>

        <Panel title="Decision feed" className="lg:col-span-6">
          {decisions.length === 0 ? (
            <EmptyState message="No decisions yet. Deploy a pod with schedulerName kubespot." />
          ) : (
            <div className="divide-y divide-border text-[13px]">
              {decisions.map((d) => (
                <div key={d.decision_id} className="flex items-center justify-between gap-2 py-2">
                  <div className="min-w-0">
                    <div className="font-mono-id truncate text-text">
                      {d.pod_namespace}/{d.pod_name} → {d.selected_node || "none"}
                    </div>
                    <div className="text-[12px] text-text-3">
                      Score {formatScore(d.winning_score)} · {d.scoring_mode} · safety {d.safety_verdict}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <StatusBadge label={d.status} />
                    <span
                      className="text-[12px] text-text-3 tabular-nums"
                      title={formatAbsoluteTime(d.created_at)}
                    >
                      {formatRelativeTime(d.created_at)}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Panel>

        <Panel title="Cluster events" className="lg:col-span-6">
          {events.length === 0 ? (
            <EmptyState message="No Kubernetes events recorded yet." />
          ) : (
            <div className="max-h-[300px] divide-y divide-border overflow-auto text-[13px]">
              {events.map((e) => (
                <div key={e.id} className="py-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono-id text-[12px] font-semibold text-text">
                      {e.involved_object} · {e.reason}
                    </span>
                    <span className="text-[12px] text-text-3 tabular-nums" title={formatAbsoluteTime(e.ts)}>
                      {formatRelativeTime(e.ts)}
                    </span>
                  </div>
                  <p className="mt-0.5 text-[12px] text-text-2">{e.message}</p>
                </div>
              ))}
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
