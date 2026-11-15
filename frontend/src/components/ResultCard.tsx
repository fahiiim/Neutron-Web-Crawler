import React, { useState } from "react";
import { Bookmark, BookmarkCheck, BookOpen, Check, Copy, ExternalLink } from "lucide-react";
import type { SearchResult } from "../types";
import type { ReaderTarget } from "./DocumentModal";
import {
  escapeRegex,
  extractHighlightTerms,
  formatRelativeTime,
  safeHttpUrl,
} from "../utils/format";

interface ResultCardProps {
  result: SearchResult;
  index: number;
  query?: string;
  selected?: boolean;
  saved?: boolean;
  onSave: () => void;
  onOpenReader: (target: ReaderTarget) => void;
}

function cleanSnippetText(raw: string): string {
  return raw
    .replace(/\s*\[(?:\d+|citation needed|edit|update)\]/gi, "")
    .replace(/\(\s*\/[^/\n]{2,55}\/(?:\s*(?:ⓘ|listen))?\s*[;,]?\s*/gi, "(")
    .replace(/\(\s*[;,:\s]+/g, "(")
    .replace(/\(\s*\)/g, "")
    .replace(/\s{2,}/g, " ")
    .trim();
}

function renderHighlightedSnippet(text: string, query: string): React.ReactNode {
  const terms = extractHighlightTerms(query);
  if (terms.length === 0) {
    return text;
  }
  const pattern = new RegExp(`\\b(${terms.map(escapeRegex).join("|")})\\w*`, "gi");
  const parts = text.split(pattern);
  if (parts.length === 1) {
    return text;
  }
  return parts.map((part, i) =>
    i % 2 === 1 ? <mark key={i}>{part}</mark> : <React.Fragment key={i}>{part}</React.Fragment>,
  );
}

export const ResultCard: React.FC<ResultCardProps> = ({
  result,
  index,
  query = "",
  selected = false,
  saved = false,
  onSave,
  onOpenReader,
}) => {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(result.url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard may be blocked on insecure origins
    }
  };

  let displayUrl = result.url;
  try {
    const parsed = new URL(result.url);
    const path = parsed.pathname === "/" ? "" : parsed.pathname;
    displayUrl = `${parsed.hostname.replace(/^www\./, "")}${path}`;
  } catch {
    displayUrl = result.url;
  }

  const safeHref = safeHttpUrl(result.url);
  const safeSnippet = cleanSnippetText(result.snippet || "");
  const crawledAge = result.crawled_at ? formatRelativeTime(result.crawled_at) : null;

  return (
    <article
      className={`result-card ${selected ? "result-card-selected" : ""}`}
    >
      <div className="source-line mb-2">
        <span className="result-number">{String(index + 1).padStart(2, "0")}</span>
        <span className="truncate">
          {displayUrl}
        </span>
        {crawledAge && (
          <span className="shrink-0">
            · Fetched {crawledAge}
          </span>
        )}
      </div>

      <h3 className="result-title">
        <a
          href={safeHref}
          target="_blank"
          rel="noreferrer"
          className="text-ink hover:text-accent transition-colors"
        >
          {result.title || result.url}
        </a>
      </h3>

      {safeSnippet && (
        <p className="mt-2 text-sm leading-6 text-muted">
          {renderHighlightedSnippet(safeSnippet, query)}
        </p>
      )}

      {result.highlights && result.highlights.length > 0 && (
        <div className="mt-2 space-y-1">
          {result.highlights.map((hl, i) => (
            <div
              key={i}
              className="result-highlight"
            >
              "{cleanSnippetText(hl)}"
            </div>
          ))}
        </div>
      )}

      {result.subpages && result.subpages.length > 0 && (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
          <span className="text-[10px] font-medium text-muted uppercase tracking-wider mr-1">
            Subpages:
          </span>
          {result.subpages.map((sp, i) => (
            <a
              key={i}
              href={safeHttpUrl(sp.url)}
              target="_blank"
              rel="noreferrer"
              className="subpage-chip"
            >
              <span className="truncate max-w-[200px]">
                {sp.title || sp.url.split("/").pop() || sp.url}
              </span>
              <ExternalLink className="w-2.5 h-2.5 shrink-0" />
            </a>
          ))}
        </div>
      )}

      <div className="mt-3 flex items-center gap-5 text-xs">
        <button
          type="button"
          onClick={() =>
            onOpenReader({
              url: result.url,
              urlHash: result.url_hash,
              title: result.title,
            })
          }
          className="result-action"
        >
          <BookOpen className="w-3.5 h-3.5" />
          <span>Reader</span>
        </button>

        <button type="button" onClick={onSave} className={`result-action ${saved ? "result-action-saved" : ""}`}>
          {saved ? <BookmarkCheck className="w-3.5 h-3.5" /> : <Bookmark className="w-3.5 h-3.5" />}
          <span>{saved ? "Saved" : "Save"}</span>
        </button>

        <button
          type="button"
          onClick={handleCopy}
          className="result-action"
        >
          {copied ? (
            <>
              <Check className="w-3.5 h-3.5 text-white" />
              <span className="text-white">Copied</span>
            </>
          ) : (
            <>
              <Copy className="w-3.5 h-3.5" />
              <span>Copy link</span>
            </>
          )}
        </button>

        <a
          href={safeHref}
          target="_blank"
          rel="noreferrer"
          className="result-action"
        >
          <span>Open</span>
          <ExternalLink className="w-3 h-3" />
        </a>
      </div>
    </article>
  );
};
