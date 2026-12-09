import React from "react";
import { AlertCircle, Copy, RefreshCw } from "lucide-react";
import { statusTone } from "../lib/format";

const TONE_CLASSES: Record<string, string> = {
  ok: "bg-ok-soft text-ok",
  warn: "bg-warn-soft text-warn",
  err: "bg-err-soft text-err",
  accent: "bg-accent-soft text-accent",
  unknown: "bg-unknown-soft text-unknown",
};

const DOT_CLASSES: Record<string, string> = {
  ok: "bg-ok",
  warn: "bg-warn",
  err: "bg-err",
  accent: "bg-accent",
  unknown: "bg-unknown",
};

export function StatusBadge({
  label,
  tone,
  tooltip,
}: {
  label: string;
  tone?: "ok" | "warn" | "err" | "accent" | "unknown";
  tooltip?: string;
}) {
  const resolved = tone || statusTone(label);
  return (
    <span
      title={tooltip}
      className={`inline-flex items-center gap-1.5 rounded-[6px] px-2 py-0.5 text-[12px] font-normal leading-4 ${TONE_CLASSES[resolved]}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${DOT_CLASSES[resolved]}`} />
      <span>{label}</span>
    </span>
  );
}

export function Panel({
  title,
  subtitle,
  action,
  children,
  className = "",
}: {
  title: string;
  subtitle?: string;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`rounded-md border border-border bg-surface p-4 ${className}`}
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-[16px] font-semibold leading-5 text-text">{title}</h2>
          {subtitle && (
            <p className="mt-0.5 text-[12px] text-text-3">{subtitle}</p>
          )}
        </div>
        {action && <div>{action}</div>}
      </div>
      {children}
    </section>
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-[20px] font-semibold leading-6 text-text">{title}</h1>
        <p className="mt-1 text-[13px] text-text-2">{description}</p>
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

export function TableSkeleton({ rows = 5, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <div className="space-y-2" aria-label="Loading">
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} className="grid gap-3" style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}>
          {Array.from({ length: cols }).map((__, c) => (
            <div key={c} className="h-7 animate-pulse rounded-sm bg-surface-2" />
          ))}
        </div>
      ))}
    </div>
  );
}

export function EmptyState({
  message,
  action,
}: {
  message: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-sm border border-dashed border-border-strong bg-surface-2 px-4 py-4 text-[13px] text-text-2">
      <span>{message}</span>
      {action}
    </div>
  );
}

export function ErrorBanner({
  message,
  details,
  onRetry,
}: {
  message: string;
  details?: string;
  onRetry?: () => void;
}) {
  const copyDetails = () => {
    navigator.clipboard?.writeText(details || message).catch(() => {});
  };
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center justify-between gap-3 rounded-sm border border-err bg-err-soft px-3 py-2.5 text-[13px] text-err"
    >
      <div className="flex items-center gap-2">
        <AlertCircle size={16} strokeWidth={1.5} />
        <span>{message}</span>
      </div>
      <div className="flex items-center gap-2">
        {details && (
          <button
            type="button"
            onClick={copyDetails}
            className="inline-flex items-center gap-1 rounded-sm border border-border-strong bg-surface px-2.5 py-1 text-[12px] text-text hover:bg-surface-2"
          >
            <Copy size={14} strokeWidth={1.5} />
            <span>Copy details</span>
          </button>
        )}
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="inline-flex items-center gap-1 rounded-sm border border-border-strong bg-surface px-2.5 py-1 text-[12px] text-text hover:bg-surface-2"
          >
            <RefreshCw size={14} strokeWidth={1.5} />
            <span>Retry</span>
          </button>
        )}
      </div>
    </div>
  );
}
