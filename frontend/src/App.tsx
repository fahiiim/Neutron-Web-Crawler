import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, RefreshCw, SlidersHorizontal } from "lucide-react";
import { BrandMark } from "./components/BrandMark";
import { Header } from "./components/Header";
import { SearchBar } from "./components/SearchBar";
import { AnswerCard } from "./components/AnswerCard";
import { ResultCard } from "./components/ResultCard";
import {
  CrawlProgressDrawer,
  type CrawlItemStatus,
} from "./components/CrawlProgressDrawer";
import { StatsDrawer } from "./components/StatsDrawer";
import { DocumentModal, type ReaderTarget } from "./components/DocumentModal";
import { ArchitectureView } from "./components/ArchitectureView";
import { PlaygroundView } from "./components/PlaygroundView";
import { PrivacyView } from "./components/PrivacyView";
import { SavedLibraryView } from "./components/SavedLibraryView";
import type {
  EngineStats,
  EvaluationMetrics,
  GroundedAnswer,
  SearchMode,
  SearchResult,
  SavedPage,
} from "./types";
import { apiUrl } from "./utils/api";
import { safeHttpUrl } from "./utils/format";

const SEARCH_MODES: { id: SearchMode; label: string }[] = [
  { id: "all", label: "All" },
  { id: "encyclopedia", label: "Encyclopedia" },
  { id: "papers", label: "Papers" },
  { id: "code", label: "Code" },
  { id: "discussions", label: "Discussions" },
];

const EXAMPLE_QUERIES = [
  "who invented the world wide web",
  "when was the eiffel tower built",
  "how tall is mount everest",
  "latest james webb discoveries",
];

const RECENT_KEY = "neutron_recent_queries_v1";
const SESSION_CACHE_PREFIX = "neutron_scache_v1:";
const SESSION_CACHE_TTL_MS = 5 * 60 * 1000;
const SAVED_PAGES_KEY = "neutron_saved_pages_v1";

type View = "search" | "architecture" | "playground" | "saved" | "privacy";

interface SearchFilters {
  includeDomains: string;
  excludeDomains: string;
  after: string;
  before: string;
  category: string;
}

const EMPTY_FILTERS: SearchFilters = {
  includeDomains: "",
  excludeDomains: "",
  after: "",
  before: "",
  category: "",
};

interface CachedSearchEntry {
  ts: number;
  results: SearchResult[];
  answer: GroundedAnswer | null;
  evaluation?: EvaluationMetrics | null;
}

function filterCacheKey(filters: SearchFilters): string {
  return encodeURIComponent(JSON.stringify(filters));
}

function loadCachedSearch(q: string, m: SearchMode, filters: SearchFilters): CachedSearchEntry | null {
  try {
    const raw = sessionStorage.getItem(`${SESSION_CACHE_PREFIX}${m}:${q.toLowerCase()}:${filterCacheKey(filters)}`);
    if (!raw) return null;
    const parsed: CachedSearchEntry = JSON.parse(raw);
    if (!parsed || Date.now() - parsed.ts > SESSION_CACHE_TTL_MS) return null;
    return parsed;
  } catch {
    return null;
  }
}

function saveCachedSearch(
  q: string,
  m: SearchMode,
  results: SearchResult[],
  answer: GroundedAnswer | null,
  evaluation?: EvaluationMetrics | null,
  filters: SearchFilters = EMPTY_FILTERS,
): void {
  if (!results.length) return;
  try {
    const entry: CachedSearchEntry = { ts: Date.now(), results, answer, evaluation };
    sessionStorage.setItem(
      `${SESSION_CACHE_PREFIX}${m}:${q.toLowerCase()}:${filterCacheKey(filters)}`,
      JSON.stringify(entry),
    );
  } catch {
    // Ignore storage quota errors
  }
}

function loadSavedPages(): SavedPage[] {
  try {
    const raw = localStorage.getItem(SAVED_PAGES_KEY);
    const pages = raw ? JSON.parse(raw) : [];
    return Array.isArray(pages)
      ? pages.filter((page): page is SavedPage => {
          if (!page || typeof page.url !== "string") return false;
          try {
            const url = new URL(page.url);
            return url.protocol === "http:" || url.protocol === "https:";
          } catch {
            return false;
          }
        })
      : [];
  } catch {
    return [];
  }
}

function filtersFromParams(params: URLSearchParams): SearchFilters {
  return {
    includeDomains: params.get("include_domains") || params.get("includeDomains") || "",
    excludeDomains: params.get("exclude_domains") || params.get("excludeDomains") || "",
    after: params.get("after") || (params.get("start_published_date") || "").slice(0, 10),
    before: params.get("before") || (params.get("end_published_date") || "").slice(0, 10),
    category: params.get("category") || "",
  };
}

function appendFilterParams(params: URLSearchParams, filters: SearchFilters): void {
  if (filters.includeDomains.trim()) params.set("include_domains", filters.includeDomains.trim());
  if (filters.excludeDomains.trim()) params.set("exclude_domains", filters.excludeDomains.trim());
  if (filters.after) params.set("start_published_date", `${filters.after}T00:00:00`);
  if (filters.before) params.set("end_published_date", `${filters.before}T23:59:59`);
  if (filters.category) params.set("category", filters.category);
}

interface FilterButtonProps {
  open: boolean;
  activeCount: number;
  onToggle: () => void;
}

function FilterButton({ open, activeCount, onToggle }: FilterButtonProps) {
  return (
    <button type="button" className="mode inline-flex items-center gap-2 shrink-0" onClick={onToggle} aria-expanded={open}>
      <SlidersHorizontal className="w-4 h-4" />
      Filters
      {activeCount > 0 && <span className="count">{activeCount}</span>}
    </button>
  );
}

interface FilterPanelProps {
  value: SearchFilters;
  onChange: (value: SearchFilters) => void;
  onApply: () => void;
  onClear: () => void;
}

function FilterPanel({ value, onChange, onApply, onClear }: FilterPanelProps) {
  const update = (key: keyof SearchFilters, next: string) => onChange({ ...value, [key]: next });

  return (
    <form
      className="panel relative mt-4 text-black"
      onSubmit={(event) => {
        event.preventDefault();
        onApply();
      }}
    >
      <div className="grid sm:grid-cols-2 lg:grid-cols-5 gap-4">
        <label className="field-label">
          Only these sites
          <input className="field" value={value.includeDomains} onChange={(event) => update("includeDomains", event.target.value)} placeholder="arxiv.org, nature.com" />
        </label>
        <label className="field-label">
          Leave out these sites
          <input className="field" value={value.excludeDomains} onChange={(event) => update("excludeDomains", event.target.value)} placeholder="medium.com" />
        </label>
        <label className="field-label">
          Fetched after
          <input className="field" type="date" value={value.after} onChange={(event) => update("after", event.target.value)} />
        </label>
        <label className="field-label">
          Fetched before
          <input className="field" type="date" value={value.before} onChange={(event) => update("before", event.target.value)} />
        </label>
        <label className="field-label">
          Source type
          <select className="field" value={value.category} onChange={(event) => update("category", event.target.value)}>
            <option value="">Any source</option>
            <option value="research paper">Research papers</option>
            <option value="github">GitHub</option>
            <option value="news">News</option>
            <option value="blog">Blogs</option>
          </select>
        </label>
      </div>
      <div className="mt-5 flex items-center justify-end gap-2">
        <button type="button" onClick={onClear} className="button button-quiet">Clear</button>
        <button type="submit" className="button button-primary">Apply filters</button>
      </div>
    </form>
  );
}

function ResultsPlaceholder() {
  return (
    <div aria-hidden="true">
      <div className="answer mb-6">
        <div className="space-y-3.5">
          {["92%", "100%", "64%"].map((width) => <div key={width} className="bone h-5 !bg-white" style={{ width }} />)}
        </div>
      </div>
      {[70, 54, 62].map((width) => (
        <div key={width} className="result">
          <div className="bone h-4 w-32" />
          <div className="space-y-3">
            <div className="bone h-6" style={{ width: `${width}%` }} />
            <div className="bone h-4 w-full max-w-[700px]" />
            <div className="bone h-4 w-4/5 max-w-[560px]" />
          </div>
        </div>
      ))}
    </div>
  );
}

function loadRecent(): string[] {
  try {
    const raw = localStorage.getItem(RECENT_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed)
      ? parsed.filter((s): s is string => typeof s === "string").slice(0, 8)
      : [];
  } catch {
    return [];
  }
}

export function App() {
  const [view, setView] = useState<View>("search");
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<SearchMode>("all");
  const [filters, setFilters] = useState<SearchFilters>(EMPTY_FILTERS);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [savedPages, setSavedPages] = useState<SavedPage[]>(loadSavedPages);
  const [urlToRead, setUrlToRead] = useState("");
  const [urlImportBusy, setUrlImportBusy] = useState(false);
  const [urlImportError, setUrlImportError] = useState<string | null>(null);
  const [searched, setSearched] = useState(false);
  const [activeQuery, setActiveQuery] = useState("");

  const [results, setResults] = useState<SearchResult[]>([]);
  const [answer, setAnswer] = useState<GroundedAnswer | null>(null);
  const [queryEvaluation, setQueryEvaluation] = useState<EvaluationMetrics | null>(null);
  const [loading, setLoading] = useState(false);
  const [slowWake, setSlowWake] = useState(false);
  const [crawling, setCrawling] = useState(false);
  const [statusText, setStatusText] = useState("");
  const [crawlItems, setCrawlItems] = useState<CrawlItemStatus[]>([]);
  const [elapsedMs, setElapsedMs] = useState<number | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [retryCountdown, setRetryCountdown] = useState<number | null>(null);

  const [recentQueries, setRecentQueries] = useState<string[]>(loadRecent);
  const [trendingQueries, setTrendingQueries] = useState<string[]>(EXAMPLE_QUERIES);
  const [selectedIdx, setSelectedIdx] = useState(-1);
  const [readerTarget, setReaderTarget] = useState<ReaderTarget | null>(null);
  const [statsOpen, setStatsOpen] = useState(false);
  const [stats, setStats] = useState<EngineStats | null>(null);

  const searchInputRef = useRef<HTMLInputElement>(null);
  const eventSourceRef = useRef<EventSource | null>(null);

  useEffect(() => {
    try {
      if (savedPages.length) localStorage.setItem(SAVED_PAGES_KEY, JSON.stringify(savedPages.slice(0, 500)));
      else localStorage.removeItem(SAVED_PAGES_KEY);
    } catch {
      // Keep the app usable when browser storage is unavailable or full.
    }
  }, [savedPages]);

  const saveRecent = useCallback((q: string) => {
    setRecentQueries((prev) => {
      const next = [q, ...prev.filter((item) => item !== q)].slice(0, 8);
      try {
        localStorage.setItem(RECENT_KEY, JSON.stringify(next));
      } catch {
        // Ignore storage quota issues
      }
      return next;
    });
  }, []);

  const clearRecent = useCallback(() => {
    setRecentQueries([]);
    try {
      localStorage.removeItem(RECENT_KEY);
    } catch {
      // Ignore storage errors
    }
  }, []);

  const toggleSavedPage = useCallback((result: SearchResult) => {
    setSavedPages((prev) => {
      if (prev.some((page) => page.url === result.url)) {
        return prev.filter((page) => page.url !== result.url);
      }
      return [
        {
          ...result,
          savedAt: new Date().toISOString(),
          collection: "Inbox",
          note: "",
        },
        ...prev,
      ].slice(0, 500);
    });
  }, []);

  const updateSavedPage = useCallback(
    (url: string, patch: Partial<Pick<SavedPage, "note" | "collection">>) => {
      setSavedPages((prev) => prev.map((page) => page.url === url ? { ...page, ...patch } : page));
    },
    [],
  );

  const removeSavedPage = useCallback((url: string) => {
    setSavedPages((prev) => prev.filter((page) => page.url !== url));
  }, []);

  const readUrl = useCallback(async () => {
    const targetUrl = urlToRead.trim();
    if (!targetUrl) return;
    setUrlImportBusy(true);
    setUrlImportError(null);
    try {
      const response = await fetch(apiUrl("/contents"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          urls: [targetUrl],
          text: true,
          livecrawl: "always",
          maxCharacters: 12000,
        }),
      });
      const payload = await response.json().catch(() => null);
      if (!response.ok) throw new Error(payload?.detail || "Unable to read that page.");
      const page = payload?.results?.[0];
      if (!page?.text) {
        const notice = payload?.crawlNotices?.[0]?.detail;
        throw new Error(notice || "No readable page text was returned.");
      }
      setReaderTarget({
        url: page.url || targetUrl,
        urlHash: page.id,
        title: page.title || targetUrl,
        markdown: page.text,
      });
      setUrlToRead("");
    } catch (error) {
      setUrlImportError(error instanceof Error ? error.message : "Unable to read that page.");
    } finally {
      setUrlImportBusy(false);
    }
  }, [urlToRead]);

  const fetchStats = useCallback(async () => {
    try {
      const res = await fetch(apiUrl("/stats"));
      if (!res.ok) return;
      const data = await res.json();
      setStats(data);
    } catch {
      // Keep UI quiet on transient stats failure
    }
  }, []);

  const fetchTrending = useCallback(async () => {
    try {
      const res = await fetch(apiUrl("/trending"));
      if (!res.ok) return;
      const data = await res.json();
      const rows = Array.isArray(data?.trending) ? data.trending : [];
      const topics = rows
        .map((r: { topic?: string; term?: string }) => (r.topic || r.term || "").trim())
        .filter(Boolean)
        .slice(0, 6);
      if (topics.length > 0) {
        setTrendingQueries(topics);
      }
    } catch {
      // Keep fallback example chips silently
    }
  }, []);

  useEffect(() => {
    fetchStats();
    fetchTrending();
  }, [fetchStats, fetchTrending]);

  useEffect(() => {
    if (!loading || results.length > 0) {
      setSlowWake(false);
      return;
    }
    const timer = window.setTimeout(() => setSlowWake(true), 4000);
    return () => window.clearTimeout(timer);
  }, [loading, results.length]);

  const stopStream = useCallback(() => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
  }, []);

  const fallbackJsonSearch = useCallback(
    async (
      cleanQuery: string,
      searchMode: SearchMode,
      t0: number,
      refresh = false,
      searchFilters: SearchFilters = filters,
    ) => {
      try {
        const params = new URLSearchParams({ q: cleanQuery, mode: searchMode });
        if (refresh) params.set("refresh", "true");
        appendFilterParams(params, searchFilters);
        const res = await fetch(
          apiUrl(`/search?${params.toString()}`),
        );
        const data = await res.json().catch(() => null);
        if (!res.ok) {
          throw new Error(data?.detail || `Search failed (${res.status})`);
        }
        const nextResults: SearchResult[] = Array.isArray(data?.results) ? data.results : [];
        const nextAnswer: GroundedAnswer | null = data?.answer || null;
        const nextEval: EvaluationMetrics | null =
          data?.evaluation || nextAnswer?.evaluation || null;
        setResults(nextResults);
        setAnswer(nextAnswer);
        setQueryEvaluation(nextEval);
        setElapsedMs(Math.round(performance.now() - t0));
        saveCachedSearch(cleanQuery, searchMode, nextResults, nextAnswer, nextEval, searchFilters);
      } catch (err) {
        setErrorMsg(
          err instanceof Error ? err.message : "Search request failed",
        );
      } finally {
        setLoading(false);
        setCrawling(false);
      }
    },
    [filters],
  );

  const runSearch = useCallback(
    (
      rawQuery: string,
      targetMode: SearchMode = mode,
      pushUrl = true,
      refresh = false,
      searchFilters: SearchFilters = filters,
    ) => {
      const cleanQuery = rawQuery.trim();
      if (!cleanQuery) return;

      stopStream();
      const t0 = performance.now();

      setQuery(cleanQuery);
      setActiveQuery(cleanQuery);
      setMode(targetMode);
      setView("search");
      setSearched(true);
      setCrawling(false);
      setStatusText("");
      setCrawlItems([]);
      setErrorMsg(null);
      setRetryCountdown(null);
      setSelectedIdx(-1);

      saveRecent(cleanQuery);

      if (pushUrl) {
        const params = new URLSearchParams({ q: cleanQuery });
        if (targetMode !== "all") params.set("mode", targetMode);
        appendFilterParams(params, searchFilters);
        window.history.pushState(null, "", `?${params.toString()}`);
      }

      if (!refresh) {
        const cached = loadCachedSearch(cleanQuery, targetMode, searchFilters);
        if (cached) {
          setResults(cached.results);
          setAnswer(cached.answer);
          setQueryEvaluation(cached.evaluation || cached.answer?.evaluation || null);
          setElapsedMs(Math.max(1, Math.round(performance.now() - t0)));
          setLoading(false);
          return;
        }
      }

      setLoading(true);
      setResults([]);
      setAnswer(null);
      setQueryEvaluation(null);
      setElapsedMs(null);

      const streamParams = new URLSearchParams({ q: cleanQuery, mode: targetMode });
      if (refresh) streamParams.set("refresh", "true");
      appendFilterParams(streamParams, searchFilters);
      const streamUrl = apiUrl(`/search/stream?${streamParams.toString()}`);
      const es = new EventSource(streamUrl);
      eventSourceRef.current = es;
      let finished = false;
      let latestResults: SearchResult[] = [];
      let latestAnswer: GroundedAnswer | null = null;

      es.addEventListener("cached_results", (ev: MessageEvent) => {
        try {
          const payload = JSON.parse(ev.data);
          if (Array.isArray(payload?.results)) {
            latestResults = payload.results;
            setResults(payload.results);
          }
          if (typeof payload?.duration_ms === "number") {
            setElapsedMs(payload.duration_ms);
          }
          if (payload?.evaluation) {
            setQueryEvaluation(payload.evaluation);
          }
        } catch {
          // Ignore malformed event
        }
      });

      es.addEventListener("status", (ev: MessageEvent) => {
        try {
          const payload = JSON.parse(ev.data);
          setCrawling(true);
          if (payload?.message) setStatusText(String(payload.message));
        } catch {
          // Ignore
        }
      });

      es.addEventListener("discovery_start", () => {
        setCrawling(true);
      });

      es.addEventListener("crawl_start", (ev: MessageEvent) => {
        try {
          const payload = JSON.parse(ev.data);
          setCrawling(true);
          if (!payload?.url) return;
          setCrawlItems((prev) => {
            if (prev.some((i) => i.url === payload.url)) return prev;
            return [
              ...prev,
              {
                url: payload.url,
                domain: payload.domain || payload.url,
                status: "pending",
              },
            ];
          });
        } catch {
          // Ignore
        }
      });

      es.addEventListener("crawl_success", (ev: MessageEvent) => {
        try {
          const payload = JSON.parse(ev.data);
          setCrawlItems((prev) =>
            prev.map((item) =>
              item.url === payload.url
                ? {
                    ...item,
                    status: "success",
                    title: payload.title,
                    durationMs: payload.duration_ms,
                  }
                : item,
            ),
          );
        } catch {
          // Ignore
        }
      });

      es.addEventListener("crawl_blocked", (ev: MessageEvent) => {
        try {
          const payload = JSON.parse(ev.data);
          setCrawlItems((prev) =>
            prev.map((item) =>
              item.url === payload.url
                ? { ...item, status: "blocked", detail: payload.reason }
                : item,
            ),
          );
        } catch {
          // Ignore
        }
      });

      es.addEventListener("crawl_error", (ev: MessageEvent) => {
        try {
          const payload = JSON.parse(ev.data);
          setCrawlItems((prev) =>
            prev.map((item) =>
              item.url === payload.url
                ? { ...item, status: "error", detail: payload.error }
                : item,
            ),
          );
        } catch {
          // Ignore
        }
      });

      es.addEventListener("live_result", (ev: MessageEvent) => {
        try {
          const doc: SearchResult = JSON.parse(ev.data);
          const idx = latestResults.findIndex((r) => r.url === doc.url);
          if (idx >= 0) {
            latestResults = latestResults.map((r, i) => (i === idx ? doc : r));
          } else {
            latestResults = [...latestResults, doc];
          }
          setResults((prev) => {
            const prevIdx = prev.findIndex((r) => r.url === doc.url);
            if (prevIdx >= 0) {
              return prev.map((r, i) => (i === prevIdx ? doc : r));
            }
            return [...prev, doc];
          });
        } catch {
          // Ignore
        }
      });

      es.addEventListener("evaluation", (ev: MessageEvent) => {
        try {
          const evalPayload = JSON.parse(ev.data);
          if (evalPayload) setQueryEvaluation(evalPayload);
        } catch {
          // Ignore
        }
      });

      es.addEventListener("answer", (ev: MessageEvent) => {
        try {
          const parsed: GroundedAnswer = JSON.parse(ev.data);
          latestAnswer = parsed;
          setAnswer(parsed);
          if (parsed?.evaluation) {
            setQueryEvaluation(parsed.evaluation);
          }
        } catch {
          // Ignore
        }
      });

      es.addEventListener("backend_error", (ev: MessageEvent) => {
        let msg =
          "Search backend services are waking up or temporarily unavailable. Please retry in a few seconds.";
        try {
          const payload = JSON.parse(ev.data);
          if (payload?.detail) msg = payload.detail;
        } catch {
          // Ignore
        }
        setErrorMsg(msg);
        if (
          msg.toLowerCase().includes("waking up") ||
          msg.toLowerCase().includes("unavailable")
        ) {
          setRetryCountdown(6);
        }
      });

      es.addEventListener("done", (ev: MessageEvent) => {
        finished = true;
        setLoading(false);
        setCrawling(false);
        setElapsedMs(Math.round(performance.now() - t0));
        let doneEval: EvaluationMetrics | null = null;
        try {
          if (ev.data) {
            const d = JSON.parse(ev.data);
            if (d?.evaluation) {
              doneEval = d.evaluation;
              setQueryEvaluation((prev) => prev || d.evaluation);
            }
          }
        } catch {
          // Ignore
        }
        saveCachedSearch(
          cleanQuery,
          targetMode,
          latestResults,
          latestAnswer,
          latestAnswer?.evaluation || doneEval || queryEvaluation,
          searchFilters,
        );
        es.close();
        eventSourceRef.current = null;
        fetchStats();
      });

      es.onerror = () => {
        es.close();
        eventSourceRef.current = null;
        if (!finished) {
          fallbackJsonSearch(cleanQuery, targetMode, t0, refresh, searchFilters);
        }
      };
    },
    [mode, filters, stopStream, saveRecent, fetchStats, fallbackJsonSearch],
  );

  useEffect(() => {
    if (retryCountdown === null) return;
    if (retryCountdown <= 0) {
      setRetryCountdown(null);
      if (activeQuery) {
        runSearch(activeQuery, mode, false);
      }
      return;
    }
    const timer = window.setTimeout(() => {
      setRetryCountdown((prev) => (prev !== null ? prev - 1 : null));
    }, 1000);
    return () => window.clearTimeout(timer);
  }, [retryCountdown, activeQuery, mode, runSearch]);

  // Sync URL query parameters on mount and back/forward navigation
  useEffect(() => {
    const syncFromUrl = () => {
      const params = new URLSearchParams(window.location.search);
      const pageView = (params.get("view") || "").trim().toLowerCase();
      const q = (params.get("q") || "").trim();
      const m = (params.get("mode") || "all") as SearchMode;
      const validMode = SEARCH_MODES.some((sm) => sm.id === m) ? m : "all";
      const urlFilters = filtersFromParams(params);
      setFilters(urlFilters);
      if (q) {
        runSearch(q, validMode, false, false, urlFilters);
      } else if (pageView === "architecture") {
        stopStream();
        setView("architecture");
        setSearched(false);
      } else if (pageView === "saved") {
        stopStream();
        setView("saved");
        setSearched(false);
      } else if (pageView === "playground") {
        stopStream();
        setView("playground");
        setSearched(false);
      } else if (pageView === "privacy") {
        stopStream();
        setView("privacy");
        setSearched(false);
      } else {
        stopStream();
        setView("search");
        setSearched(false);
        setQuery("");
        setActiveQuery("");
        setResults([]);
        setAnswer(null);
      }
    };
    syncFromUrl();
    window.addEventListener("popstate", syncFromUrl);
    return () => {
      window.removeEventListener("popstate", syncFromUrl);
      stopStream();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Keyboard shortcuts: / or Ctrl+K to focus, j/k to navigate results
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      const isTyping = tag === "INPUT" || tag === "TEXTAREA";

      if ((e.key === "/" && !isTyping && view === "search") || ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k" && view === "search")) {
        e.preventDefault();
        searchInputRef.current?.focus();
        return;
      }

      if (view !== "search" || isTyping || readerTarget || statsOpen || !searched || results.length === 0) {
        return;
      }

      if (e.key === "j") {
        e.preventDefault();
        setSelectedIdx((prev) => Math.min(results.length - 1, prev + 1));
      } else if (e.key === "k") {
        e.preventDefault();
        setSelectedIdx((prev) => Math.max(0, prev - 1));
      } else if (e.key === "Enter" && selectedIdx >= 0 && results[selectedIdx]) {
        e.preventDefault();
        window.open(safeHttpUrl(results[selectedIdx].url), "_blank", "noopener,noreferrer");
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [view, searched, results, selectedIdx, readerTarget, statsOpen]);

  const handleGoHome = () => {
    stopStream();
    setView("search");
    setSearched(false);
    setQuery("");
    setActiveQuery("");
    setResults([]);
    setAnswer(null);
    setErrorMsg(null);
    setRetryCountdown(null);
    setLoading(false);
    setCrawling(false);
    window.history.pushState(null, "", window.location.pathname);
  };

  const handleOpenArchitecture = () => {
    stopStream();
    setView("architecture");
    setLoading(false);
    setCrawling(false);
    window.history.pushState(null, "", "?view=architecture");
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const handleOpenPlayground = () => {
    stopStream();
    setView("playground");
    setSearched(false);
    window.history.pushState(null, "", "?view=playground");
  };

  const handleOpenPrivacy = () => {
    stopStream();
    setView("privacy");
    setSearched(false);
    window.history.pushState(null, "", "?view=privacy");
    window.scrollTo({ top: 0 });
  };

  const handleOpenSaved = () => {
    stopStream();
    setView("saved");
    setSearched(false);
    window.history.pushState(null, "", "?view=saved");
  };

  const applyFilters = (nextFilters: SearchFilters) => {
    setFilters(nextFilters);
    setFiltersOpen(false);
    if (activeQuery) runSearch(activeQuery, mode, true, false, nextFilters);
  };

  const handleModeChange = (nextMode: SearchMode) => {
    setMode(nextMode);
    if (searched && activeQuery) {
      runSearch(activeQuery, nextMode, true);
    }
  };

  const activeFilterCount = Object.values(filters).filter(Boolean).length;

  const isHome = view === "search" && !searched;
  const modeButtons = SEARCH_MODES.map((m) => (
    <button key={m.id} type="button" onClick={() => handleModeChange(m.id)} className="mode" aria-pressed={mode === m.id}>
      {m.label}
    </button>
  ));
  const filterButton = (
    <FilterButton open={filtersOpen} activeCount={activeFilterCount} onToggle={() => setFiltersOpen((open) => !open)} />
  );
  const filterPanel = filtersOpen && (
    <FilterPanel value={filters} onChange={setFilters} onApply={() => applyFilters(filters)} onClear={() => applyFilters(EMPTY_FILTERS)} />
  );
  const waking = retryCountdown !== null && retryCountdown > 0;

  return (
    <div className="min-h-screen flex flex-col">
      <Header
        onGoHome={handleGoHome}
        onOpenSaved={handleOpenSaved}
        onOpenStats={() => setStatsOpen(true)}
        onOpenArchitecture={handleOpenArchitecture}
        onOpenPlayground={handleOpenPlayground}
        currentView={view}
        pagesIndexed={stats?.pages_indexed}
        savedCount={savedPages.length}
        tone={isHome || view === "architecture" ? "indigo" : "light"}
      />

      {view === "saved" ? (
        <SavedLibraryView
          pages={savedPages}
          onUpdate={updateSavedPage}
          onRemove={removeSavedPage}
          onOpenReader={(target) => setReaderTarget(target)}
          onStartSearch={handleGoHome}
        />
      ) : view === "playground" ? (
        <PlaygroundView />
      ) : view === "architecture" ? (
        <ArchitectureView pagesIndexed={stats?.pages_indexed} />
      ) : view === "privacy" ? (
        <PrivacyView />
      ) : !searched ? (
        <main className="flex-1">
          <section className="hero">
            <div className="hero-art" aria-hidden="true">
              <svg viewBox="0 0 800 800" fill="none">
                <circle cx="400" cy="400" r="352" stroke="var(--pastel)" strokeOpacity="0.55" strokeWidth="1.5" />
                <circle cx="400" cy="400" r="214" fill="var(--pastel)" />
                <circle className="orbit" cx="152" cy="150" r="30" fill="white" />
              </svg>
            </div>

            <div className="hero-copy display">
              <h1>Find the sources behind the story.</h1>
            </div>

            <div className="relative">
              <p className="hero-text mb-7">Search the open web, get an answer with its sources, and read the original pages in one place.</p>
              <SearchBar
                query={query}
                onChange={setQuery}
                onSubmit={(q) => runSearch(q, mode)}
                loading={loading}
                recentQueries={recentQueries}
                onClearRecent={clearRecent}
                inputRef={searchInputRef}
              />
              <div className="mt-4 flex items-center justify-between gap-3">
                <div className="flex items-center gap-1 overflow-x-auto [scrollbar-width:none]">{modeButtons}</div>
                {filterButton}
              </div>
              {filterPanel}
            </div>
          </section>

          <div className="page grid lg:grid-cols-[minmax(0,1fr)_minmax(0,460px)] gap-x-[clamp(40px,7vw,120px)] gap-y-14">
            <section>
              <h2 className="section-title mb-4">Try a search</h2>
              {trendingQueries.map((example) => (
                <button key={example} type="button" onClick={() => runSearch(example, mode)} className="query-row">
                  <span className="min-w-0 break-words">{example}</span>
                  <ArrowRight />
                </button>
              ))}
            </section>

            <section className="panel self-start">
              <h2 className="section-title">Read any page</h2>
              <p className="mt-2 text-g-dark">Paste a link to get the text without ads or pop-ups. Neutron opens public pages only and follows each site&rsquo;s robots.txt.</p>
              <form
                className="mt-6 space-y-2.5"
                onSubmit={(event) => {
                  event.preventDefault();
                  void readUrl();
                }}
              >
                <input
                  type="url"
                  value={urlToRead}
                  onChange={(event) => setUrlToRead(event.target.value)}
                  placeholder="https://example.com/article"
                  className="field"
                  aria-label="Page address"
                />
                <button type="submit" disabled={urlImportBusy || !urlToRead.trim()} className="button button-primary w-full min-h-[46px]">
                  {urlImportBusy ? "Fetching the page…" : "Open in reader"}
                </button>
              </form>
              {urlImportError && <p role="alert" className="notice mt-3">{urlImportError}</p>}
            </section>
          </div>
        </main>
      ) : (
        <main className="flex-1 w-full">
          <div className="results-toolbar">
            <div className="grid grid-cols-[minmax(0,1fr)] lg:grid-cols-[minmax(0,1fr)_auto] items-center gap-x-6 gap-y-3">
              <SearchBar
                query={query}
                onChange={setQuery}
                onSubmit={(q) => runSearch(q, mode)}
                loading={loading}
                compact
                recentQueries={recentQueries}
                onClearRecent={clearRecent}
                inputRef={searchInputRef}
              />
              <div className="flex items-center justify-between gap-2 min-w-0">
                <div className="flex items-center gap-1 overflow-x-auto [scrollbar-width:none]">{modeButtons}</div>
                {filterButton}
              </div>
            </div>
            {filterPanel}
          </div>

          <div className="px-[var(--pad)] pt-6 pb-24">
            <div className="flex items-center justify-between gap-3 mb-4 text-[15px] text-g-mid">
              <span role="status">
                {loading && results.length === 0
                  ? slowWake
                    ? "Waking the search service. The first search can take a minute."
                    : "Searching…"
                  : `${results.length} ${results.length === 1 ? "source" : "sources"}${elapsedMs !== null ? ` in ${(elapsedMs / 1000).toFixed(2)} s` : ""}`}
              </span>
              {activeQuery && !loading && (
                <button type="button" onClick={() => runSearch(activeQuery, mode, false, true)} className="text-button shrink-0" title="Read the live pages again and update the answer">
                  <RefreshCw /> Refresh
                </button>
              )}
            </div>

            <CrawlProgressDrawer active={crawling} statusText={statusText} items={crawlItems} />

            {errorMsg && (
              <div role="alert" className="notice mb-6 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <span>{errorMsg}</span>
                {waking && (
                  <div className="flex items-center gap-3 shrink-0">
                    <span className="tabular-nums">Trying again in {retryCountdown} s</span>
                    <button
                      type="button"
                      onClick={() => {
                        setRetryCountdown(null);
                        runSearch(activeQuery, mode, false, true);
                      }}
                      className="button button-primary"
                    >
                      Try now
                    </button>
                  </div>
                )}
              </div>
            )}

            {answer && <AnswerCard answer={answer} results={results} onOpenReader={(target) => setReaderTarget(target)} />}

            {results.length > 0 ? (
              results.map((result, idx) => (
                <ResultCard
                  key={`${result.url}-${idx}`}
                  result={result}
                  query={activeQuery}
                  selected={idx === selectedIdx}
                  saved={savedPages.some((page) => page.url === result.url)}
                  onSave={() => toggleSavedPage(result)}
                  onOpenReader={(target) => setReaderTarget(target)}
                />
              ))
            ) : loading || waking ? (
              <ResultsPlaceholder />
            ) : (
              !errorMsg && (
                <div className="py-14">
                  <h2 className="section-title">Nothing found for &ldquo;{activeQuery}&rdquo;</h2>
                  <p className="mt-3 text-g-mid">Try fewer words, or search every type of source.</p>
                  <div className="mt-6 flex flex-wrap gap-2">
                    <button type="button" onClick={() => runSearch(activeQuery, mode)} className="button button-primary">Search again</button>
                    {mode !== "all" && (
                      <button type="button" onClick={() => handleModeChange("all")} className="button button-quiet">Search all sources</button>
                    )}
                  </div>
                </div>
              )
            )}
          </div>
        </main>
      )}

      <footer className="site-footer">
        <span className="brand text-white">
          <BrandMark /> Neutron
        </span>
        <span>No accounts. Search trends are counted without your identity.</span>
        <span className="flex gap-6">
          <a href="https://github.com/fahiiim/Neutron-Web-Crawler" target="_blank" rel="noreferrer">Source code</a>
          <a href={apiUrl("/docs")} target="_blank" rel="noreferrer">API reference</a>
          <button type="button" onClick={handleOpenPrivacy} className="hover:text-white">Privacy</button>
        </span>
      </footer>

      <DocumentModal
        target={readerTarget}
        onClose={() => setReaderTarget(null)}
      />

      <StatsDrawer
        open={statsOpen}
        onClose={() => setStatsOpen(false)}
        stats={stats}
        onRefresh={fetchStats}
      />
    </div>
  );
}

export default App;
