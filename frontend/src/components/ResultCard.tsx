import React, { useState } from "react";
import { ArrowUpRight, Bookmark, BookmarkCheck, BookOpen, Check, Copy } from "lucide-react";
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
  query?: string;
  selected?: boolean;
  saved?: boolean;
  onSave: () => void;
  onOpenReader: (target: ReaderTarget) => void;
}

function cleanSnippetText(raw: string): string {
  return raw
    // Markdown marks left at the start of a quoted line
    .replace(/^\s*(?:[>*|#-]+\s+)+/, "")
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

  let host = result.url;
  let path = "";
  try {
    const parsed = new URL(result.url);
    host = parsed.hostname.replace(/^www\./, "");
    path = parsed.pathname === "/" ? "" : decodeURI(parsed.pathname);
  } catch {
    // Keep the raw address when it cannot be parsed
  }

  const safeHref = safeHttpUrl(result.url);
  const safeSnippet = cleanSnippetText(result.snippet || "");
  const crawledAge = result.crawled_at ? formatRelativeTime(result.crawled_at) : null;
  // A highlight that only repeats the snippet adds nothing
  const quotes = (result.highlights || [])
    .map(cleanSnippetText)
    .filter((quote) => quote && !safeSnippet.includes(quote.replace(/[….]+$/, "")));

  return (
    <article className={`result ${selected ? "result-selected" : ""}`}>
      <div className="min-w-0 flex flex-wrap items-baseline gap-x-2 lg:block lg:pt-1">
        <p className="truncate text-[15px] font-medium">{host}</p>
        <p className="hidden lg:block truncate text-sm text-g-mid" title={path}>{path}</p>
        {crawledAge && <p className="text-sm text-g-mid lg:mt-1">Fetched {crawledAge.toLowerCase()}</p>}
      </div>

      <div className="min-w-0">
        <h3 className="result-title">
          <a href={safeHref} target="_blank" rel="noreferrer">
            {result.title || result.url}
          </a>
        </h3>

        {safeSnippet && <p className="result-snippet mt-2">{renderHighlightedSnippet(safeSnippet, query)}</p>}

        {quotes.length > 0 && (
          <div className="mt-3 space-y-2">
            {quotes.map((quote, i) => (
              <p key={i} className="result-quote">{quote}</p>
            ))}
          </div>
        )}

        {result.subpages && result.subpages.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            {result.subpages.map((sp, i) => (
              <a key={i} href={safeHttpUrl(sp.url)} target="_blank" rel="noreferrer" className="link-chip">
                <span className="truncate">{sp.title || sp.url.split("/").pop() || sp.url}</span>
                <ArrowUpRight className="w-3.5 h-3.5 shrink-0" />
              </a>
            ))}
          </div>
        )}

        <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-2">
          <button
            type="button"
            onClick={() => onOpenReader({ url: result.url, urlHash: result.url_hash, title: result.title })}
            className="text-button"
          >
            <BookOpen /> Read here
          </button>
          <button type="button" onClick={onSave} className={`text-button ${saved ? "text-button-active" : ""}`} aria-pressed={saved}>
            {saved ? <BookmarkCheck /> : <Bookmark />} {saved ? "Saved" : "Save"}
          </button>
          <button type="button" onClick={handleCopy} className={`text-button ${copied ? "text-button-active" : ""}`}>
            {copied ? <Check /> : <Copy />} {copied ? "Copied" : "Copy link"}
          </button>
          <a href={safeHref} target="_blank" rel="noreferrer" className="text-button">
            <ArrowUpRight /> Open page
          </a>
        </div>
      </div>
    </article>
  );
};
