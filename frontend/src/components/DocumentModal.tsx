import React, { useEffect, useMemo, useRef, useState } from "react";
import { ArrowUpRight, Check, Copy, X } from "lucide-react";
import DOMPurify from "dompurify";
import { marked } from "marked";
import { apiUrl } from "../utils/api";
import { safeHttpUrl } from "../utils/format";

export interface ReaderTarget {
  url: string;
  urlHash?: string | number;
  title?: string;
  markdown?: string;
}

interface DocumentData {
  url_hash?: string;
  url?: string;
  title?: string;
  crawled_at?: string;
  full_markdown?: string;
  source?: string;
}

interface DocumentModalProps {
  target: ReaderTarget | null;
  onClose: () => void;
}

function cleanReaderMarkdown(md: string): string {
  return md
    .replace(/\s*\[(?:\d+|citation needed|edit|update)\]/gi, "")
    .replace(/\[([^\]]+)\]\(#cite_note[^)]+\)/g, "")
    .trim();
}

function renderSafeMarkdownHtml(markdown: string): string {
  const cleaned = cleanReaderMarkdown(markdown);
  if (!cleaned) return "";
  const rawHtml = marked.parse(cleaned, { gfm: true, breaks: true }) as string;
  return DOMPurify.sanitize(rawHtml, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ["style", "script", "iframe", "object", "embed", "form", "input"],
    ALLOWED_URI_REGEXP: /^https?:\/\//i,
  });
}

/** Load a page's stored text. New pages are saved just after the answer is shown, so a page
 * that is not there yet gets a moment, and is then read from the site itself. */
async function loadDocument(target: ReaderTarget, signal: AbortSignal): Promise<DocumentData> {
  for (const wait of [0, 700, 1500]) {
    if (wait) await new Promise((resolve) => window.setTimeout(resolve, wait));
    signal.throwIfAborted();
    const res = await fetch(apiUrl(`/doc/${encodeURIComponent(String(target.urlHash))}`), { signal });
    if (res.ok) return res.json();
    if (res.status !== 404) throw new Error("The page could not be loaded. Please try again.");
  }

  const res = await fetch(apiUrl("/contents"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ urls: [target.url], text: true, livecrawl: "fallback", maxCharacters: 20000 }),
    signal,
  });
  const page = res.ok ? (await res.json())?.results?.[0] : null;
  if (!page?.text) throw new Error("Neutron has no stored copy of this page.");
  return { url: page.url || target.url, title: page.title, full_markdown: page.text };
}

export const DocumentModal: React.FC<DocumentModalProps> = ({
  target,
  onClose,
}) => {
  const [doc, setDoc] = useState<DocumentData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [progress, setProgress] = useState(0);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!target) {
      setDoc(null);
      setError(null);
      return;
    }

    if (target.markdown) {
      setDoc({
        url: target.url,
        title: target.title,
        full_markdown: target.markdown,
        source: "live_import",
      });
      setLoading(false);
      setError(null);
      setProgress(0);
      return;
    }

    if (target.urlHash === undefined || target.urlHash === null || target.urlHash === "") {
      setDoc(null);
      setLoading(false);
      setError("Full cached snapshot unavailable for this source.");
      return;
    }

    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setProgress(0);

    loadDocument(target, controller.signal)
      .then((data) => {
        setDoc(data);
        setLoading(false);
      })
      .catch((err) => {
        if (err?.name === "AbortError") return;
        setError(err?.message || "Failed to load page content");
        setLoading(false);
      });

    return () => controller.abort();
  }, [target]);

  useEffect(() => {
    if (!target) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [target, onClose]);

  const safeHtml = useMemo(
    () => renderSafeMarkdownHtml(doc?.full_markdown || ""),
    [doc?.full_markdown],
  );

  if (!target) return null;

  const markdownContent = doc?.full_markdown || "";
  const resolvedUrl = doc?.url || target.url;
  const safeHref = safeHttpUrl(resolvedUrl);

  let hostLabel = resolvedUrl;
  try {
    hostLabel = new URL(resolvedUrl).hostname.replace(/^www\./, "");
  } catch {
    hostLabel = resolvedUrl;
  }

  const handleScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const max = el.scrollHeight - el.clientHeight;
    setProgress(max > 0 ? Math.min(100, Math.round((el.scrollTop / max) * 100)) : 0);
  };

  const handleCopyMarkdown = async () => {
    if (!markdownContent) return;
    try {
      await navigator.clipboard.writeText(markdownContent);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Ignore clipboard failures
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Reader view"
      className="overlay items-end sm:items-center justify-center sm:p-6"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-full max-w-4xl max-h-[94vh] sm:max-h-[92vh] bg-white rounded-t-[20px] sm:rounded-[20px] flex flex-col overflow-hidden">
        <div className="px-5 sm:px-7 py-4 flex items-center justify-between gap-4">
          <div className="min-w-0">
            <h2 className="text-lg font-medium tracking-tight truncate">{doc?.title || target.title || resolvedUrl}</h2>
            <p className="text-sm text-g-mid truncate">{hostLabel}</p>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button type="button" onClick={handleCopyMarkdown} disabled={!markdownContent} aria-label="Copy text" className="button button-quiet max-sm:w-[42px] max-sm:p-0">
              {copied ? <Check /> : <Copy />}
              <span className="hidden sm:inline">{copied ? "Copied" : "Copy text"}</span>
            </button>
            <a href={safeHref} target="_blank" rel="noreferrer" aria-label="Open original page" className="button button-quiet max-sm:w-[42px] max-sm:p-0">
              <ArrowUpRight />
              <span className="hidden sm:inline">Original</span>
            </a>
            <button type="button" onClick={onClose} aria-label="Close reader" className="button button-quiet button-icon">
              <X />
            </button>
          </div>
        </div>
        <div className="h-[3px] w-full bg-offblue shrink-0">
          <div className="h-full bg-indigo transition-all duration-150" style={{ width: `${progress}%` }} />
        </div>

        <div ref={scrollRef} onScroll={handleScroll} className="flex-1 overflow-y-auto px-5 sm:px-10 py-8 sm:py-12">
          {loading ? (
            <div className="flex items-center gap-3 text-g-mid py-16 justify-center">
              <span className="spinner" /> Loading the page
            </div>
          ) : error ? (
            <div className="py-14 text-center text-g-mid">
              <p>{error}</p>
              <a href={safeHref} target="_blank" rel="noreferrer" className="button button-primary mt-5">
                Open the original page <ArrowUpRight />
              </a>
            </div>
          ) : (
            <div className="markdown-prose" dangerouslySetInnerHTML={{ __html: safeHtml }} />
          )}
        </div>
      </div>
    </div>
  );
};
