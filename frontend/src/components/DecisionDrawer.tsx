import { useEffect, useState } from "react";
import { Check, Copy, X } from "lucide-react";
import { DecisionRecord } from "../api/client";
import { formatAbsoluteTime, formatMb, formatPct, formatScore } from "../lib/format";
import { StatusBadge } from "./ui";

export function DecisionDrawer({
  decision,
  onClose,
}: {
  decision: DecisionRecord | null;
  onClose: () => void;
}) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!decision) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [decision, onClose]);

  if (!decision) return null;

  const copySummary = () => {
    navigator.clipboard
      ?.writeText(JSON.stringify(decision, null, 2))
      .then(() => {
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1800);
      })
      .catch(() => {});
  };

  const candidates = [...(decision.candidates || [])].sort(
    (a, b) => (b.suitability_score ?? 0) - (a.suitability_score ?? 0)
  );

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <div
        className="fixed inset-0 bg-black/30"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={`Decision details for ${decision.pod_namespace}/${decision.pod_name}`}
        className="relative z-50 flex h-full w-full max-w-[620px] flex-col border-l border-border-strong bg-surface"
        style={{ boxShadow: "-4px 0 24px rgba(0, 0, 0, 0.12)" }}
      >
        <div className="flex items-start justify-between gap-3 border-b border-border px-4 py-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="font-mono-id truncate text-[16px] font-semibold text-text">
                {decision.pod_namespace}/{decision.pod_name}
              </h2>
              <StatusBadge label={decision.status} />
            </div>
            <div
              className="mt-1 font-mono-id text-[12px] text-text-3"
              title={formatAbsoluteTime(decision.created_at)}
            >
              {decision.decision_id} · {formatAbsoluteTime(decision.created_at)}
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={copySummary}
              className="inline-flex h-8 items-center gap-1.5 rounded-sm border border-border-strong bg-surface px-2.5 text-[12px] text-text hover:bg-surface-2"
            >
              {copied ? <Check size={14} strokeWidth={1.5} /> : <Copy size={14} strokeWidth={1.5} />}
              <span>{copied ? "Copied" : "Copy details"}</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close decision details"
              className="inline-flex h-8 w-8 items-center justify-center rounded-sm border border-border-strong bg-surface text-text-2 hover:bg-surface-2 hover:text-text"
            >
              <X size={16} strokeWidth={1.5} />
            </button>
          </div>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-4 text-[13px]">
          <div className="grid grid-cols-2 gap-3 rounded-sm border border-border bg-surface-2 p-3 sm:grid-cols-[1.45fr_0.75fr_1.05fr_1.1fr]">
            <div>
              <div className="text-[11px] text-text-3">Selected node</div>
              <div
                className="mt-0.5 font-mono-id truncate font-semibold text-text"
                title={decision.selected_node || "none"}
              >
                {decision.selected_node || "none"}
              </div>
            </div>
            <div>
              <div className="text-[11px] text-text-3">Winning score</div>
              <div className="mt-0.5 font-mono-id font-semibold tabular-nums text-text">
                {formatScore(decision.winning_score)}
              </div>
            </div>
            <div>
              <div className="text-[11px] text-text-3">Mode / safety</div>
              <div className="mt-0.5 flex flex-wrap gap-1">
                <StatusBadge label={decision.scoring_mode} />
                <StatusBadge label={decision.safety_verdict} />
              </div>
            </div>
            <div>
              <div className="text-[11px] text-text-3">Latency / tie-break</div>
              <div className="mt-0.5 font-mono-id text-[12px] text-text tabular-nums">
                {decision.duration_ms !== null ? `${decision.duration_ms} ms` : "—"} ·{" "}
                {decision.tie_break_rule}
              </div>
            </div>
          </div>

          {decision.explanation && (
            <div className="rounded-sm border border-border bg-surface p-3 text-text-2">
              <div className="mb-1 text-[12px] font-semibold text-text">Reason</div>
              <p>{decision.explanation}</p>
            </div>
          )}

          {decision.safety_reason && (
            <div className="rounded-sm border border-border bg-surface p-3 text-text-2">
              <div className="mb-1 text-[12px] font-semibold text-text">Safety check</div>
              <p>{decision.safety_reason}</p>
            </div>
          )}

          <div>
            <h3 className="mb-2 text-[14px] font-semibold text-text">
              Candidate nodes ({candidates.length})
            </h3>
            {candidates.length === 0 ? (
              <p className="text-[13px] text-text-3">No nodes passed placement filters.</p>
            ) : (
              <div className="overflow-x-auto rounded-sm border border-border">
                <table className="w-full border-collapse text-left text-[12px]">
                  <thead className="border-b border-border bg-surface-2 text-text-3">
                    <tr>
                      <th className="px-2.5 py-2 font-semibold">Node</th>
                      <th className="px-2 py-2 text-right font-semibold">CPU now</th>
                      <th className="px-2 py-2 text-right font-semibold">Pred 5m</th>
                      <th className="px-2 py-2 text-right font-semibold">Avail Mi</th>
                      <th className="px-2 py-2 text-right font-semibold">Eff</th>
                      <th className="px-2 py-2 text-right font-semibold" title="Node-level pod count distribution">Spread</th>
                      <th className="px-2.5 py-2 text-right font-semibold">Score</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {candidates.map((c) => {
                      const isWinner = c.node_name === decision.selected_node;
                      return (
                        <tr
                          key={c.node_name}
                          className={isWinner ? "bg-accent-soft" : "bg-surface"}
                        >
                          <td className="font-mono-id px-2.5 py-2 font-semibold text-text">
                            {c.node_name}
                          </td>
                          <td className="font-mono-id px-2 py-2 text-right tabular-nums">
                            {formatPct(c.cpu_now)}
                          </td>
                          <td className="font-mono-id px-2 py-2 text-right tabular-nums">
                            {formatPct(c.predicted_cpu_5m)}
                          </td>
                          <td className="font-mono-id px-2 py-2 text-right tabular-nums">
                            {formatMb(c.ram_avail_mb)}
                          </td>
                          <td className="font-mono-id px-2 py-2 text-right tabular-nums">
                            {c.score_parts ? c.score_parts.efficiency.toFixed(1) : "—"}
                          </td>
                          <td className="font-mono-id px-2 py-2 text-right tabular-nums">
                            {c.score_parts ? c.score_parts.fairness.toFixed(1) : "—"}
                          </td>
                          <td className="font-mono-id px-2.5 py-2 text-right font-semibold tabular-nums">
                            {formatScore(c.suitability_score)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div>
            <h3 className="mb-2 text-[14px] font-semibold text-text">
              Filtered out ({decision.filtered_out?.length || 0})
            </h3>
            {!decision.filtered_out || decision.filtered_out.length === 0 ? (
              <p className="text-[13px] text-text-3">No nodes were filtered out.</p>
            ) : (
              <ul className="divide-y divide-border rounded-sm border border-border">
                {decision.filtered_out.map((f) => (
                  <li
                    key={f.node_name}
                    className="flex items-center justify-between gap-3 px-3 py-2 text-[12px]"
                  >
                    <span className="font-mono-id font-semibold text-text">{f.node_name}</span>
                    <span className="text-text-2">{f.reason}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </aside>
    </div>
  );
}
