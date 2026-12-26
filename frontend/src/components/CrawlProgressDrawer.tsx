import React, { useState } from "react";
import { Check, ChevronDown, Loader2, Minus } from "lucide-react";
import type { CrawlItemStatus } from "../types";

export type { CrawlItemStatus };

interface CrawlProgressDrawerProps {
  active: boolean;
  statusText: string;
  items: CrawlItemStatus[];
}

export const CrawlProgressDrawer: React.FC<CrawlProgressDrawerProps> = ({
  active,
  statusText,
  items,
}) => {
  const [expanded, setExpanded] = useState(false);

  if (!active && items.length === 0) {
    return null;
  }

  const completedCount = items.filter((i) => i.status !== "pending").length;

  return (
    <div className="mb-5">
      <div className="flex items-center justify-between gap-3 text-[15px] text-g-mid">
        <div className="flex items-center gap-2.5 min-w-0">
          {active && <Loader2 className="w-4 h-4 animate-spin text-indigo shrink-0" />}
          <span className="truncate">
            {active
              ? statusText || "Reading live pages…"
              : `Read ${completedCount} live ${completedCount === 1 ? "page" : "pages"}`}
          </span>
        </div>

        {items.length > 0 && (
          <button type="button" onClick={() => setExpanded((prev) => !prev)} aria-expanded={expanded} className="text-button shrink-0">
            {expanded ? "Hide pages" : "Show pages"}
            <ChevronDown className={`transition-transform ${expanded ? "rotate-180" : ""}`} />
          </button>
        )}
      </div>

      {expanded && items.length > 0 && (
        <div className="panel mt-3 space-y-2.5 max-h-64 overflow-y-auto text-[15px]">
          {items.map((item) => (
            <div key={item.url} className="flex items-center justify-between gap-4">
              <div className="flex items-center gap-2.5 min-w-0">
                {item.status === "pending" && <Loader2 className="w-4 h-4 animate-spin text-g-mid shrink-0" />}
                {item.status === "success" && <Check className="w-4 h-4 text-indigo shrink-0" />}
                {(item.status === "blocked" || item.status === "error") && <Minus className="w-4 h-4 text-g-mid shrink-0" />}
                <span className="font-medium shrink-0 max-w-[45%] truncate">{item.domain}</span>
                {item.title && <span className="text-g-mid truncate hidden sm:inline">{item.title}</span>}
              </div>
              <span className="text-sm text-g-mid shrink-0 tabular-nums">
                {item.status === "pending"
                  ? "Reading"
                  : item.durationMs
                    ? `${item.durationMs} ms`
                    : item.status === "blocked"
                      ? "Not allowed"
                      : "Failed"}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
