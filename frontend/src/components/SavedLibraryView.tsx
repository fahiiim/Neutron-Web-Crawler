import React, { useMemo, useState } from "react";
import { Bookmark, Download, ExternalLink, FileText, Trash2 } from "lucide-react";
import type { SavedPage } from "../types";
import { safeHttpUrl } from "../utils/format";
import type { ReaderTarget } from "./DocumentModal";

interface SavedLibraryViewProps {
  pages: SavedPage[];
  onUpdate: (url: string, patch: Partial<Pick<SavedPage, "note" | "collection">>) => void;
  onRemove: (url: string) => void;
  onOpenReader: (target: ReaderTarget) => void;
}

function exportMarkdown(pages: SavedPage[]): void {
  const markdown = [
    "# Neutron research library",
    "",
    ...pages.flatMap((page) => [
      `## ${page.title || page.url}`,
      `Collection: ${page.collection} · Saved ${new Date(page.savedAt).toLocaleDateString()}`,
      `Source: ${page.url}`,
      "",
      page.snippet ? `> ${page.snippet}` : "",
      page.note ? `\nNote: ${page.note}` : "",
      "",
    ]),
  ].join("\n");
  const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
  const link = document.createElement("a");
  const objectUrl = URL.createObjectURL(blob);
  link.href = objectUrl;
  link.download = "neutron-research-library.md";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}

function savedPageHost(rawUrl: string): string {
  try {
    return new URL(rawUrl).hostname.replace(/^www\./, "");
  } catch {
    return "Saved page";
  }
}

export const SavedLibraryView: React.FC<SavedLibraryViewProps> = ({
  pages,
  onUpdate,
  onRemove,
  onOpenReader,
}) => {
  const [collectionFilter, setCollectionFilter] = useState("All collections");
  const collections = useMemo(
    () => ["All collections", ...new Set(pages.map((page) => page.collection || "Inbox"))],
    [pages],
  );
  const visiblePages = pages.filter(
    (page) => collectionFilter === "All collections" || page.collection === collectionFilter,
  );

  return (
    <main className="flex-1 w-full px-4 sm:px-6 py-10 sm:py-14">
      <div className="max-w-4xl mx-auto">
        <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-5 mb-8">
          <div>
            <p className="eyebrow mb-2">Your research</p>
            <h1 className="font-display text-4xl sm:text-5xl tracking-tight text-ink">Saved pages</h1>
            <p className="mt-3 text-sm text-muted">Kept in this browser. No account or server sync.</p>
          </div>
          <div className="flex items-center gap-2">
            <select
              value={collectionFilter}
              onChange={(event) => setCollectionFilter(event.target.value)}
              className="control-select"
              aria-label="Filter saved pages by collection"
            >
              {collections.map((collection) => <option key={collection}>{collection}</option>)}
            </select>
            <button
              type="button"
              onClick={() => exportMarkdown(visiblePages)}
              disabled={!visiblePages.length}
              className="button-secondary"
            >
              <Download className="w-4 h-4" /> Export
            </button>
          </div>
        </div>

        {visiblePages.length ? (
          <div className="divide-y divide-line border-y border-line">
            {visiblePages.map((page) => (
              <article key={page.url} className="py-6 sm:py-7">
                <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-4">
                  <div className="min-w-0">
                    <p className="source-line">{savedPageHost(page.url)} · Saved {new Date(page.savedAt).toLocaleDateString()}</p>
                    <h2 className="mt-2 text-lg font-semibold leading-snug text-ink">
                      <a href={safeHttpUrl(page.url)} target="_blank" rel="noreferrer" className="hover:text-accent">
                        {page.title || page.url}
                      </a>
                    </h2>
                    {page.snippet && <p className="mt-2 text-sm leading-6 text-muted">{page.snippet}</p>}
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <select
                      value={page.collection || "Inbox"}
                      onChange={(event) => onUpdate(page.url, { collection: event.target.value })}
                      className="control-select"
                      aria-label={`Collection for ${page.title || page.url}`}
                    >
                      {["Inbox", "Research", "Read later"].map((name) => <option key={name}>{name}</option>)}
                    </select>
                    <button type="button" onClick={() => onRemove(page.url)} className="icon-button" aria-label="Remove saved page">
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                </div>
                <textarea
                  value={page.note}
                  onChange={(event) => onUpdate(page.url, { note: event.target.value.slice(0, 2000) })}
                  placeholder="Add a note for later…"
                  aria-label={`Note for ${page.title || page.url}`}
                  className="note-field mt-4"
                  rows={2}
                />
                <div className="mt-3 flex items-center gap-4 text-xs">
                  <button
                    type="button"
                    onClick={() => onOpenReader({ url: page.url, urlHash: page.url_hash, title: page.title })}
                    className="text-muted hover:text-ink inline-flex items-center gap-1.5"
                  >
                    <FileText className="w-3.5 h-3.5" /> Read in Neutron
                  </button>
                  <a href={safeHttpUrl(page.url)} target="_blank" rel="noreferrer" className="text-muted hover:text-ink inline-flex items-center gap-1.5">
                    <ExternalLink className="w-3.5 h-3.5" /> Original page
                  </a>
                </div>
              </article>
            ))}
          </div>
        ) : (
          <div className="empty-state">
            <Bookmark className="w-5 h-5 text-accent" />
            <h2 className="mt-4 text-lg font-semibold text-ink">Your reading list starts here</h2>
            <p className="mt-2 max-w-md text-sm leading-6 text-muted">Save useful results as you search. Add notes, sort them into collections, or export a clean Markdown bibliography.</p>
          </div>
        )}
      </div>
    </main>
  );
};
