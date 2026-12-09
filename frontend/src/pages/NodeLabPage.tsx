import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import {
  EmptyState,
  ErrorBanner,
  PageHeader,
  Panel,
  StatusBadge,
  TableSkeleton,
} from "../components/ui";
import { formatMb, formatPct } from "../lib/format";

export function NodeLabPage() {
  const qc = useQueryClient();
  const [nodeName, setNodeName] = useState("worker-lab-1");
  const [nodeCpu, setNodeCpu] = useState(4);
  const [nodeMem, setNodeMem] = useState(8192);
  const [wlName, setWlName] = useState("batch-sim");
  const [wlCpu, setWlCpu] = useState(0.5);
  const [wlMem, setWlMem] = useState(256);
  const [wlReplicas, setWlReplicas] = useState(2);

  const labQ = useQuery({
    queryKey: ["node-lab"],
    queryFn: api.labState,
    refetchInterval: 4000,
  });

  const invalidate = () => qc.invalidateQueries({ queryKey: ["node-lab"] });

  const createNodeMut = useMutation({
    mutationFn: () =>
      api.labCreateNode({
        name: nodeName,
        cpu_cores: nodeCpu,
        memory_mb: nodeMem,
        labels: { zone: "lab" },
        idle_cpu: 8,
      }),
    onSuccess: invalidate,
  });

  const submitWlMut = useMutation({
    mutationFn: () =>
      api.labSubmitWorkload({
        name: wlName,
        cpu_cores: wlCpu,
        memory_mb: wlMem,
        replicas: wlReplicas,
      }),
    onSuccess: invalidate,
  });

  const cordonMut = useMutation({
    mutationFn: ({ name, cordon }: { name: string; cordon: boolean }) =>
      api.labCordonNode(name, cordon),
    onSuccess: invalidate,
  });

  const deleteNodeMut = useMutation({
    mutationFn: (name: string) => api.labDeleteNode(name),
    onSuccess: invalidate,
  });

  const deleteWlMut = useMutation({
    mutationFn: (id: string) => api.labDeleteWorkload(id),
    onSuccess: invalidate,
  });

  const data = labQ.data;
  const nodes = data?.nodes || [];
  const workloads = data?.workloads || [];
  const events = (data?.events || []).slice(-30);

  const onCreateNode = (e: React.FormEvent) => {
    e.preventDefault();
    createNodeMut.mutate();
  };

  const onSubmitWl = (e: React.FormEvent) => {
    e.preventDefault();
    submitWlMut.mutate();
  };

  return (
    <div className="space-y-4">
      <PageHeader
        title="Node lab"
        description="Simulated capacity model reusing KubeSpot placement filters and scoring."
        actions={
          <StatusBadge
            label="simulated"
            tone="warn"
            tooltip="Simulated capacity. kind cannot add real nodes."
          />
        }
      />

      {labQ.isError && (
        <ErrorBanner
          message={`Node Lab service (:8100) unreachable: ${(labQ.error as Error).message}`}
          onRetry={() => labQ.refetch()}
        />
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <Panel title="Create simulated node" className="lg:col-span-6">
          <form onSubmit={onCreateNode} className="grid grid-cols-3 gap-3 text-[13px]">
            <div>
              <label className="mb-1 block text-[12px] text-text-2">Node name</label>
              <input
                value={nodeName}
                onChange={(e) => setNodeName(e.target.value)}
                className="h-8 w-full rounded-sm border border-border-strong bg-surface px-2.5 font-mono-id"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] text-text-2">CPU cores</label>
              <input
                type="number"
                min={1}
                step={1}
                value={nodeCpu}
                onChange={(e) => setNodeCpu(Number(e.target.value))}
                className="h-8 w-full rounded-sm border border-border-strong bg-surface px-2.5 font-mono-id"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] text-text-2">Memory (Mi)</label>
              <input
                type="number"
                min={512}
                step={512}
                value={nodeMem}
                onChange={(e) => setNodeMem(Number(e.target.value))}
                className="h-8 w-full rounded-sm border border-border-strong bg-surface px-2.5 font-mono-id"
              />
            </div>
            <div className="col-span-3 flex items-center justify-between">
              {createNodeMut.isError && (
                <span className="text-[12px] text-err">
                  {(createNodeMut.error as Error).message}
                </span>
              )}
              <button
                type="submit"
                disabled={createNodeMut.isPending}
                className="ml-auto h-8 rounded-sm bg-accent px-3 text-[13px] font-semibold text-white hover:bg-accent-hover"
              >
                Create node
              </button>
            </div>
          </form>
        </Panel>

        <Panel title="Submit simulated workload" className="lg:col-span-6">
          <form onSubmit={onSubmitWl} className="grid grid-cols-4 gap-3 text-[13px]">
            <div>
              <label className="mb-1 block text-[12px] text-text-2">Workload</label>
              <input
                value={wlName}
                onChange={(e) => setWlName(e.target.value)}
                className="h-8 w-full rounded-sm border border-border-strong bg-surface px-2.5 font-mono-id"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] text-text-2">CPU (cores)</label>
              <input
                type="number"
                min={0.1}
                step={0.1}
                value={wlCpu}
                onChange={(e) => setWlCpu(Number(e.target.value))}
                className="h-8 w-full rounded-sm border border-border-strong bg-surface px-2.5 font-mono-id"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] text-text-2">Mem (Mi)</label>
              <input
                type="number"
                min={64}
                step={64}
                value={wlMem}
                onChange={(e) => setWlMem(Number(e.target.value))}
                className="h-8 w-full rounded-sm border border-border-strong bg-surface px-2.5 font-mono-id"
              />
            </div>
            <div>
              <label className="mb-1 block text-[12px] text-text-2">Replicas</label>
              <input
                type="number"
                min={1}
                max={20}
                value={wlReplicas}
                onChange={(e) => setWlReplicas(Number(e.target.value))}
                className="h-8 w-full rounded-sm border border-border-strong bg-surface px-2.5 font-mono-id"
              />
            </div>
            <div className="col-span-4 flex justify-end">
              <button
                type="submit"
                disabled={submitWlMut.isPending}
                className="h-8 rounded-sm border border-border-strong bg-surface px-3 text-[13px] font-semibold text-text hover:bg-surface-2"
              >
                Submit workload
              </button>
            </div>
          </form>
        </Panel>

        <Panel title="Simulated nodes" className="lg:col-span-6">
          {labQ.isLoading ? (
            <TableSkeleton rows={3} cols={5} />
          ) : nodes.length === 0 ? (
            <EmptyState message="No simulated nodes yet. Create one above." />
          ) : (
            <table className="w-full border-collapse text-left text-[13px]">
              <thead className="border-b border-border text-[12px] text-text-3">
                <tr>
                  <th className="py-2 pr-2 font-semibold">Node</th>
                  <th className="py-2 pr-2 text-right font-semibold">CPU %</th>
                  <th className="py-2 pr-2 text-right font-semibold">Mem %</th>
                  <th className="py-2 pr-2 text-right font-semibold">Pods</th>
                  <th className="py-2 text-right font-semibold">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {nodes.map((n) => (
                  <tr key={n.name} className="h-9">
                    <td className="font-mono-id py-1.5 pr-2 font-semibold">{n.name}</td>
                    <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">
                      {formatPct(n.cpu_percent)}
                    </td>
                    <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">
                      {formatPct(n.memory_percent)}
                    </td>
                    <td className="font-mono-id py-1.5 pr-2 text-right tabular-nums">{n.pods}</td>
                    <td className="py-1.5 text-right">
                      <div className="inline-flex gap-1.5">
                        <button
                          type="button"
                          onClick={() =>
                            cordonMut.mutate({ name: n.name, cordon: !n.unschedulable })
                          }
                          className="rounded-sm border border-border px-2 py-0.5 text-[12px] hover:bg-surface-2"
                        >
                          {n.unschedulable ? "Uncordon" : "Cordon"}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            if (window.confirm(`Delete simulated node ${n.name}?`)) {
                              deleteNodeMut.mutate(n.name);
                            }
                          }}
                          className="rounded-sm border border-err px-2 py-0.5 text-[12px] text-err hover:bg-err-soft"
                        >
                          Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>

        <Panel title="Simulated allocations" className="lg:col-span-6">
          {workloads.length === 0 ? (
            <EmptyState message="No simulated workloads submitted yet." />
          ) : (
            <table className="w-full border-collapse text-left text-[13px]">
              <thead className="border-b border-border text-[12px] text-text-3">
                <tr>
                  <th className="py-2 pr-2 font-semibold">Workload</th>
                  <th className="py-2 pr-2 font-semibold">Status</th>
                  <th className="py-2 pr-2 font-semibold">Placement</th>
                  <th className="py-2 text-right font-semibold">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {workloads.map((w) => (
                  <tr key={w.id} className="h-9">
                    <td className="font-mono-id py-1.5 pr-2">
                      {w.name} ({w.replicas}× {formatMb(w.memory_mb)})
                    </td>
                    <td className="py-1.5 pr-2">
                      <StatusBadge label={w.status} />
                    </td>
                    <td className="font-mono-id py-1.5 pr-2 text-[12px]">
                      {w.placements.map((p) => p.node).join(", ") || "—"}
                    </td>
                    <td className="py-1.5 text-right">
                      <button
                        type="button"
                        onClick={() => deleteWlMut.mutate(w.id)}
                        className="rounded-sm border border-err px-2 py-0.5 text-[12px] text-err hover:bg-err-soft"
                      >
                        Release
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>

        <Panel title="Lab event stream" className="lg:col-span-12">
          {events.length === 0 ? (
            <EmptyState message="No lab events yet." />
          ) : (
            <pre className="max-h-[220px] overflow-auto rounded-sm border border-border bg-surface-2 p-3 font-mono-id text-[12px] text-text">
              {events
                .map(
                  (e) =>
                    `${e.ts.slice(11, 19)} ${e.level.toUpperCase().padEnd(5)} [${e.source}] ${e.message}`
                )
                .join("\n")}
            </pre>
          )}
        </Panel>
      </div>
    </div>
  );
}
