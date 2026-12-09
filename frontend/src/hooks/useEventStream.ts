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

      const invalidateAll = (keys: string[][]) => {
        setLastEventAt(new Date().toISOString());
        for (const k of keys) {
          qc.invalidateQueries({ queryKey: k });
        }
      };

      source.addEventListener("metric", () =>
        invalidateAll([["nodes"], ["forecasts"], ["health"]])
      );
      source.addEventListener("nodes", () => invalidateAll([["nodes"], ["health"]]));
      source.addEventListener("workloads", () => invalidateAll([["pods"], ["nodes"], ["health"]]));
      source.addEventListener("event", () => invalidateAll([["events"]]));
      source.addEventListener("forecast", () => invalidateAll([["forecasts"], ["nodes"]]));
      source.addEventListener("evaluation", () => invalidateAll([["evaluation"]]));
      source.addEventListener("decision", () => invalidateAll([["decisions"], ["audit"], ["health"]]));
      source.addEventListener("action", () => invalidateAll([["actions"], ["audit"]]));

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
