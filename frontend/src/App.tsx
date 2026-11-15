import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUpRight, Filter, Link2, RefreshCw } from "lucide-react";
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
import { SavedLibraryView } from "./components/SavedLibraryView";
import type {
  EngineStats,
  EvaluationMetrics,
  GroundedAnswer,
  SearchMode,
  SearchResult,
  SavedPage,
} from "./types";
import { apiUrl, setApiBaseUrl } from "./utils/api";
import { safeHttpUrl } from "./utils/format";

const SEARCH_MODES: { id: SearchMode; label: string }[] = [
  { id: "all", label: "All" },
  { id: "encyclopedia", label: "Encyclopedia" },
  { id: "papers", label: "Papers" },
  { id: "code", label: "Code" },
  { id: "discussions", label: "Discussions" },
];

const EXAMPLE_QUERIES = [
  "how does crispr work",
  "rust ownership model",
  "who wrote harry potter",
  "latest james webb discoveries",
];

const RECENT_KEY = "neutron_recent_queries_v1";
const SESSION_CACHE_PREFIX = "neutron_scache_v1:";
const SESSION_CACHE_TTL_MS = 5 * 60 * 1000;
const SAVED_PAGES_KEY = "neutron_saved_pages_v1";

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

interface SearchFilterControlsProps {
  value: SearchFilters;
  open: boolean;
  activeCount: number;
  onToggle: () => void;
  onChange: (value: SearchFilters) => void;
  onApply: () => void;
  onClear: () => void;
}

function SearchFilterControls({
  value,
  open,
  activeCount,
  onToggle,
  onChange,
  onApply,
  onClear,
}: SearchFilterControlsProps) {
  const update = (key: keyof SearchFilters, next: string) => onChange({ ...value, [key]: next });

  return (
    <div className="w-full">
      <button type="button" className={`filter-trigger ${activeCount ? "filter-trigger-active" : ""}`} onClick={onToggle}>
        <Filter className="w-3.5 h-3.5" />
        <span>Filters</span>
        {activeCount > 0 && <span className="filter-count">{activeCount}</span>}
      </button>
      {open && (
        <div className="filter-panel">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="filter-label">
              Include domains
              <input className="control-input" value={value.includeDomains} onChange={(event) => update("includeDomains", event.target.value)} placeholder="e.g. arxiv.org, nature.com" />
            </label>
            <label className="filter-label">
              Exclude domains
              <input className="control-input" value={value.excludeDomains} onChange={(event) => update("excludeDomains", event.target.value)} placeholder="e.g. medium.com" />
            </label>
            <label className="filter-label">
              Fetched after
              <input className="control-input" type="date" value={value.after} onChange={(event) => update("after", event.target.value)} />
            </label>
            <label className="filter-label">
              Fetched before
              <input className="control-input" type="date" value={value.before} onChange={(event) => update("before", event.target.value)} />
            </label>
            <label className="filter-label sm:col-span-2">
              Source type
              <select className="control-input" value={value.category} onChange={(event) => update("category", event.target.value)}>
                <option value="">Any source</option>
                <option value="research paper">Research papers</option>
                <option value="github">GitHub</option>
                <option value="news">News</option>
                <option value="blog">Blogs</option>
              </select>
            </label>
          </div>
          <div className="mt-4 flex items-center justify-between gap-3">
            <button type="button" onClick={onClear} className="text-xs text-muted hover:text-ink">Clear filters</button>
            <button type="button" onClick={onApply} className="button-primary px-4 py-2">Apply filters</button>
          </div>
        </div>
      )}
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
  const [view, setView] = useState<"search" | "architecture" | "playground" | "saved">("search");
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<SearchMode>("all");
  const [filters, setFilters] = useState<SearchFilters>(EMPTY_FILTERS);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [savedPages, setSavedPages] = useState<SavedPage[]>(loadSavedPages);
  const [urlImportOpen, setUrlImportOpen] = useState(false);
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
      setUrlImportOpen(false);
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
      const apiOverride = (params.get("api") || "").trim();
      if (apiOverride) {
        setApiBaseUrl(apiOverride);
        fetchStats();
      }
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

  return (
    <div className="app-shell min-h-screen flex flex-col">
      <Header
        onGoHome={handleGoHome}
        onOpenSaved={handleOpenSaved}
        onOpenStats={() => setStatsOpen(true)}
        onOpenArchitecture={handleOpenArchitecture}
        onOpenPlayground={handleOpenPlayground}
        currentView={view}
        pagesIndexed={stats?.pages_indexed}
        savedCount={savedPages.length}
      />

      {view === "saved" ? (
        <SavedLibraryView
          pages={savedPages}
          onUpdate={updateSavedPage}
          onRemove={removeSavedPage}
          onOpenReader={(target) => setReaderTarget(target)}
        />
      ) : view === "playground" ? (
        <PlaygroundView onBack={handleGoHome} />
      ) : view === "architecture" ? (
        <ArchitectureView
          onBackToSearch={handleGoHome}
          pagesIndexed={stats?.pages_indexed}
        />
      ) : !searched ? (
        <main className="home-main flex-1 px-4 sm:px-6 py-16 sm:py-24">
          <div className="w-full max-w-3xl mx-auto">
            <div className="home-kicker"><span className="kicker-rule" /> Open web research</div>
            <h1 className="font-display home-title mt-5">Find the sources<br className="hidden sm:block" /> behind the story.</h1>
            <p className="home-description mt-5 mb-8">A quieter way to search the open web, read original pages, and keep the evidence close.</p>

            <SearchBar
              query={query}
              onChange={setQuery}
              onSubmit={(q) => runSearch(q, mode)}
              loading={loading}
              recentQueries={recentQueries}
              onClearRecent={clearRecent}
              inputRef={searchInputRef}
            />

            <div className="mt-4 flex flex-wrap items-center gap-1.5">
              {SEARCH_MODES.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => handleModeChange(m.id)}
                  className={`mode-chip ${
                    mode === m.id
                      ? "mode-chip-current"
                      : ""
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>

            <SearchFilterControls
              value={filters}
              open={filtersOpen}
              activeCount={activeFilterCount}
              onToggle={() => setFiltersOpen((open) => !open)}
              onChange={setFilters}
              onApply={() => applyFilters(filters)}
              onClear={() => applyFilters(EMPTY_FILTERS)}
            />

            {trendingQueries.length > 0 && (
              <div className="mt-9">
                <p className="eyebrow mb-3">A few places to begin</p>
                <div className="flex flex-wrap items-center gap-2">
                  {trendingQueries.map((example) => (
                    <button key={example} type="button" onClick={() => runSearch(example, mode)} className="topic-chip">
                      {example}<ArrowUpRight className="w-3 h-3" />
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="mt-8">
              <button type="button" onClick={() => { setUrlImportOpen((open) => !open); setUrlImportError(null); }} className="text-sm font-medium text-accent hover:text-accent-strong inline-flex items-center gap-2">
                <Link2 className="w-4 h-4" /> Read a page by URL
              </button>
              {urlImportOpen && (
                <div className="url-import-card mt-3">
                  <div className="flex flex-col sm:flex-row gap-2">
                    <input
                      type="url"
                      value={urlToRead}
                      onChange={(event) => setUrlToRead(event.target.value)}
                      onKeyDown={(event) => { if (event.key === "Enter") void readUrl(); }}
                      placeholder="https://example.com/article"
                      className="control-input flex-1"
                      aria-label="Page URL to read"
                    />
                    <button type="button" onClick={() => void readUrl()} disabled={urlImportBusy || !urlToRead.trim()} className="button-primary whitespace-nowrap">
                      {urlImportBusy ? "Fetching page…" : "Open reader"}
                    </button>
                  </div>
                  <p className="mt-2 text-xs text-muted">Neutron checks that the page is public and follows its robots.txt rules.</p>
                  {urlImportError && <p role="alert" className="mt-2 text-xs text-red-700">{urlImportError}</p>}
                </div>
              )}
            </div>
          </div>
        </main>
      ) : (
        <main className="flex-1 w-full">
          <div className="results-toolbar">
            <div className="max-w-5xl mx-auto px-4 sm:px-6 pt-4 pb-4 space-y-3">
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

              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
                  {SEARCH_MODES.map((m) => (
                    <button key={m.id} type="button" onClick={() => handleModeChange(m.id)} className={`mode-chip ${mode === m.id ? "mode-chip-current" : ""}`}>
                      {m.label}
                    </button>
                  ))}
                </div>
                <SearchFilterControls
                  value={filters}
                  open={filtersOpen}
                  activeCount={activeFilterCount}
                  onToggle={() => setFiltersOpen((open) => !open)}
                  onChange={setFilters}
                  onApply={() => applyFilters(filters)}
                  onClear={() => applyFilters(EMPTY_FILTERS)}
                />
              </div>
            </div>
          </div>

          <div className="max-w-4xl mx-auto px-4 sm:px-6 pt-7 pb-20">
            <div className="flex items-center justify-between text-xs text-muted mb-4 flex-wrap gap-3">
              <div className="flex items-center gap-2.5 flex-wrap">
                <span>{loading && results.length === 0 ? (slowWake ? "Waking search services…" : "Searching the index…") : `${results.length} ${results.length === 1 ? "source" : "sources"}${elapsedMs !== null ? ` · ${(elapsedMs / 1000).toFixed(2)}s` : ""}`}</span>
                {crawling && <span className="live-indicator"><span /> Checking live sources</span>}
              </div>
              {activeQuery && !loading && (
                <button
                  type="button"
                  onClick={() => runSearch(activeQuery, mode, false, true)}
                  className="text-muted hover:text-ink transition-colors inline-flex items-center gap-1.5"
                  title="Re-crawl live sources and refresh summary"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                  <span>Refresh sources</span>
                </button>
              )}
            </div>

            <CrawlProgressDrawer
              active={crawling}
              statusText={statusText}
              items={crawlItems}
            />

            {errorMsg && (
              <div className="notice-card mb-5 text-sm flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <span className="w-2 h-2 rounded-full bg-amber-600 shrink-0" />
                  <span>{errorMsg}</span>
                </div>
                {retryCountdown !== null && retryCountdown > 0 && (
                  <div className="flex items-center gap-2 text-xs shrink-0 self-end sm:self-auto">
                    <span className="text-muted">Retrying in {retryCountdown}s</span>
                    <button
                      type="button"
                      onClick={() => {
                        setRetryCountdown(null);
                        runSearch(activeQuery, mode, false, true);
                      }}
                      className="button-secondary px-3 py-1.5"
                    >
                      Retry now
                    </button>
                  </div>
                )}
              </div>
            )}

            {answer && (
              <AnswerCard
                answer={answer}
                results={results}
                onOpenReader={(target) => setReaderTarget(target)}
              />
            )}

            {results.length > 0 ? (
              <div>
                {results.map((result, idx) => (
                  <ResultCard
                    key={`${result.url}-${idx}`}
                    result={result}
                    index={idx}
                    query={activeQuery}
                    selected={idx === selectedIdx}
                    saved={savedPages.some((page) => page.url === result.url)}
                    onSave={() => toggleSavedPage(result)}
                    onOpenReader={(target) => setReaderTarget(target)}
                  />
                ))}
              </div>
            ) : !loading ? (
              <div className="py-16 text-center">
                {retryCountdown !== null && retryCountdown > 0 ? (
                  <div className="flex flex-col items-center justify-center">
                    <div className="w-5 h-5 border-2 border-white/20 border-t-white rounded-full animate-spin mb-3" />
                    <p className="text-sm text-muted">
                      Search services are waking. Retrying in {retryCountdown}s…
                    </p>
                  </div>
                ) : (
                  <>
                    <p className="text-sm text-muted">
                      No matching pages found for &ldquo;{activeQuery}&rdquo;.
                    </p>
                    <div className="mt-4 flex items-center justify-center gap-3 text-xs">
                      {mode !== "all" && (
                        <button
                          type="button"
                          onClick={() => handleModeChange("all")}
                          className="button-secondary px-3 py-1.5"
                        >
                          Search all sources
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => runSearch(activeQuery, mode)}
                        className="button-primary px-3 py-1.5"
                      >
                        Retry
                      </button>
                    </div>
                  </>
                )}
              </div>
            ) : null}
          </div>
        </main>
      )}

      <footer className="site-footer">
        <span>Neutron</span>
        <span>Private by design · Sources always visible</span>
        <a href={apiUrl("/privacy")}>Privacy</a>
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
