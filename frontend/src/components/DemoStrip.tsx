import { Check, Play, RotateCcw } from "lucide-react";
import { DemoStatus } from "../api/client";
import { ErrorBanner, StatusBadge } from "./ui";

const DEFAULT_STEPS = [
  { step: 1, name: "forecast_capacity", label: "Inspect forecasts & cluster headroom", status: "pending" },
  { step: 2, name: "place_workloads", label: "Place 5 batch & standard workloads", status: "pending" },
  { step: 3, name: "reclaim_critical", label: "Reclaim for 2 critical workloads", status: "pending" },
  { step: 4, name: "reschedule_and_verify", label: "Reschedule batch & verify state", status: "pending" },
];

export function DemoStrip({
  demo,
  loadMode,
  onLoadModeChange,
  onRun,
  onReset,
  isStarting,
  isResetting,
  actionError,
}: {
  demo?: DemoStatus;
  loadMode: string;
  onLoadModeChange: (mode: string) => void;
  onRun: () => void;
  onReset: () => void;
  isStarting: boolean;
  isResetting: boolean;
  actionError: string | null;
}) {
  const status = demo?.status || "idle";
  const isRunning = status === "running" || isStarting;
  const steps = demo?.steps?.length ? demo.steps : DEFAULT_STEPS;
  const message = demo?.message || "Cluster ready. Run demo to start.";
  const critCount = Object.keys(demo?.critical_placements || {}).length;
  const reschedCount = Object.keys(demo?.rescheduled_workloads || {}).length;

  return (
    <section
      aria-label="Demo scenario control"
      className="rounded-md border border-border-strong bg-surface p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-[16px] font-semibold leading-5 text-text">
              KubeSpot operations console
            </h1>
            <StatusBadge
              label={status}
              tone={
                status === "completed"
                  ? "ok"
                  : status === "running"
                    ? "accent"
                    : status === "failed"
                      ? "err"
                      : "unknown"
              }
            />
            {status === "completed" && (
              <span className="font-mono-id rounded-sm border border-border bg-surface-2 px-2 py-0.5 text-[11px] text-text-2 tabular-nums">
                reclaimed: {demo?.verified_reclaim_actions ?? 0} · critical ready: {critCount} · rescheduled: {reschedCount}
              </span>
            )}
          </div>
          <p className="mt-1 text-[13px] text-text-2">{message}</p>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <label htmlFor="demo-load-mode" className="text-[12px] text-text-3">
            CPU load
          </label>
          <select
            id="demo-load-mode"
            value={loadMode}
            onChange={(e) => onLoadModeChange(e.target.value)}
            disabled={isRunning || isResetting}
            title="Controlled CPU duty cycle inside demo pods (none uses pause container)"
            className="h-9 rounded-sm border border-border-strong bg-surface px-2.5 text-[12px] text-text disabled:opacity-50"
          >
            <option value="low">Low duty cycle</option>
            <option value="medium">Medium duty cycle</option>
            <option value="none">Idle (pause)</option>
          </select>
          <button
            type="button"
            onClick={onReset}
            disabled={isRunning || isResetting}
            className="inline-flex h-9 items-center gap-1.5 rounded-sm border border-border-strong bg-surface px-3 text-[13px] font-normal text-text hover:bg-surface-2 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RotateCcw size={15} strokeWidth={1.5} />
            <span>{isResetting ? "Resetting..." : "Reset"}</span>
          </button>
          <button
            type="button"
            onClick={onRun}
            disabled={isRunning || isResetting}
            className="inline-flex h-9 items-center gap-1.5 rounded-sm bg-accent px-4 text-[13px] font-semibold text-white hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
          >
            <Play size={15} strokeWidth={1.5} />
            <span>
              {isRunning
                ? `Running step ${demo?.step || 1}/${demo?.total_steps || 4}`
                : "Run demo"}
            </span>
          </button>
        </div>
      </div>

      <ol className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {steps.map((s) => {
          const isDone = s.status === "done";
          const isActive = s.status === "running";
          const isFailed = s.status === "failed";
          const borderClass = isActive
            ? "border-accent bg-accent-soft"
            : isDone
              ? "border-ok bg-ok-soft"
              : isFailed
                ? "border-err bg-err-soft"
                : "border-border bg-surface-2";
          const numClass = isDone
            ? "bg-ok text-white"
            : isActive
              ? "bg-accent text-white"
              : isFailed
                ? "bg-err text-white"
                : "bg-surface text-text-3 border border-border-strong";

          return (
            <li
              key={s.step}
              className={`flex items-center gap-2.5 rounded-sm border px-3 py-2 text-[12px] ${borderClass}`}
            >
              <span
                className={`inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold tabular-nums ${numClass}`}
              >
                {isDone ? <Check size={12} strokeWidth={2} /> : s.step}
              </span>
              <span className="truncate font-normal text-text" title={s.label}>
                {s.label}
              </span>
            </li>
          );
        })}
      </ol>

      {(actionError || demo?.error) && (
        <div className="mt-3">
          <ErrorBanner
            message={actionError || demo?.error || "Demo action failed"}
            onRetry={onRun}
          />
        </div>
      )}
    </section>
  );
}
