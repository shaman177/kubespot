import { Moon, RefreshCw, Sun } from "lucide-react";
import { ServiceHealth } from "../api/client";
import { StreamStatus } from "../hooks/useEventStream";
import { formatAbsoluteTime, formatRelativeTime } from "../lib/format";

const KEY_MODULES = ["postgres", "monitoring", "ml", "safety", "controller", "rag"] as const;

export function TopBar({
  cluster,
  services,
  streamStatus,
  lastUpdated,
  dark,
  onToggleTheme,
  onRefresh,
  isRefreshing,
}: {
  cluster?: { name: string; nodes: number; ready_nodes: number; pods: number };
  services?: Record<string, ServiceHealth>;
  streamStatus: StreamStatus;
  lastUpdated: string | null;
  dark: boolean;
  onToggleTheme: () => void;
  onRefresh: () => void;
  isRefreshing: boolean;
}) {
  const streamTone =
    streamStatus === "live"
      ? "bg-ok-soft text-ok"
      : streamStatus === "connecting"
        ? "bg-unknown-soft text-unknown"
        : "bg-err-soft text-err";

  const streamDot =
    streamStatus === "live"
      ? "bg-ok"
      : streamStatus === "connecting"
        ? "bg-unknown"
        : "bg-err";

  const streamLabel =
    streamStatus === "live"
      ? "Live"
      : streamStatus === "connecting"
        ? "Connecting"
        : "Disconnected, retrying";

  return (
    <header className="sticky top-0 z-20 border-b border-border bg-surface">
      <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-3 px-6 py-2.5">
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-mono-id text-[15px] font-semibold tracking-tight text-text">
            kubespot
          </span>
          <span className="text-text-3">/</span>
          <span className="font-mono-id text-[12px] text-text-2">
            {cluster?.name || "kubespot-cluster"}
          </span>
          {cluster && (
            <span className="rounded-sm bg-surface-2 px-2 py-0.5 text-[12px] text-text-2 tabular-nums">
              {cluster.ready_nodes}/{cluster.nodes} nodes · {cluster.pods} pods
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3 text-[12px]">
          {services && (
            <div className="hidden items-center gap-2 lg:flex" aria-label="Module health">
              {KEY_MODULES.map((mod) => {
                const svc = services[mod];
                const ok = svc?.ok;
                const label = svc?.mode === "embedded" ? `${mod} (embedded)` : mod;
                return (
                  <span
                    key={mod}
                    title={`${label}: ${ok ? "healthy" : svc?.error || "unavailable"}`}
                    className="inline-flex items-center gap-1 rounded-sm border border-border px-2 py-0.5 text-[11px] text-text-2"
                  >
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        svc === undefined ? "bg-unknown" : ok ? "bg-ok" : "bg-err"
                      }`}
                    />
                    <span>{mod}</span>
                  </span>
                );
              })}
            </div>
          )}

          <div
            className={`inline-flex items-center gap-1.5 rounded-sm px-2 py-1 font-normal ${streamTone}`}
            title={
              lastUpdated
                ? `Last updated ${formatAbsoluteTime(lastUpdated)}`
                : "Waiting for initial state"
            }
          >
            <span className={`h-1.5 w-1.5 rounded-full ${streamDot}`} />
            <span>{streamLabel}</span>
            {lastUpdated && (
              <span className="text-text-3 tabular-nums">
                · {formatRelativeTime(lastUpdated)}
              </span>
            )}
          </div>

          <button
            type="button"
            onClick={onRefresh}
            aria-label="Refresh cluster state"
            title="Refresh cluster state"
            className="inline-flex h-7 w-7 items-center justify-center rounded-sm border border-border-strong bg-surface text-text-2 hover:bg-surface-2 hover:text-text"
          >
            <RefreshCw
              size={14}
              strokeWidth={1.5}
              className={isRefreshing ? "animate-spin" : ""}
            />
          </button>

          <button
            type="button"
            onClick={onToggleTheme}
            aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}
            title={dark ? "Switch to light theme" : "Switch to dark theme"}
            className="inline-flex h-7 w-7 items-center justify-center rounded-sm border border-border-strong bg-surface text-text-2 hover:bg-surface-2 hover:text-text"
          >
            {dark ? <Sun size={15} strokeWidth={1.5} /> : <Moon size={15} strokeWidth={1.5} />}
          </button>
        </div>
      </div>
    </header>
  );
}
