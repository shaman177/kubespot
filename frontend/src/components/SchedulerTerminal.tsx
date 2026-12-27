import { useEffect, useMemo, useRef, useState } from "react";
import { Pause, Play, Trash2 } from "lucide-react";
import { TerminalEvent } from "../api/client";
import { StreamStatus } from "../hooks/useEventStream";
import { formatAbsoluteTime } from "../lib/format";
import { EmptyState, Panel } from "./ui";

const CATEGORIES = [
  "ALL",
  "WATCH",
  "FILTER",
  "FORECAST",
  "SCORE",
  "SAFETY",
  "BIND",
  "RECLAIM",
  "EVICT",
  "VERIFY",
  "RESCHEDULE",
  "ERROR",
] as const;

function categoryColor(cat: string): string {
  switch (cat) {
    case "BIND":
    case "VERIFY":
    case "RESCHEDULE":
      return "text-ok";
    case "RECLAIM":
    case "EVICT":
    case "SAFETY":
      return "text-warn";
    case "ERROR":
      return "text-err";
    case "SCORE":
    case "FORECAST":
      return "text-accent";
    default:
      return "text-text-2";
  }
}

export function SchedulerTerminal({
  events,
  streamStatus,
}: {
  events: TerminalEvent[];
  streamStatus: StreamStatus;
}) {
  const [category, setCategory] = useState<string>("ALL");
  const [follow, setFollow] = useState<boolean>(true);
  const [pausedSnapshot, setPausedSnapshot] = useState<TerminalEvent[] | null>(null);
  const [clearedIds, setClearedIds] = useState<Set<string>>(() => new Set());
  const scrollRef = useRef<HTMLDivElement | null>(null);

  const sourceList = follow ? events : (pausedSnapshot ?? events);

  const visibleEvents = useMemo(() => {
    return sourceList
      .filter((e) => !clearedIds.has(e.event_id))
      .filter((e) => (category === "ALL" ? true : e.category === category));
  }, [sourceList, clearedIds, category]);

  useEffect(() => {
    if (!follow || !scrollRef.current) return;
    scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
  }, [visibleEvents, follow]);

  const toggleFollow = () => {
    if (follow) {
      setPausedSnapshot(events);
      setFollow(false);
    } else {
      setPausedSnapshot(null);
      setFollow(true);
    }
  };

  const clearView = () => {
    setClearedIds(new Set(events.map((e) => e.event_id)));
  };

  return (
    <Panel
      title="Scheduler operations terminal"
      subtitle="Live Kubernetes API, scoring, safety, binding, and reclamation stream (audit log unaffected by Clear view)"
      action={
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono-id text-[11px] text-text-3">
            {streamStatus === "live" ? "stream live" : streamStatus}
          </span>
          <label htmlFor="terminal-category-filter" className="sr-only">
            Filter terminal operations
          </label>
          <select
            id="terminal-category-filter"
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            className="h-7 rounded-sm border border-border-strong bg-surface px-2 text-[12px] text-text"
          >
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={toggleFollow}
            className={`inline-flex h-7 items-center gap-1 rounded-sm border px-2.5 text-[12px] ${
              follow
                ? "border-accent bg-accent-soft font-semibold text-accent"
                : "border-border-strong bg-surface text-text hover:bg-surface-2"
            }`}
          >
            {follow ? <Pause size={12} strokeWidth={1.5} /> : <Play size={12} strokeWidth={1.5} />}
            <span>{follow ? "Follow" : "Paused"}</span>
          </button>
          <button
            type="button"
            onClick={clearView}
            title="Clear terminal view locally without deleting audit trail"
            className="inline-flex h-7 items-center gap-1 rounded-sm border border-border-strong bg-surface px-2.5 text-[12px] text-text hover:bg-surface-2"
          >
            <Trash2 size={12} strokeWidth={1.5} />
            <span>Clear view</span>
          </button>
        </div>
      }
    >
      {visibleEvents.length === 0 ? (
        <EmptyState message="No scheduler operations in view. Run demo or deploy a pod with schedulerName kubespot-scheduler." />
      ) : (
        <div
          ref={scrollRef}
          role="log"
          aria-live="polite"
          aria-label="Live scheduler operations log"
          className="font-mono-id max-h-[250px] overflow-y-auto rounded-sm border border-border bg-surface-2 p-2.5 text-[12px] leading-5"
        >
          {visibleEvents.map((ev) => {
            const hhmmss = ev.ts.slice(11, 19) || ev.ts;
            return (
              <div
                key={ev.event_id}
                className="flex flex-wrap items-baseline gap-x-2 border-b border-border/50 py-0.5 last:border-b-0"
              >
                <span className="shrink-0 text-text-3 tabular-nums" title={formatAbsoluteTime(ev.ts)}>
                  [{hhmmss}]
                </span>
                <span className={`w-[88px] shrink-0 font-semibold ${categoryColor(ev.category)}`}>
                  {ev.category}
                </span>
                <span className="shrink-0 text-text" title={`operation: ${ev.operation}`}>
                  {ev.workload}
                </span>
                {ev.node !== "-" && (
                  <span className="shrink-0 text-text-2">@{ev.node}</span>
                )}
                <span className="shrink-0 text-text-3">{ev.operation}</span>
                <span className="shrink-0 font-semibold text-text">[{ev.outcome}]</span>
                <span className="min-w-0 flex-1 truncate text-text-2" title={ev.message}>
                  {ev.message}
                </span>
                {ev.correlation_id !== "-" && (
                  <span className="shrink-0 text-[11px] text-text-3">
                    {ev.correlation_id}
                  </span>
                )}
              </div>
            );
          })}
        </div>
      )}
    </Panel>
  );
}
