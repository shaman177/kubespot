import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../api/client";
import {
  EmptyState,
  ErrorBanner,
  PageHeader,
  Panel,
  StatusBadge,
  TableSkeleton,
} from "../components/ui";
import { formatAbsoluteTime, formatPct, formatRelativeTime } from "../lib/format";

export function ForecastsPage() {
  const [selectedNode, setSelectedNode] = useState<string>("");
  const nodesQ = useQuery({ queryKey: ["nodes"], queryFn: api.nodes });
  const forecastsQ = useQuery({
    queryKey: ["forecasts", selectedNode],
    queryFn: () => api.forecasts(selectedNode || undefined),
  });
  const evalQ = useQuery({ queryKey: ["evaluation"], queryFn: api.evaluation });

  const nodes = nodesQ.data?.nodes || [];
  const forecasts = forecastsQ.data?.forecasts || [];
  const actuals = forecastsQ.data?.actuals || [];
  const checks = evalQ.data?.checks || [];
  const models = evalQ.data?.models || {};
  const summary = evalQ.data?.summary;

  // Build aligned timeline points for chart
  const chartData = [...forecasts]
    .slice(0, 30)
    .reverse()
    .map((f, idx) => {
      const matchingActual = actuals.find((a) => a.node_name === f.node_name);
      return {
        label: f.created_at.slice(11, 19) || `#${idx + 1}`,
        predicted_cpu: f.predicted_cpu_pct,
        actual_cpu: matchingActual?.cpu_pct ?? null,
        predicted_mem: f.predicted_memory_pct,
        actual_mem: matchingActual?.memory_pct ?? null,
      };
    });

  return (
    <div className="space-y-4">
      <PageHeader
        title="Forecasts and accuracy"
        description="5-minute ahead CPU and memory forecasts per node, baseline vs XGBoost error metrics, and predicted-vs-actual checks."
        actions={
          <select
            aria-label="Filter by node"
            value={selectedNode}
            onChange={(e) => setSelectedNode(e.target.value)}
            className="h-8 rounded-sm border border-border-strong bg-surface px-2.5 text-[13px] text-text"
          >
            <option value="">All nodes</option>
            {nodes.map((n) => (
              <option key={n.name} value={n.name}>
                {n.name}
              </option>
            ))}
          </select>
        }
      />

      {evalQ.isError && (
        <ErrorBanner
          message={`Failed to load forecast evaluation: ${(evalQ.error as Error).message}`}
          onRetry={() => evalQ.refetch()}
        />
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <Panel
          title="Predicted vs actual CPU (%)"
          subtitle="Dashed blue = 5m XGBoost forecast · Solid dark = measured actual"
          className="lg:col-span-8"
        >
          {forecastsQ.isLoading ? (
            <TableSkeleton rows={5} cols={4} />
          ) : chartData.length === 0 ? (
            <EmptyState message="No forecasts recorded yet. Schedule workloads or call ML /predict with record=true." />
          ) : (
            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={chartData} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
                  <CartesianGrid vertical={false} stroke="var(--border)" />
                  <XAxis dataKey="label" tick={{ fontSize: 11, fill: "var(--text-3)" }} />
                  <YAxis
                    domain={[0, 100]}
                    unit="%"
                    tick={{ fontSize: 11, fill: "var(--text-3)" }}
                  />
                  <Tooltip
                    formatter={(value: unknown, name: string) => [
                      value === null ? "no data" : `${Number(value).toFixed(1)}%`,
                      name === "predicted_cpu" ? "Predicted CPU (5m)" : "Actual CPU",
                    ]}
                  />
                  <Line
                    type="monotone"
                    dataKey="predicted_cpu"
                    stroke="var(--accent)"
                    strokeWidth={2}
                    strokeDasharray="5 4"
                    dot={false}
                    isAnimationActive={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="actual_cpu"
                    stroke="var(--text)"
                    strokeWidth={2}
                    dot={false}
                    connectNulls={false}
                    isAnimationActive={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </Panel>

        <Panel
          title="Model comparison (live checks)"
          subtitle={
            summary
              ? `${summary.total_checks} total checks (${summary.real_checks} live)`
              : undefined
          }
          className="lg:col-span-4"
        >
          {evalQ.isLoading ? (
            <TableSkeleton rows={3} cols={4} />
          ) : Object.keys(models).length === 0 ? (
            <EmptyState message="No closed-loop forecast checks yet (requires 5 min horizon)." />
          ) : (
            <table className="w-full border-collapse text-left text-[13px]">
              <thead className="border-b border-border text-[12px] text-text-3">
                <tr>
                  <th className="py-2 pr-2 font-semibold">Model</th>
                  <th className="py-2 pr-2 text-right font-semibold">Checks</th>
                  <th className="py-2 pr-2 text-right font-semibold">CPU MAE</th>
                  <th className="py-2 text-right font-semibold">CPU RMSE</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {Object.entries(models).map(([name, m]) => (
                  <tr key={name} className="h-9">
                    <td className="font-mono-id py-1.5 pr-2 font-semibold">{name}</td>
                    <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">{m.checks}</td>
                    <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">
                      {formatPct(m.cpu_mae)}
                    </td>
                    <td className="font-mono-id py-1.5 text-right tabular-nums">
                      {formatPct(m.cpu_rmse)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>

        <Panel title="Predicted vs actual evaluation checks" className="lg:col-span-12">
          {checks.length === 0 ? (
            <EmptyState message="Closed-loop accuracy checks appear here once 5-minute forecast targets mature." />
          ) : (
            <div className="max-h-[300px] overflow-auto">
              <table className="w-full border-collapse text-left text-[13px]">
                <thead className="sticky top-0 border-b border-border bg-surface text-[12px] text-text-3">
                  <tr>
                    <th className="py-2 pr-3 font-semibold">Node</th>
                    <th className="py-2 pr-3 font-semibold">Model</th>
                    <th className="py-2 pr-3 font-semibold">Source</th>
                    <th className="py-2 pr-3 text-right font-semibold">Pred CPU</th>
                    <th className="py-2 pr-3 text-right font-semibold">Actual CPU</th>
                    <th className="py-2 pr-3 text-right font-semibold">CPU error</th>
                    <th className="py-2 pr-3 text-right font-semibold">Pred mem</th>
                    <th className="py-2 pr-3 text-right font-semibold">Actual mem</th>
                    <th className="py-2 text-right font-semibold">Evaluated</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {checks.slice(0, 50).map((c) => (
                    <tr key={c.id} className="h-9 hover:bg-surface-2">
                      <td className="font-mono-id py-1.5 pr-3">{c.node_name}</td>
                      <td className="py-1.5 pr-3">
                        <StatusBadge label={c.model_name} />
                      </td>
                      <td className="py-1.5 pr-3">
                        <StatusBadge
                          label={c.source}
                          tooltip={
                            c.source === "synthetic"
                              ? "Generated bootstrap telemetry, not live cluster traffic."
                              : "Measured from live cluster samples."
                          }
                        />
                      </td>
                      <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">
                        {formatPct(c.predicted_cpu_pct)}
                      </td>
                      <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">
                        {formatPct(c.actual_cpu_pct)}
                      </td>
                      <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">
                        {formatPct(c.cpu_abs_error)}
                      </td>
                      <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">
                        {formatPct(c.predicted_memory_pct)}
                      </td>
                      <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">
                        {formatPct(c.actual_memory_pct)}
                      </td>
                      <td
                        className="py-1.5 text-right text-[12px] text-text-3 tabular-nums"
                        title={formatAbsoluteTime(c.evaluated_at)}
                      >
                        {formatRelativeTime(c.evaluated_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
