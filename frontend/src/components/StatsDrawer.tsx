import React, { useEffect, useState } from "react";
import { RefreshCw, X } from "lucide-react";
import type { EngineStats } from "../types";
import { getApiBaseUrl, setApiBaseUrl } from "../utils/api";

interface StatsDrawerProps {
  open: boolean;
  onClose: () => void;
  stats: EngineStats | null;
  onRefresh: () => Promise<void> | void;
}

export const StatsDrawer: React.FC<StatsDrawerProps> = ({
  open,
  onClose,
  stats,
  onRefresh,
}) => {
  const [refreshing, setRefreshing] = useState(false);
  const [endpointInput, setEndpointInput] = useState(getApiBaseUrl);
  const [savedNotice, setSavedNotice] = useState(false);

  useEffect(() => {
    if (!open) return;
    setEndpointInput(getApiBaseUrl());
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      await onRefresh();
    } finally {
      window.setTimeout(() => setRefreshing(false), 300);
    }
  };

  const handleSaveEndpoint = async (e: React.FormEvent) => {
    e.preventDefault();
    setApiBaseUrl(endpointInput);
    setSavedNotice(true);
    window.setTimeout(() => setSavedNotice(false), 1600);
    await handleRefresh();
  };

  const metrics = [
    {
      label: "Indexed pages",
      value: stats?.pages_indexed?.toLocaleString() ?? "0",
    },
    {
      label: "Domains",
      value: stats?.domains_covered?.toLocaleString() ?? "0",
    },
    {
      label: "Frontier queue",
      value: stats?.frontier_pending?.toLocaleString() ?? "0",
    },
    {
      label: "Stored snapshots",
      value: stats?.payloads_stored?.toLocaleString() ?? "0",
    },
  ];

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Index overview"
      className="drawer-overlay fixed inset-0 z-50 backdrop-blur-sm flex justify-end"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="stats-drawer w-full max-w-sm h-full flex flex-col">
        <div className="px-5 h-16 border-b border-line flex items-center justify-between">
          <h2 className="text-sm font-semibold text-ink">Index overview</h2>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={handleRefresh}
              aria-label="Refresh stats"
              className="icon-button"
            >
              <RefreshCw
                className={`w-4 h-4 ${refreshing ? "animate-spin text-accent" : ""}`}
              />
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close panel"
              className="icon-button"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="p-5 space-y-5 flex-1 overflow-y-auto">
          <div className="grid grid-cols-2 gap-3">
            {metrics.map((m) => (
              <div
                key={m.label}
                className="metric-card"
              >
                <div className="text-xs text-muted">{m.label}</div>
                <div className="mt-1.5 text-xl font-semibold text-ink tabular-nums">
                  {m.value}
                </div>
              </div>
            ))}
          </div>

          <div className="metric-card flex items-center justify-between text-xs">
            <span className="text-muted">Gateway status</span>
            <span className="text-ink">
              {stats?.connected === false ? "Disconnected" : "Connected"}
            </span>
          </div>

          <form
            onSubmit={handleSaveEndpoint}
            className="metric-card space-y-2.5"
          >
            <label
              htmlFor="neutron-api-endpoint"
              className="block text-xs text-muted"
            >
              Backend Gateway URL
            </label>
            <input
              id="neutron-api-endpoint"
              type="url"
              value={endpointInput}
              onChange={(e) => setEndpointInput(e.target.value)}
              placeholder="https://neutron-gateway.onrender.com"
              className="control-input"
            />
            <div className="flex items-center justify-between gap-2 pt-1">
              <span className="text-[11px] text-muted">
                {savedNotice ? "Saved" : "Leave blank for same origin"}
              </span>
              <button
                type="submit"
                className="button-primary px-3 py-1.5"
              >
                Apply
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
};
