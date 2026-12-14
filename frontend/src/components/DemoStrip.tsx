import { Check, Play, RotateCcw } from "lucide-react";
import { DemoStatus } from "../api/client";
import { ErrorBanner, StatusBadge } from "./ui";

const DEFAULT_STEPS = [
  { step: 1, name: "forecast_capacity", label: "Forecast & spare capacity", status: "pending" },
  { step: 2, name: "place_batch", label: "Place 3 batch pods", status: "pending" },
  { step: 3, name: "reclaim_critical", label: "Reclaim for critical pod", status: "pending" },
  { step: 4, name: "refresh_accuracy", label: "Update accuracy & comparison", status: "pending" },
];

export function DemoStrip({
  demo,
  onRun,
  onReset,
  isStarting,
  isResetting,
  actionError,
}: {
  demo?: DemoStatus;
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
          </div>
          <p className="mt-1 text-[13px] text-text-2">{message}</p>
        </div>

        <div className="flex shrink-0 items-center gap-2">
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
