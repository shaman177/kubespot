import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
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

export function AuditPage() {
  const [search, setSearch] = useState("");
  const [severity, setSeverity] = useState("");
  const [actor, setActor] = useState("");

  const params = new URLSearchParams();
  if (search.trim()) params.set("q", search.trim());
  if (severity) params.set("severity", severity);
  if (actor) params.set("actor", actor);
  params.set("limit", "150");

  const auditQ = useQuery({
    queryKey: ["audit", search, severity, actor],
    queryFn: () => api.audit(params),
  });

  const items = auditQ.data?.items || [];
  const total = auditQ.data?.total || 0;

  return (
    <div className="space-y-4">
      <PageHeader
        title="Audit log"
        description="Append-only record of scheduling decisions, safety checks, reclamations, and correlation IDs."
        actions={
          <a
            href={`/api/v1/audit/export?${params.toString()}`}
            className="inline-flex h-8 items-center gap-1.5 rounded-sm border border-border-strong bg-surface px-3 text-[13px] text-text hover:bg-surface-2"
          >
            <Download size={14} strokeWidth={1.5} />
            <span>Export CSV</span>
          </a>
        }
      />

      <Panel title="Filter events" subtitle={`${total} matching entries`}>
        <div className="mb-3 flex flex-wrap gap-2">
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search message, entity, or correlation ID..."
            className="h-8 min-w-[240px] flex-1 rounded-sm border border-border-strong bg-surface px-2.5 text-[13px] text-text"
          />
          <select
            aria-label="Filter by severity"
            value={severity}
            onChange={(e) => setSeverity(e.target.value)}
            className="h-8 rounded-sm border border-border-strong bg-surface px-2.5 text-[13px] text-text"
          >
            <option value="">All severities</option>
            <option value="ok">ok</option>
            <option value="info">info</option>
            <option value="warn">warn</option>
            <option value="error">error</option>
          </select>
          <select
            aria-label="Filter by actor"
            value={actor}
            onChange={(e) => setActor(e.target.value)}
            className="h-8 rounded-sm border border-border-strong bg-surface px-2.5 text-[13px] text-text"
          >
            <option value="">All actors</option>
            <option value="scheduler">scheduler</option>
            <option value="reclaimer">reclaimer</option>
            <option value="safety-engine">safety-engine</option>
            <option value="adk-agent">adk-agent</option>
          </select>
        </div>

        {auditQ.isError && (
          <ErrorBanner
            message={`Failed to load audit log: ${(auditQ.error as Error).message}`}
            onRetry={() => auditQ.refetch()}
          />
        )}

        {auditQ.isLoading ? (
          <TableSkeleton rows={6} cols={6} />
        ) : items.length === 0 ? (
          <EmptyState message="No audit entries match the current filters." />
        ) : (
          <div className="max-h-[520px] overflow-auto">
            <table className="w-full border-collapse text-left text-[13px]">
              <thead className="sticky top-0 border-b border-border bg-surface text-[12px] text-text-3">
                <tr>
                  <th className="py-2 pr-3 font-semibold">Time</th>
                  <th className="py-2 pr-3 font-semibold">Severity</th>
                  <th className="py-2 pr-3 font-semibold">Actor</th>
                  <th className="py-2 pr-3 font-semibold">Event</th>
                  <th className="py-2 pr-3 font-semibold">Entity</th>
                  <th className="py-2 pr-3 font-semibold">Message</th>
                  <th className="py-2 font-semibold">Correlation</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {items.map((item) => (
                  <tr key={item.id} className="h-9 hover:bg-surface-2">
                    <td
                      className="whitespace-nowrap py-1.5 pr-3 text-[12px] text-text-3 tabular-nums"
                      title={formatAbsoluteTime(item.created_at)}
                    >
                      {formatRelativeTime(item.created_at)}
                    </td>
                    <td className="py-1.5 pr-3">
                      <StatusBadge label={item.severity} />
                    </td>
                    <td className="font-mono-id py-1.5 pr-3 text-[12px]">{item.actor}</td>
                    <td className="font-mono-id py-1.5 pr-3 text-[12px]">{item.event_type}</td>
                    <td className="font-mono-id py-1.5 pr-3 text-[12px]">{item.entity_id}</td>
                    <td className="max-w-[360px] truncate py-1.5 pr-3" title={item.message}>
                      {item.message}
                    </td>
                    <td className="font-mono-id py-1.5 text-[12px] text-text-3">
                      {item.correlation_id.slice(0, 8)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </div>
  );
}
