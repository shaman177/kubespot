import React, { useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  Bot,
  ChevronLeft,
  ChevronRight,
  Cpu,
  FileSearch,
  FlaskConical,
  GitBranch,
  LayoutGrid,
  Moon,
  RefreshCw,
  ShieldAlert,
  Sun,
} from "lucide-react";
import { api } from "../api/client";
import { useEventStream } from "../hooks/useEventStream";
import { formatAbsoluteTime, formatRelativeTime } from "../lib/format";

const NAV_ITEMS = [
  { to: "/", label: "Overview", icon: LayoutGrid },
  { to: "/live", label: "Live monitor", icon: Activity },
  { to: "/forecasts", label: "Forecasts", icon: Cpu },
  { to: "/decisions", label: "Decisions", icon: GitBranch },
  { to: "/reclamation", label: "Reclamation", icon: ShieldAlert },
  { to: "/assistant", label: "Policy assistant", icon: Bot },
  { to: "/audit", label: "Audit log", icon: FileSearch },
  { to: "/evaluation", label: "Evaluation", icon: BarChart3 },
  { to: "/lab", label: "Node lab", icon: FlaskConical },
];

export function Layout({ children }: { children: React.ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);
  const [dark, setDark] = useState(false);
  const location = useLocation();
  const { status: streamStatus, lastEventAt } = useEventStream();

  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    refetchInterval: 15000,
  });

  const toggleTheme = () => {
    const next = !dark;
    setDark(next);
    document.documentElement.setAttribute("data-theme", next ? "dark" : "light");
  };

  const activeNav = NAV_ITEMS.find((n) => n.to === location.pathname) || NAV_ITEMS[0];
  const cluster = healthQuery.data?.cluster;
  const lastUpdateStr = lastEventAt || (healthQuery.dataUpdatedAt ? new Date(healthQuery.dataUpdatedAt).toISOString() : null);

  return (
    <div className="flex min-h-screen bg-bg text-text">
      <aside
        className={`flex shrink-0 flex-col border-r border-border bg-surface transition-all ${
          collapsed ? "w-[60px]" : "w-[220px]"
        }`}
      >
        <div className="flex h-12 items-center justify-between border-b border-border px-3">
          {!collapsed && (
            <span className="font-mono-id text-[14px] font-semibold tracking-tight text-text">
              kubespot
            </span>
          )}
          <button
            type="button"
            onClick={() => setCollapsed((v) => !v)}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            className="rounded-sm p-1 text-text-2 hover:bg-surface-2 hover:text-text"
          >
            {collapsed ? <ChevronRight size={16} strokeWidth={1.5} /> : <ChevronLeft size={16} strokeWidth={1.5} />}
          </button>
        </div>

        <nav aria-label="Primary navigation" className="flex-1 space-y-1 p-2">
          {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              end={to === "/"}
              className={({ isActive }) =>
                `flex items-center gap-2.5 rounded-sm px-2.5 py-2 text-[13px] transition-colors ${
                  isActive
                    ? "bg-accent-soft font-semibold text-accent"
                    : "text-text-2 hover:bg-surface-2 hover:text-text"
                }`
              }
            >
              <Icon size={16} strokeWidth={1.5} className="shrink-0" />
              {!collapsed && <span className="truncate">{label}</span>}
            </NavLink>
          ))}
        </nav>

        {!collapsed && (
          <div className="border-t border-border p-3 text-[12px] text-text-2">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-text">Cluster</span>
              <span
                className={`inline-block h-2 w-2 rounded-full ${
                  healthQuery.isError ? "bg-err" : cluster?.ready_nodes ? "bg-ok" : "bg-unknown"
                }`}
              />
            </div>
            <div className="mt-1 font-mono-id text-[12px] tabular-nums">
              {cluster
                ? `${cluster.ready_nodes}/${cluster.nodes} nodes, ${cluster.pods} pods`
                : healthQuery.isError
                  ? "Backend unreachable"
                  : "Connecting..."}
            </div>
          </div>
        )}
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center justify-between border-b border-border bg-surface px-6">
          <div className="flex items-center gap-3 text-[13px]">
            <span className="font-semibold text-text">{activeNav.label}</span>
            <span className="text-text-3">/</span>
            <span className="font-mono-id text-[12px] text-text-2">
              {cluster?.name || "kubespot-cluster"}
            </span>
          </div>

          <div className="flex items-center gap-4 text-[12px] text-text-2">
            <span title={formatAbsoluteTime(lastUpdateStr)} className="tabular-nums">
              Updated {formatRelativeTime(lastUpdateStr)}
            </span>

            <span
              className={`inline-flex items-center gap-1.5 rounded-sm px-2 py-0.5 ${
                streamStatus === "live"
                  ? "bg-ok-soft text-ok"
                  : streamStatus === "disconnected"
                    ? "bg-err-soft text-err"
                    : "bg-unknown-soft text-unknown"
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  streamStatus === "live"
                    ? "bg-ok"
                    : streamStatus === "disconnected"
                      ? "bg-err"
                      : "bg-unknown"
                }`}
              />
              <span>
                {streamStatus === "live"
                  ? "Live"
                  : streamStatus === "disconnected"
                    ? "Disconnected, retrying"
                    : "Connecting"}
              </span>
            </span>

            <button
              type="button"
              onClick={() => healthQuery.refetch()}
              aria-label="Refresh cluster status"
              className="rounded-sm border border-border p-1.5 text-text-2 hover:bg-surface-2 hover:text-text"
            >
              <RefreshCw size={14} strokeWidth={1.5} />
            </button>

            <button
              type="button"
              onClick={toggleTheme}
              aria-label="Toggle color theme"
              className="rounded-sm border border-border p-1.5 text-text-2 hover:bg-surface-2 hover:text-text"
            >
              {dark ? <Sun size={14} strokeWidth={1.5} /> : <Moon size={14} strokeWidth={1.5} />}
            </button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex-1 p-6">{children}</main>
      </div>
    </div>
  );
}
