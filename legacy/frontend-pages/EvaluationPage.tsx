import { useQuery } from "@tanstack/react-query";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api, EvaluationRunItem } from "../api/client";
import {
  EmptyState,
  ErrorBanner,
  PageHeader,
  Panel,
  StatusBadge,
  TableSkeleton,
} from "../components/ui";
import { formatPct } from "../lib/format";

function avg(vals: (number | null)[]): number | null {
  const nums = vals.filter((v): v is number => v !== null && !Number.isNaN(v));
  if (!nums.length) return null;
  return nums.reduce((a, b) => a + b, 0) / nums.length;
}

export function EvaluationPage() {
  const runsQ = useQuery({ queryKey: ["evaluation-runs"], queryFn: api.evaluationRuns });
  const runs = runsQ.data?.runs || [];

  const defRuns = runs.filter((r) => r.scheduler_type === "default");
  const ksRuns = runs.filter((r) => r.scheduler_type === "kubespot");

  const compareData = [
    {
      metric: "CPU util (%)",
      default: avg(defRuns.map((r) => r.cpu_util_avg_pct)) ?? 0,
      kubespot: avg(ksRuns.map((r) => r.cpu_util_avg_pct)) ?? 0,
    },
    {
      metric: "Idle used (%)",
      default: avg(defRuns.map((r) => r.idle_capacity_used_pct)) ?? 0,
      kubespot: avg(ksRuns.map((r) => r.idle_capacity_used_pct)) ?? 0,
    },
    {
      metric: "Deadline miss (%)",
      default: avg(defRuns.map((r) => r.deadline_miss_rate)) ?? 0,
      kubespot: avg(ksRuns.map((r) => r.deadline_miss_rate)) ?? 0,
    },
  ];

  const renderMetric = (v: number | null, suffix = "") =>
    v === null ? "—" : `${v.toFixed(1)}${suffix}`;

  return (
    <div className="space-y-4">
      <PageHeader
        title="Scheduler evaluation"
        description="Measured comparison between Kubernetes default-scheduler and KubeSpot across repeated scenario runs."
      />

      {runsQ.isError && (
        <ErrorBanner
          message={`Failed to load evaluation runs: ${(runsQ.error as Error).message}`}
          onRetry={() => runsQ.refetch()}
        />
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <Panel
          title="Default vs KubeSpot averages"
          subtitle="Grey = default-scheduler · Blue = kubespot"
          className="lg:col-span-6"
        >
          {runsQ.isLoading ? (
            <TableSkeleton rows={5} cols={3} />
          ) : runs.length === 0 ? (
            <EmptyState message="No benchmark runs stored yet. Run eval/run_scenario.py to execute 3+ paired runs." />
          ) : (
            <div className="h-[240px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={compareData} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
                  <CartesianGrid vertical={false} stroke="var(--border)" />
                  <XAxis dataKey="metric" tick={{ fontSize: 12, fill: "var(--text-2)" }} />
                  <YAxis unit="%" tick={{ fontSize: 11, fill: "var(--text-3)" }} />
                  <Tooltip formatter={(val: unknown) => `${Number(val).toFixed(1)}%`} />
                  <Bar dataKey="default" name="default-scheduler" fill="var(--border-strong)" isAnimationActive={false} />
                  <Bar dataKey="kubespot" name="kubespot" fill="var(--accent)" isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </Panel>

        <Panel title="Summary across runs" className="lg:col-span-6">
          {runs.length === 0 ? (
            <EmptyState message="Summary metrics appear once evaluation runs are recorded." />
          ) : (
            <table className="w-full border-collapse text-left text-[13px]">
              <thead className="border-b border-border text-[12px] text-text-3">
                <tr>
                  <th className="py-2 pr-2 font-semibold">Metric</th>
                  <th className="py-2 pr-2 text-right font-semibold">default ({defRuns.length})</th>
                  <th className="py-2 text-right font-semibold">kubespot ({ksRuns.length})</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                <tr className="h-9">
                  <td className="py-1.5 pr-2">Avg CPU utilization</td>
                  <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">
                    {formatPct(avg(defRuns.map((r) => r.cpu_util_avg_pct)))}
                  </td>
                  <td className="font-mono-id py-1.5 text-right font-semibold tabular-nums text-accent">
                    {formatPct(avg(ksRuns.map((r) => r.cpu_util_avg_pct)))}
                  </td>
                </tr>
                <tr className="h-9">
                  <td className="py-1.5 pr-2">Idle capacity used</td>
                  <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">
                    {formatPct(avg(defRuns.map((r) => r.idle_capacity_used_pct)))}
                  </td>
                  <td className="font-mono-id py-1.5 text-right font-semibold tabular-nums text-accent">
                    {formatPct(avg(ksRuns.map((r) => r.idle_capacity_used_pct)))}
                  </td>
                </tr>
                <tr className="h-9">
                  <td className="py-1.5 pr-2">Prod scheduling latency</td>
                  <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">
                    {renderMetric(avg(defRuns.map((r) => r.prod_scheduling_latency_ms)), " ms")}
                  </td>
                  <td className="font-mono-id py-1.5 text-right tabular-nums">
                    {renderMetric(avg(ksRuns.map((r) => r.prod_scheduling_latency_ms)), " ms")}
                  </td>
                </tr>
                <tr className="h-9">
                  <td className="py-1.5 pr-2">Reclamation time</td>
                  <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">
                    {renderMetric(avg(defRuns.map((r) => r.reclamation_time_ms)), " ms")}
                  </td>
                  <td className="font-mono-id py-1.5 text-right tabular-nums">
                    {renderMetric(avg(ksRuns.map((r) => r.reclamation_time_ms)), " ms")}
                  </td>
                </tr>
              </tbody>
            </table>
          )}
        </Panel>

        <Panel title="Individual evaluation runs" className="lg:col-span-12">
          {runs.length === 0 ? (
            <EmptyState message="No runs recorded yet." />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-[13px]">
                <thead className="border-b border-border text-[12px] text-text-3">
                  <tr>
                    <th className="py-2 pr-3 font-semibold">Run ID</th>
                    <th className="py-2 pr-3 font-semibold">Scenario</th>
                    <th className="py-2 pr-3 font-semibold">Scheduler</th>
                    <th className="py-2 pr-3 text-right font-semibold">Repeat</th>
                    <th className="py-2 pr-3 text-right font-semibold">CPU util</th>
                    <th className="py-2 pr-3 text-right font-semibold">Mem util</th>
                    <th className="py-2 pr-3 text-right font-semibold">Idle used</th>
                    <th className="py-2 pr-3 text-right font-semibold">Latency</th>
                    <th className="py-2 text-right font-semibold">Reclaim time</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {runs.map((r: EvaluationRunItem) => (
                    <tr key={r.run_id} className="h-9 hover:bg-surface-2">
                      <td className="font-mono-id py-1.5 pr-3">{r.run_id}</td>
                      <td className="py-1.5 pr-3">{r.scenario_name}</td>
                      <td className="py-1.5 pr-3">
                        <StatusBadge
                          label={r.scheduler_type}
                          tone={r.scheduler_type === "kubespot" ? "accent" : "unknown"}
                        />
                      </td>
                      <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">
                        {r.repeat_index}
                      </td>
                      <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">
                        {formatPct(r.cpu_util_avg_pct)}
                      </td>
                      <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">
                        {formatPct(r.mem_util_avg_pct)}
                      </td>
                      <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">
                        {formatPct(r.idle_capacity_used_pct)}
                      </td>
                      <td className="font-mono-id py-1.5 pr-3 text-right tabular-nums">
                        {renderMetric(r.prod_scheduling_latency_ms, " ms")}
                      </td>
                      <td className="font-mono-id py-1.5 text-right tabular-nums">
                        {renderMetric(r.reclamation_time_ms, " ms")}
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
