import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

export type StreamStatus = "connecting" | "live" | "disconnected";

export function useEventStream() {
  const qc = useQueryClient();
  const [status, setStatus] = useState<StreamStatus>("connecting");
  const [lastEventAt, setLastEventAt] = useState<string | null>(null);

  useEffect(() => {
    let closed = false;
    let source: EventSource | null = null;
    let retryTimer: number | undefined;

    const connect = () => {
      if (closed) return;
      setStatus((prev) => (prev === "live" ? "live" : "connecting"));
      source = new EventSource("/api/v1/stream");

      source.addEventListener("connected", () => {
        if (closed) return;
        setStatus("live");
        setLastEventAt(new Date().toISOString());
      });

      const invalidate = (keys: string[][]) => {
        setLastEventAt(new Date().toISOString());
        for (const k of keys) {
          qc.invalidateQueries({ queryKey: k });
        }
      };

      const refreshCore = () =>
        invalidate([["state"], ["evaluation"], ["forecasts"], ["audit"], ["evaluation-runs"]]);

      source.addEventListener("state", refreshCore);
      source.addEventListener("demo-step", () => invalidate([["state"], ["audit"]]));
      source.addEventListener("metric", () => invalidate([["state"], ["forecasts"]]));
      source.addEventListener("nodes", () => invalidate([["state"]]));
      source.addEventListener("workloads", () => invalidate([["state"]]));
      source.addEventListener("forecast", () => invalidate([["state"], ["forecasts"]]));
      source.addEventListener("evaluation", () => invalidate([["state"], ["evaluation"]]));
      source.addEventListener("decision", () => invalidate([["state"], ["audit"]]));
      source.addEventListener("action", () => invalidate([["state"], ["audit"]]));

      source.onerror = () => {
        if (closed) return;
        setStatus("disconnected");
        source?.close();
        retryTimer = window.setTimeout(connect, 3000);
      };
    };

    connect();
    return () => {
      closed = true;
      if (retryTimer) window.clearTimeout(retryTimer);
      source?.close();
    };
  }, [qc]);

  return { status, lastEventAt };
}
