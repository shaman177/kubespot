import React, { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { api, AssistantResponse } from "../api/client";
import { ErrorBanner, PageHeader, Panel, StatusBadge } from "../components/ui";

const PRESETS = [
  "Why was the latest pod placed on its selected node?",
  "What are the minimum CPU and memory reservations?",
  "How does KubeSpot rank reclamation victims?",
  "What happens when the ML forecasting service is unreachable?",
];

export function AssistantPage() {
  const [question, setQuestion] = useState(PRESETS[0]);
  const [history, setHistory] = useState<{ q: string; res: AssistantResponse }[]>([]);

  const askMut = useMutation({
    mutationFn: (q: string) => api.askAssistant(q),
    onSuccess: (res, q) => {
      setHistory((prev) => [{ q, res }, ...prev]);
    },
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!question.trim()) return;
    askMut.mutate(question.trim());
  };

  return (
    <div className="space-y-4">
      <PageHeader
        title="Policy assistant"
        description="Ask questions about scheduling decisions, reclamation order, and safety policies grounded in live cluster state."
      />

      <Panel title="Ask a question" subtitle="Bounded to cluster metrics, forecasts, policy retrieval, and safety-validated proposals">
        <form onSubmit={submit} className="space-y-3">
          <div className="flex flex-wrap gap-2">
            {PRESETS.map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => setQuestion(p)}
                className="rounded-sm border border-border bg-surface-2 px-2.5 py-1 text-[12px] text-text-2 hover:border-border-strong hover:text-text"
              >
                {p}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap gap-2">
            <input
              type="text"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="Ask why a pod landed on a node or which policy applies..."
              className="h-9 min-w-[260px] flex-1 rounded-sm border border-border-strong bg-surface px-3 text-[13px] text-text"
            />
            <button
              type="submit"
              disabled={askMut.isPending}
              className="h-9 rounded-sm bg-accent px-4 text-[13px] font-semibold text-white hover:bg-accent-hover disabled:opacity-60"
            >
              {askMut.isPending ? "Querying..." : "Ask"}
            </button>
          </div>
        </form>

        {askMut.isError && (
          <div className="mt-3">
            <ErrorBanner
              message={`Policy assistant failed: ${(askMut.error as Error).message}`}
              onRetry={() => askMut.mutate(question.trim())}
            />
          </div>
        )}
      </Panel>

      {history.map((item, idx) => (
        <Panel
          key={idx}
          title={item.q}
          action={<StatusBadge label={item.res.engine_used} tone="accent" />}
        >
          <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-text">
            {item.res.answer}
          </p>

          <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-border pt-3 text-[12px] text-text-3">
            <span>
              Live state:{" "}
              <code className="font-mono-id text-text">
                {String(item.res.live_state?.ready_nodes ?? 0)}/
                {String(item.res.live_state?.nodes ?? 0)} nodes,{" "}
                {String(item.res.live_state?.pods ?? 0)} pods
              </code>
            </span>
            {item.res.tool_calls && item.res.tool_calls.length > 0 && (
              <span>
                Tools: <code className="font-mono-id">{item.res.tool_calls.join(", ")}</code>
              </span>
            )}
          </div>

          {item.res.sources.length > 0 && (
            <div className="mt-3 space-y-1.5">
              <div className="text-[12px] font-semibold text-text-2">Retrieved sources</div>
              {item.res.sources.map((s, sIdx) => (
                <div
                  key={sIdx}
                  className="rounded-sm border border-border bg-surface-2 px-3 py-2 text-[12px]"
                >
                  <div className="flex items-center justify-between font-mono-id text-text">
                    <span>{s.source}</span>
                    <span className="text-text-3 tabular-nums">dist {s.distance.toFixed(3)}</span>
                  </div>
                  <p className="mt-1 text-text-2">{s.excerpt}</p>
                </div>
              ))}
            </div>
          )}
        </Panel>
      ))}
    </div>
  );
}
