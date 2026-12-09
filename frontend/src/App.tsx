import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { AssistantPage } from "./pages/AssistantPage";
import { AuditPage } from "./pages/AuditPage";
import { DecisionsPage } from "./pages/DecisionsPage";
import { EvaluationPage } from "./pages/EvaluationPage";
import { ForecastsPage } from "./pages/ForecastsPage";
import { LiveMonitorPage } from "./pages/LiveMonitorPage";
import { NodeLabPage } from "./pages/NodeLabPage";
import { OverviewPage } from "./pages/OverviewPage";
import { ReclamationPage } from "./pages/ReclamationPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5000,
      retry: 1,
    },
  },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Layout>
          <Routes>
            <Route path="/" element={<OverviewPage />} />
            <Route path="/live" element={<LiveMonitorPage />} />
            <Route path="/forecasts" element={<ForecastsPage />} />
            <Route path="/decisions" element={<DecisionsPage />} />
            <Route path="/reclamation" element={<ReclamationPage />} />
            <Route path="/assistant" element={<AssistantPage />} />
            <Route path="/audit" element={<AuditPage />} />
            <Route path="/evaluation" element={<EvaluationPage />} />
            <Route path="/lab" element={<NodeLabPage />} />
          </Routes>
        </Layout>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
export default App;
