import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { TerminalEvent } from "../api/client";

export type StreamStatus = "connecting" | "live" | "disconnected";

export function useEventStream(onTerminalEvent?: (ev: TerminalEvent) => void) {
  const qc = useQueryClient();
  const [status, setStatus] = useState<StreamStatus>("connecting");
  const [lastEventAt, setLastEventAt] = useState<string | null>(null);
  const terminalCbRef = useRef(onTerminalEvent);
  terminalCbRef.current = onTerminalEvent;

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
      source.addEventListener("decision", () => invalidate([["state"], ["audit"], ["terminal"]]));
      source.addEventListener("action", () => invalidate([["state"], ["audit"], ["terminal"]]));
      source.addEventListener("terminal", (msg) => {
        setLastEventAt(new Date().toISOString());
        try {
          const raw = JSON.parse((msg as MessageEvent<string>).data) as
            | TerminalEvent
            | { data?: TerminalEvent };
          const ev =
            raw && typeof raw === "object" && "data" in raw && raw.data
              ? raw.data
              : (raw as TerminalEvent);
          if (ev && ev.event_id) {
            terminalCbRef.current?.(ev);
          }
        } catch {
          // ignore malformed payload
        }
      });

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
