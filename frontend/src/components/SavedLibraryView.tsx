import React, { useMemo, useState } from "react";
import { ArrowUpRight, BookOpen, Download, Trash2 } from "lucide-react";
import type { SavedPage } from "../types";
import { safeHttpUrl } from "../utils/format";
import type { ReaderTarget } from "./DocumentModal";

interface SavedLibraryViewProps {
  pages: SavedPage[];
  onUpdate: (url: string, patch: Partial<Pick<SavedPage, "note" | "collection">>) => void;
  onRemove: (url: string) => void;
  onOpenReader: (target: ReaderTarget) => void;
  onStartSearch: () => void;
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
  onStartSearch,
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
    <main className="page">
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-6 mb-10 md:mb-14">
        <div>
          <h1 className="page-title">Saved pages</h1>
          <p className="mt-4 text-lg text-g-mid tracking-tight">Kept in this browser. No account needed.</p>
        </div>
        {pages.length > 0 && (
          <div className="flex items-center gap-2">
            <select value={collectionFilter} onChange={(event) => setCollectionFilter(event.target.value)} className="field w-auto" aria-label="Filter saved pages by collection">
              {collections.map((collection) => <option key={collection}>{collection}</option>)}
            </select>
            <button type="button" onClick={() => exportMarkdown(visiblePages)} disabled={!visiblePages.length} className="button button-primary min-h-[46px]">
              <Download /> Export
            </button>
          </div>
        )}
      </div>

      {visiblePages.length ? (
        <div className="border-t border-g-light">
          {visiblePages.map((page) => (
            <article key={page.url} className="result">
              <div className="min-w-0 flex flex-wrap items-baseline gap-x-2 lg:block lg:pt-1">
                <p className="truncate text-[15px] font-medium">{savedPageHost(page.url)}</p>
                <p className="text-sm text-g-mid">Saved {new Date(page.savedAt).toLocaleDateString()}</p>
              </div>
              <div className="min-w-0 grid xl:grid-cols-[minmax(0,1fr)_360px] gap-x-12 gap-y-5">
                <div className="min-w-0">
                  <h2 className="result-title">
                    <a href={safeHttpUrl(page.url)} target="_blank" rel="noreferrer">{page.title || page.url}</a>
                  </h2>
                  {page.snippet && <p className="result-snippet mt-2">{page.snippet}</p>}
                  <div className="mt-4 flex flex-wrap items-center gap-x-6 gap-y-2">
                    <button type="button" onClick={() => onOpenReader({ url: page.url, urlHash: page.url_hash, title: page.title })} className="text-button">
                      <BookOpen /> Read here
                    </button>
                    <a href={safeHttpUrl(page.url)} target="_blank" rel="noreferrer" className="text-button">
                      <ArrowUpRight /> Open page
                    </a>
                    <button type="button" onClick={() => onRemove(page.url)} className="text-button">
                      <Trash2 /> Remove
                    </button>
                  </div>
                </div>
                <div className="space-y-2">
                  <textarea
                    value={page.note}
                    onChange={(event) => onUpdate(page.url, { note: event.target.value.slice(0, 2000) })}
                    placeholder="Add a note"
                    aria-label={`Note for ${page.title || page.url}`}
                    className="field"
                    rows={3}
                  />
                  <select
                    value={page.collection || "Inbox"}
                    onChange={(event) => onUpdate(page.url, { collection: event.target.value })}
                    className="field"
                    aria-label={`Collection for ${page.title || page.url}`}
                  >
                    {["Inbox", "Research", "Read later"].map((name) => <option key={name}>{name}</option>)}
                  </select>
                </div>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <div className="panel py-16 sm:py-24 px-6 sm:px-12">
          <h2 className="section-title">Nothing saved yet</h2>
          <p className="mt-3 max-w-lg text-g-dark">Press Save on any search result to keep it here. You can add notes, sort pages into collections, and export everything as Markdown.</p>
          <button type="button" onClick={onStartSearch} className="button button-primary mt-7">Start a search</button>
        </div>
      )}
    </main>
  );
};
