import { useState } from "react";
import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, DecisionRecord } from "./api/client";
import { ComparisonStrip, PolicyAssistantPanel } from "./components/AssistantAndComparison";
import { AuditTail } from "./components/AuditTail";
import { DecisionDrawer } from "./components/DecisionDrawer";
import { DecisionsAndReclaim } from "./components/DecisionsAndReclaim";
import { DemoStrip } from "./components/DemoStrip";
import { NodesAndForecast } from "./components/NodesAndForecast";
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

export function KubeSpotConsole() {
  const qc = useQueryClient();
  const [dark, setDark] = useState(false);
  const [selectedDecision, setSelectedDecision] = useState<DecisionRecord | null>(null);
  const [auditSearch, setAuditSearch] = useState("");
  const [demoActionError, setDemoActionError] = useState<string | null>(null);

  const { status: streamStatus, lastEventAt } = useEventStream();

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
    qc.invalidateQueries({ queryKey: ["audit"] });
    qc.invalidateQueries({ queryKey: ["evaluation-runs"] });
  };

  const runDemoMut = useMutation({
    mutationFn: () => api.demoRun(false),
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
          forecasts={forecastsQ.data?.forecasts || []}
          actuals={forecastsQ.data?.actuals || []}
        />

        <DecisionsAndReclaim
          decisions={state?.decisions || []}
          actions={state?.actions || []}
          isLoading={stateQ.isLoading}
          selectedDecisionId={selectedDecision?.decision_id || null}
          onSelectDecision={(d) => setSelectedDecision(d)}
        />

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
