import { useMemo, useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ClusterNode, ForecastCheck, ForecastEvaluationSummary, NodeForecast, NodeMetric } from "../api/client";
import { formatAbsoluteTime, formatMb, formatPct } from "../lib/format";
import { EmptyState, Panel, StatusBadge, TableSkeleton } from "./ui";

type ModelMetricsMap = Record<
  string,
  {
    checks: number;
    cpu_mae: number | null;
    cpu_rmse: number | null;
    memory_mae: number | null;
    memory_rmse: number | null;
  }
>;

export function NodesAndForecast({
  nodes,
  isLoading,
  checks,
  models,
  summary,
  forecasts,
  actuals,
}: {
  nodes: ClusterNode[];
  isLoading: boolean;
  checks: ForecastCheck[];
  models: ModelMetricsMap;
  summary?: ForecastEvaluationSummary;
  forecasts: (NodeForecast & { id: number; node_name: string })[];
  actuals: (NodeMetric & { id: number; node_name: string })[];
}) {
  const [selectedNode, setSelectedNode] = useState<string>("");
  const [metricKey, setMetricKey] = useState<"cpu" | "memory">("cpu");

  const workerCount = nodes.filter((n) => !n.roles.includes("control-plane")).length;
  const realChecks = summary?.real_checks ?? 0;
  const totalChecks = summary?.total_checks ?? checks.length;
  const isSyntheticOnly = totalChecks > 0 && realChecks === 0;

  const xgbEntry = useMemo(() => {
    if (models.xgboost) return { name: "xgboost", ...models.xgboost };
    if (models.xgboost_heuristic) return { name: "xgboost_heuristic", ...models.xgboost_heuristic };
    const found = Object.entries(models).find(([k]) => k !== "baseline");
    return found ? { name: found[0], ...found[1] } : null;
  }, [models]);
  const baselineEntry = models.baseline || null;

  const chartData = useMemo(() => {
    const filteredChecks = checks
      .filter((c) => c.model_name !== "baseline")
      .filter((c) => (!selectedNode ? true : c.node_name === selectedNode));

    if (filteredChecks.length > 0) {
      if (selectedNode) {
        return [...filteredChecks]
          .slice(0, 30)
          .reverse()
          .map((c) => ({
            timeLabel: c.evaluated_at.slice(11, 19),
            fullTime: c.evaluated_at,
            node: c.node_name,
            predicted:
              metricKey === "cpu" ? c.predicted_cpu_pct : c.predicted_memory_pct,
            actual: metricKey === "cpu" ? c.actual_cpu_pct : c.actual_memory_pct,
            source: c.source,
          }));
      }
      // Group across nodes by timestamp (second resolution) so "All nodes" plots clean cluster averages
      const buckets = new Map<
        string,
        { fullTime: string; pred: number[]; act: number[]; source: string }
      >();
      for (const c of filteredChecks) {
        const key = c.evaluated_at.slice(0, 19);
        const bucket = buckets.get(key) || {
          fullTime: c.evaluated_at,
          pred: [],
          act: [],
          source: c.source,
        };
        const p = metricKey === "cpu" ? c.predicted_cpu_pct : c.predicted_memory_pct;
        const a = metricKey === "cpu" ? c.actual_cpu_pct : c.actual_memory_pct;
        if (p !== null && p !== undefined) bucket.pred.push(p);
        if (a !== null && a !== undefined) bucket.act.push(a);
        buckets.set(key, bucket);
      }
      return Array.from(buckets.entries())
        .slice(0, 24)
        .reverse()
        .map(([key, b]) => ({
          timeLabel: key.slice(11, 19),
          fullTime: b.fullTime,
          node: "cluster avg",
          predicted:
            b.pred.length > 0
              ? Number((b.pred.reduce((s, v) => s + v, 0) / b.pred.length).toFixed(2))
              : null,
          actual:
            b.act.length > 0
              ? Number((b.act.reduce((s, v) => s + v, 0) / b.act.length).toFixed(2))
              : null,
          source: b.source,
        }));
    }

    const filteredForecasts = forecasts.filter((f) =>
      !selectedNode ? true : f.node_name === selectedNode
    );
    return [...filteredForecasts]
      .slice(0, 24)
      .reverse()
      .map((f) => {
        const match = actuals.find((a) => a.node_name === f.node_name);
        return {
          timeLabel: f.created_at.slice(11, 19),
          fullTime: f.created_at,
          node: f.node_name,
          predicted:
            metricKey === "cpu" ? f.predicted_cpu_pct : f.predicted_memory_pct,
          actual:
            metricKey === "cpu"
              ? (match?.cpu_pct ?? null)
              : (match?.memory_pct ?? null),
          source: f.source,
        };
      });
  }, [checks, forecasts, actuals, selectedNode, metricKey]);

  const formatMetricStat = (val: number | null | undefined) =>
    val === null || val === undefined ? "—" : `${val.toFixed(2)}%`;

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      <Panel
        title="Cluster nodes"
        subtitle={`${nodes.length} nodes (${workerCount} workers) · current metrics vs 5m forecast`}
        className="lg:col-span-6"
      >
        {isLoading ? (
          <TableSkeleton rows={4} cols={6} />
        ) : nodes.length === 0 ? (
          <EmptyState message="No cluster nodes synced yet. Check Kubernetes connectivity and controller logs." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-[13px]">
              <thead className="border-b border-border text-[12px] text-text-3">
                <tr>
                  <th className="py-2 pr-2 font-semibold">Node</th>
                  <th className="py-2 pr-2 font-semibold">Status</th>
                  <th className="py-2 pr-2 text-right font-semibold whitespace-nowrap">CPU now / 5m</th>
                  <th className="py-2 pr-2 text-right font-semibold whitespace-nowrap">Mem now / 5m</th>
                  <th className="py-2 pr-2 text-right font-semibold whitespace-nowrap">Avail Mi</th>
                  <th className="py-2 text-right font-semibold">Pods</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {nodes.map((n) => {
                  const src = n.metrics?.source || n.forecast?.source || "real";
                  const isControlPlane = n.roles.includes("control-plane");
                  return (
                    <tr key={n.name} className="h-10 hover:bg-surface-2">
                      <td className="max-w-[165px] py-1.5 pr-2">
                        <div
                          className="font-mono-id truncate font-semibold text-text"
                          title={`${n.name} (${n.roles || "worker"}, ${n.internal_ip || "no IP"})`}
                        >
                          {n.name}
                        </div>
                        <div className="text-[11px] text-text-3">
                          {isControlPlane ? "control-plane" : "worker"}
                        </div>
                      </td>
                      <td className="py-1.5 pr-2 whitespace-nowrap">
                        <div className="flex items-center gap-1">
                          <StatusBadge
                            label={n.ready ? "Ready" : n.status}
                            tooltip={
                              n.metrics?.unavailable_reason ||
                              `Kubernetes status: ${n.status}`
                            }
                          />
                          {src !== "prometheus" && src !== "real" && (
                            <StatusBadge
                              label={src}
                              tooltip={
                                src === "synthetic"
                                  ? "Synthetic bootstrap telemetry"
                                  : `Fallback telemetry source: ${src}`
                              }
                            />
                          )}
                        </div>
                      </td>
                      <td className="font-mono-id py-1.5 pr-2 text-right whitespace-nowrap tabular-nums">
                        <span className="text-text">{formatPct(n.metrics?.cpu_pct)}</span>
                        <span className="mx-1 text-text-3">/</span>
                        <span className="text-accent">
                          {formatPct(n.forecast?.predicted_cpu_pct)}
                        </span>
                      </td>
                      <td className="font-mono-id py-1.5 pr-2 text-right whitespace-nowrap tabular-nums">
                        <span className="text-text">{formatPct(n.metrics?.memory_pct)}</span>
                        <span className="mx-1 text-text-3">/</span>
                        <span className="text-accent">
                          {formatPct(n.forecast?.predicted_memory_pct)}
                        </span>
                      </td>
                      <td className="font-mono-id py-1.5 pr-2 text-right whitespace-nowrap tabular-nums text-text-2">
                        {formatMb(n.metrics?.ram_avail_mb)}
                      </td>
                      <td className="font-mono-id py-1.5 text-right tabular-nums text-text">
                        {n.pod_count}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <Panel
        title={`Predicted vs actual ${metricKey === "cpu" ? "CPU" : "memory"} (%)`}
        subtitle="Solid dark = measured actual · Dashed blue = 5m predicted"
        action={
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge
              label={`checks ${realChecks > 0 ? realChecks : totalChecks}`}
              tone={isSyntheticOnly ? "warn" : totalChecks > 0 ? "ok" : "unknown"}
              tooltip={
                isSyntheticOnly
                  ? "Synthetic bootstrap checks only; waiting for live evaluation windows."
                  : `${realChecks} real predicted-vs-actual checks (${totalChecks} total)`
              }
            />
            {isSyntheticOnly && (
              <StatusBadge
                label="synthetic"
                tone="warn"
                tooltip="Only synthetic bootstrap checks recorded so far."
              />
            )}
            <select
              aria-label="Filter chart by node"
              value={selectedNode}
              onChange={(e) => setSelectedNode(e.target.value)}
              className="h-7 rounded-sm border border-border-strong bg-surface px-2 text-[12px] text-text"
            >
              <option value="">All nodes</option>
              {nodes.map((n) => (
                <option key={n.name} value={n.name}>
                  {n.name}
                </option>
              ))}
            </select>
            <div className="inline-flex rounded-sm border border-border-strong bg-surface p-0.5 text-[12px]">
              <button
                type="button"
                onClick={() => setMetricKey("cpu")}
                className={`rounded-[4px] px-2 py-0.5 ${
                  metricKey === "cpu"
                    ? "bg-accent-soft font-semibold text-accent"
                    : "text-text-2 hover:text-text"
                }`}
              >
                CPU %
              </button>
              <button
                type="button"
                onClick={() => setMetricKey("memory")}
                className={`rounded-[4px] px-2 py-0.5 ${
                  metricKey === "memory"
                    ? "bg-accent-soft font-semibold text-accent"
                    : "text-text-2 hover:text-text"
                }`}
              >
                Mem %
              </button>
            </div>
          </div>
        }
        className="lg:col-span-6"
      >
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-sm border border-border bg-surface-2 px-3 py-1.5 text-[12px] text-text-2">
          <div className="font-mono-id tabular-nums">
            <span className="font-semibold text-text">
              {xgbEntry?.name || "XGBoost"}:
            </span>{" "}
            MAE{" "}
            {formatMetricStat(
              metricKey === "cpu" ? xgbEntry?.cpu_mae : xgbEntry?.memory_mae
            )}{" "}
            · RMSE{" "}
            {formatMetricStat(
              metricKey === "cpu" ? xgbEntry?.cpu_rmse : xgbEntry?.memory_rmse
            )}
          </div>
          <div className="font-mono-id tabular-nums">
            <span className="font-semibold text-text">Baseline:</span> MAE{" "}
            {formatMetricStat(
              metricKey === "cpu" ? baselineEntry?.cpu_mae : baselineEntry?.memory_mae
            )}{" "}
            · RMSE{" "}
            {formatMetricStat(
              metricKey === "cpu" ? baselineEntry?.cpu_rmse : baselineEntry?.memory_rmse
            )}
          </div>
        </div>

        {chartData.length === 0 ? (
          <EmptyState message="No forecast evaluation points yet. Monitoring generates a 5-minute forecast check every 60 seconds." />
        ) : (
          <div className="h-[205px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData} margin={{ top: 6, right: 12, left: -12, bottom: 2 }}>
                <CartesianGrid vertical={false} stroke="var(--border)" />
                <XAxis
                  dataKey="timeLabel"
                  tick={{ fontSize: 11, fill: "var(--text-3)" }}
                  tickLine={false}
                />
                <YAxis
                  domain={[0, 100]}
                  unit="%"
                  tick={{ fontSize: 11, fill: "var(--text-3)" }}
                  tickLine={false}
                />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "var(--surface)",
                    borderColor: "var(--border-strong)",
                    borderRadius: "6px",
                    fontSize: "12px",
                  }}
                  labelFormatter={(label, payload) => {
                    const row = payload?.[0]?.payload as { node?: string; fullTime?: string } | undefined;
                    return row?.fullTime
                      ? `${row.node || ""} · ${formatAbsoluteTime(row.fullTime)}`
                      : String(label);
                  }}
                  formatter={(value: number | string, name: string) => [
                    typeof value === "number" ? `${value.toFixed(1)}%` : String(value),
                    name === "predicted" ? "Predicted (5m)" : "Actual",
                  ]}
                />
                <Line
                  type="monotone"
                  dataKey="actual"
                  stroke="var(--text)"
                  strokeWidth={2}
                  dot={false}
                  isAnimationActive={false}
                  connectNulls
                />
                <Line
                  type="monotone"
                  dataKey="predicted"
                  stroke="var(--accent)"
                  strokeWidth={2}
                  strokeDasharray="4 4"
                  dot={false}
                  isAnimationActive={false}
                  connectNulls
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </Panel>
    </div>
  );
}
