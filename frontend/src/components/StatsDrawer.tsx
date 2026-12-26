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

  const online = stats !== null && stats.connected !== false;

  const metrics = [
    {
      label: "Indexed pages",
      value: stats?.pages_indexed?.toLocaleString() ?? "–",
    },
    {
      label: "Domains",
      value: stats?.domains_covered?.toLocaleString() ?? "–",
    },
    {
      label: "Pages waiting",
      value: stats?.frontier_pending?.toLocaleString() ?? "–",
    },
    {
      label: "Stored page texts",
      value: stats?.payloads_stored?.toLocaleString() ?? "–",
    },
  ];

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Index overview"
      className="overlay justify-end"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-md h-full bg-white flex flex-col overflow-y-auto">
        <div className="px-6 pt-5 pb-4 flex items-center justify-between">
          <h2 className="section-title">Index overview</h2>
          <div className="flex items-center gap-2">
            <button type="button" onClick={handleRefresh} aria-label="Refresh numbers" className="button button-quiet button-icon">
              <RefreshCw className={refreshing ? "animate-spin" : ""} />
            </button>
            <button type="button" onClick={onClose} aria-label="Close panel" className="button button-quiet button-icon">
              <X />
            </button>
          </div>
        </div>

        <div className="px-6 pb-8 space-y-3 flex-1">
          <div className="grid grid-cols-2 gap-3">
            {metrics.map((m) => (
              <div key={m.label} className="stat">
                <div className="stat-value">{m.value}</div>
                <div className="mt-1.5 text-sm text-g-mid">{m.label}</div>
              </div>
            ))}
          </div>

          <div className="stat flex items-center justify-between text-[15px]">
            <span>Search service</span>
            <span className="inline-flex items-center gap-2 font-medium">
              <span className={`w-2 h-2 rounded-full ${online ? "bg-indigo" : "bg-g-mid"}`} />
              {stats === null ? "No answer yet" : online ? "Connected" : "Disconnected"}
            </span>
          </div>

          <form onSubmit={handleSaveEndpoint} className="pt-6">
            <label htmlFor="neutron-api-endpoint" className="field-label">
              Server address
              <input
                id="neutron-api-endpoint"
                type="url"
                value={endpointInput}
                onChange={(e) => setEndpointInput(e.target.value)}
                placeholder="https://neutron-gateway.onrender.com"
                className="field"
              />
            </label>
            <div className="mt-3 flex items-center justify-between gap-3">
              <span className="text-sm text-g-mid" role="status">{savedNotice ? "Saved" : "Leave empty to use the default server"}</span>
              <button type="submit" className="button button-primary">Apply</button>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
};
