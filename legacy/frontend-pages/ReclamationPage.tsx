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
import { formatAbsoluteTime, formatRelativeTime } from "../lib/format";

export function ReclamationPage() {
  const actionsQ = useQuery({
    queryKey: ["actions"],
    queryFn: () => api.actions("reclaim"),
  });
  const actions = actionsQ.data?.actions || [];

  return (
    <div className="space-y-4">
      <PageHeader
        title="Capacity reclamation"
        description="End-to-end timeline for each reclamation action: victim ranking, safety validation, Eviction API, and verified release."
      />

      {actionsQ.isError && (
        <ErrorBanner
          message={`Failed to load reclamation actions: ${(actionsQ.error as Error).message}`}
          onRetry={() => actionsQ.refetch()}
        />
      )}

      {actionsQ.isLoading ? (
        <Panel title="Reclamation actions">
          <TableSkeleton rows={5} cols={4} />
        </Panel>
      ) : actions.length === 0 ? (
        <Panel title="Reclamation actions">
          <EmptyState message="No reclamation events yet. Deploy a critical pod when worker nodes are full of interruptible batch pods." />
        </Panel>
      ) : (
        <div className="space-y-3">
          {actions.map((a) => {
            const victims = Array.isArray(a.requested_resources?.victims)
              ? (a.requested_resources.victims as string[])
              : [];
            return (
              <Panel
                key={a.action_id}
                title={`${a.target_workload} on ${a.target_node || "unassigned"}`}
                subtitle={`Action ${a.action_id} · Correlation ${a.correlation_id} · Updated ${formatRelativeTime(a.updated_at)}`}
                action={<StatusBadge label={a.status} />}
              >
                <div className="mb-3 flex flex-wrap items-center gap-3 text-[13px] text-text-2">
                  <span>
                    Source: <code className="font-mono-id text-text">{a.source_component}</code>
                  </span>
                  {victims.length > 0 && (
                    <span>
                      Ranked victims:{" "}
                      <code className="font-mono-id text-text">{victims.join(", ")}</code>
                    </span>
                  )}
                  {a.safety_reason_code && (
                    <span>
                      Safety: <code className="font-mono-id text-text">{a.safety_reason_code}</code>
                      {a.safety_reason ? ` — ${a.safety_reason}` : ""}
                    </span>
                  )}
                </div>

                <ol className="space-y-2 border-l-2 border-border-strong pl-4">
                  {(a.timeline || []).map((step, idx) => (
                    <li key={idx} className="relative text-[13px]">
                      <span className="absolute -left-[21px] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-surface bg-accent" />
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono-id font-semibold text-text">{step.step}</span>
                        <span
                          className="text-[12px] text-text-3 tabular-nums"
                          title={formatAbsoluteTime(step.ts)}
                        >
                          {formatRelativeTime(step.ts)}
                        </span>
                      </div>
                      {step.detail && <p className="text-[12px] text-text-2">{step.detail}</p>}
                    </li>
                  ))}
                </ol>
              </Panel>
            );
          })}
        </div>
      )}
    </div>
  );
}
