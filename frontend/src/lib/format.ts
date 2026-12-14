/** Formatting and relative-time utilities adhering to kubespot-ui (sentence case, explicit units). */

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "never";
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "unknown";
  const diffSec = Math.max(0, Math.round((Date.now() - ts) / 1000));
  if (diffSec < 60) return `${diffSec} s ago`;
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} h ago`;
  return `${Math.floor(diffSec / 86400)} d ago`;
}

export function formatAbsoluteTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

export function formatPct(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "no data";
  }
  return `${value.toFixed(1)}%`;
}

export function formatMb(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "no data";
  }
  return `${Math.round(value)} Mi`;
}

export function formatCores(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "no data";
  }
  const milli = Math.round(value * 1000);
  return `${milli} m`;
}

export function formatScore(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  return value.toFixed(1);
}

export function statusTone(
  status: string | null | undefined
): "ok" | "warn" | "err" | "accent" | "unknown" {
  const s = (status || "").toLowerCase();
  if (
    [
      "running",
      "ready",
      "scheduled",
      "approved",
      "executed",
      "evicted",
      "verified",
      "done",
      "completed",
      "ml",
      "real",
      "ok",
      "info",
    ].includes(s)
  ) {
    return "ok";
  }
  if (
    [
      "pending",
      "dry_run",
      "fallback",
      "xgboost_heuristic",
      "heuristic",
      "proposed",
      "validated",
      "synthetic",
      "simulated",
      "partial",
      "warning",
      "warn",
    ].includes(s)
  ) {
    return "warn";
  }
  if (
    [
      "rejected",
      "failed",
      "unschedulable",
      "notready",
      "error",
      "bind_failed",
      "safety_unavailable",
      "timeout",
    ].includes(s)
  ) {
    return "err";
  }
  return "unknown";
}
