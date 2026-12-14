import { useState } from "react";
import { Download } from "lucide-react";
import { AuditItem } from "../api/client";
import { formatAbsoluteTime, formatRelativeTime } from "../lib/format";
import { EmptyState, Panel, StatusBadge, TableSkeleton } from "./ui";

export function AuditTail({
  items,
  total,
  isLoading,
  search,
  onSearchChange,
}: {
  items: AuditItem[];
  total: number;
  isLoading: boolean;
  search: string;
  onSearchChange: (v: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const visible = expanded ? items : items.slice(0, 12);

  return (
    <Panel
      title="Audit tail"
      subtitle={`Structured event log (${total} total) · every scheduling decision, safety check, and eviction is recorded`}
      action={
        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor="audit-search" className="sr-only">
            Filter audit events
          </label>
          <input
            id="audit-search"
            type="search"
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Filter actor, event, entity..."
            className="h-7 w-[200px] rounded-sm border border-border-strong bg-surface px-2.5 text-[12px] text-text placeholder:text-text-3"
          />
          <a
            href="/api/v1/audit/export"
            download
            className="inline-flex h-7 items-center gap-1 rounded-sm border border-border-strong bg-surface px-2.5 text-[12px] text-text hover:bg-surface-2"
          >
            <Download size={13} strokeWidth={1.5} />
            <span>Export CSV</span>
          </a>
        </div>
      }
    >
      {isLoading ? (
        <TableSkeleton rows={5} cols={5} />
      ) : items.length === 0 ? (
        <EmptyState message="No audit entries match the current filter." />
      ) : (
        <>
          <div className="max-h-[300px] overflow-auto">
            <table className="w-full border-collapse text-left text-[13px]">
              <thead className="sticky top-0 border-b border-border bg-surface text-[12px] text-text-3">
                <tr>
                  <th className="py-2 pr-3 font-semibold whitespace-nowrap">When</th>
                  <th className="py-2 pr-3 font-semibold">Actor</th>
                  <th className="py-2 pr-3 font-semibold">Event</th>
                  <th className="py-2 pr-3 font-semibold">Entity</th>
                  <th className="py-2 pr-3 font-semibold">Severity</th>
                  <th className="py-2 font-semibold">Message</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {visible.map((row) => (
                  <tr key={row.id} className="h-9 hover:bg-surface-2">
                    <td
                      className="py-1.5 pr-3 text-[12px] text-text-3 whitespace-nowrap tabular-nums"
                      title={formatAbsoluteTime(row.created_at)}
                    >
                      {formatRelativeTime(row.created_at)}
                    </td>
                    <td className="font-mono-id py-1.5 pr-3 text-[12px] text-text-2 whitespace-nowrap">
                      {row.actor}
                    </td>
                    <td className="font-mono-id py-1.5 pr-3 text-[12px] text-text whitespace-nowrap">
                      {row.event_type}
                    </td>
                    <td
                      className="font-mono-id max-w-[160px] truncate py-1.5 pr-3 text-[12px] text-text-2"
                      title={`${row.entity_type}:${row.entity_id}`}
                    >
                      {row.entity_id}
                    </td>
                    <td className="py-1.5 pr-3 whitespace-nowrap">
                      <StatusBadge label={row.severity} />
                    </td>
                    <td className="max-w-[420px] truncate py-1.5 text-text" title={row.message}>
                      {row.message}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {items.length > 12 && (
            <div className="mt-2 flex justify-end">
              <button
                type="button"
                onClick={() => setExpanded((v) => !v)}
                className="text-[12px] text-accent hover:underline"
              >
                {expanded ? "Show fewer rows" : `Show all ${items.length} rows`}
              </button>
            </div>
          )}
        </>
      )}
    </Panel>
  );
}
