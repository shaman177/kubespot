import { useCallback, useEffect, useState } from "react";
import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, DecisionRecord, TerminalEvent } from "./api/client";
import { ComparisonStrip, PolicyAssistantPanel } from "./components/AssistantAndComparison";
import { AuditTail } from "./components/AuditTail";
import { DecisionDrawer } from "./components/DecisionDrawer";
import { DecisionsAndReclaim } from "./components/DecisionsAndReclaim";
import { DemoStrip } from "./components/DemoStrip";
import { NodesAndForecast } from "./components/NodesAndForecast";
import { SchedulerTerminal } from "./components/SchedulerTerminal";
import { TopBar } from "./components/TopBar";
import { ErrorBanner } from "./components/ui";
import { useEventStream } from "./hooks/useEventStream";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 4000,
      retry: 1,
    },
  },
});

const MAX_TERMINAL_EVENTS = 250;

function mergeTerminalEvents(existing: TerminalEvent[], incoming: TerminalEvent[]): TerminalEvent[] {
  const seen = new Set(existing.map((e) => e.event_id));
  const merged = [...existing];
  for (const item of incoming) {
    if (item.event_id && !seen.has(item.event_id)) {
      seen.add(item.event_id);
      merged.push(item);
    }
  }
  return merged.slice(-MAX_TERMINAL_EVENTS);
}

export function KubeSpotConsole() {
  const qc = useQueryClient();
  const [dark, setDark] = useState(false);
  const [loadMode, setLoadMode] = useState("low");
  const [selectedDecision, setSelectedDecision] = useState<DecisionRecord | null>(null);
  const [auditSearch, setAuditSearch] = useState("");
  const [demoActionError, setDemoActionError] = useState<string | null>(null);
  const [retrainMessage, setRetrainMessage] = useState<string | null>(null);
  const [terminalEvents, setTerminalEvents] = useState<TerminalEvent[]>([]);

  const handleTerminalEvent = useCallback((ev: TerminalEvent) => {
    setTerminalEvents((prev) => mergeTerminalEvents(prev, [ev]));
  }, []);

  const { status: streamStatus, lastEventAt } = useEventStream(handleTerminalEvent);

  const stateQ = useQuery({
    queryKey: ["state"],
    queryFn: api.state,
    refetchInterval: (q) => (q.state.data?.demo?.status === "running" ? 1500 : 5000),
  });

  const evalQ = useQuery({
    queryKey: ["evaluation"],
    queryFn: api.evaluation,
    refetchInterval: 15000,
  });

  const forecastsQ = useQuery({
    queryKey: ["forecasts"],
    queryFn: () => api.forecasts(),
    refetchInterval: 15000,
  });

  const terminalQ = useQuery({
    queryKey: ["terminal"],
    queryFn: () => api.terminal(150),
    refetchInterval: 8000,
  });

  useEffect(() => {
    if (terminalQ.data?.events?.length) {
      setTerminalEvents((prev) => mergeTerminalEvents(prev, terminalQ.data.events));
    }
  }, [terminalQ.data]);

  const evalRunsQ = useQuery({
    queryKey: ["evaluation-runs"],
    queryFn: api.evaluationRuns,
    refetchInterval: 15000,
  });

  const auditQ = useQuery({
    queryKey: ["audit", auditSearch],
    queryFn: () => {
      const params = new URLSearchParams({ limit: "40" });
      if (auditSearch.trim()) params.set("q", auditSearch.trim());
      return api.audit(params);
    },
    refetchInterval: 10000,
  });

  const invalidateAll = () => {
    qc.invalidateQueries({ queryKey: ["state"] });
    qc.invalidateQueries({ queryKey: ["evaluation"] });
    qc.invalidateQueries({ queryKey: ["forecasts"] });
    qc.invalidateQueries({ queryKey: ["terminal"] });
    qc.invalidateQueries({ queryKey: ["audit"] });
    qc.invalidateQueries({ queryKey: ["evaluation-runs"] });
  };

  const runDemoMut = useMutation({
    mutationFn: () => api.demoRun(false, loadMode),
    onMutate: () => setDemoActionError(null),
    onSuccess: () => invalidateAll(),
    onError: (err) => setDemoActionError((err as Error).message),
  });

  const resetDemoMut = useMutation({
    mutationFn: () => api.demoReset(),
    onMutate: () => setDemoActionError(null),
    onSuccess: () => {
      setSelectedDecision(null);
      invalidateAll();
    },
    onError: (err) => setDemoActionError((err as Error).message),
  });

  const retrainMut = useMutation({
    mutationFn: () => api.retrainMl(),
    onMutate: () => setRetrainMessage(null),
    onSuccess: (res) => {
      if (res.status === "trained") {
        setRetrainMessage(
          `Retrained on real data (${res.meta?.model_version || "xgboost"}, split=${res.meta?.split_strategy || "chronological"}).`
        );
      } else if (res.status === "insufficient_samples") {
        setRetrainMessage(
          `Insufficient aligned 5m samples (${res.aligned_samples ?? 0}/${res.required_samples ?? 40}); keeping active model.`
        );
      } else {
        setRetrainMessage(`Retrain status: ${res.status}`);
      }
      qc.invalidateQueries({ queryKey: ["evaluation"] });
    },
    onError: (err) => setRetrainMessage(`Retrain failed: ${(err as Error).message}`),
  });

  const toggleTheme = () => {
    const next = !dark;
    setDark(next);
    document.documentElement.setAttribute("data-theme", next ? "dark" : "light");
  };

  const state = stateQ.data;
  const lastUpdated =
    lastEventAt ||
    state?.updated_at ||
    (stateQ.dataUpdatedAt ? new Date(stateQ.dataUpdatedAt).toISOString() : null);

  return (
    <div className="min-h-screen bg-bg text-text">
      <TopBar
        cluster={state?.cluster}
        services={state?.services}
        streamStatus={streamStatus}
        lastUpdated={lastUpdated}
        dark={dark}
        onToggleTheme={toggleTheme}
        onRefresh={invalidateAll}
        isRefreshing={stateQ.isFetching}
      />

      <main className="mx-auto max-w-[1440px] space-y-6 px-6 py-6">
        {stateQ.isError && (
          <ErrorBanner
            message={`Unable to load cluster state from backend: ${(stateQ.error as Error).message}. Check that the API server is running on port 8080.`}
            onRetry={() => stateQ.refetch()}
          />
        )}

        <DemoStrip
          demo={state?.demo}
          loadMode={loadMode}
          onLoadModeChange={setLoadMode}
          onRun={() => runDemoMut.mutate()}
          onReset={() => resetDemoMut.mutate()}
          isStarting={runDemoMut.isPending}
          isResetting={resetDemoMut.isPending}
          actionError={demoActionError}
        />

        <NodesAndForecast
          nodes={state?.nodes || []}
          isLoading={stateQ.isLoading}
          checks={evalQ.data?.checks || []}
          models={evalQ.data?.models || {}}
          summary={evalQ.data?.summary || state?.evaluation}
          mlMeta={evalQ.data?.ml_meta}
          forecasts={forecastsQ.data?.forecasts || []}
          actuals={forecastsQ.data?.actuals || []}
          onRetrain={() => retrainMut.mutate()}
          isRetraining={retrainMut.isPending}
          retrainMessage={retrainMessage}
        />

        <DecisionsAndReclaim
          decisions={state?.decisions || []}
          actions={state?.actions || []}
          isLoading={stateQ.isLoading}
          selectedDecisionId={selectedDecision?.decision_id || null}
          onSelectDecision={(d) => setSelectedDecision(d)}
        />

        <SchedulerTerminal events={terminalEvents} streamStatus={streamStatus} />

        <PolicyAssistantPanel
          selectedDecisionId={selectedDecision?.decision_id || null}
        />

        <ComparisonStrip
          runs={evalRunsQ.data?.runs || []}
          isLoading={evalRunsQ.isLoading}
        />

        <AuditTail
          items={auditQ.data?.items || []}
          total={auditQ.data?.total || 0}
          isLoading={auditQ.isLoading}
          search={auditSearch}
          onSearchChange={setAuditSearch}
        />
      </main>

      <DecisionDrawer
        decision={selectedDecision}
        onClose={() => setSelectedDecision(null)}
      />
    </div>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <KubeSpotConsole />
    </QueryClientProvider>
  );
}

export default App;
