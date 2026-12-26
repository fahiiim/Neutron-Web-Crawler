import React, { useEffect, useRef, useState } from "react";
import { ArrowRight, History, Loader2, Search, X } from "lucide-react";
import { apiUrl } from "../utils/api";

interface SearchBarProps {
  query: string;
  onChange: (value: string) => void;
  onSubmit: (query: string) => void;
  loading?: boolean;
  compact?: boolean;
  recentQueries?: string[];
  onClearRecent?: () => void;
  inputRef?: React.RefObject<HTMLInputElement>;
}

export const SearchBar: React.FC<SearchBarProps> = ({
  query,
  onChange,
  onSubmit,
  loading = false,
  compact = false,
  recentQueries = [],
  onClearRecent,
  inputRef: externalRef,
}) => {
  const internalRef = useRef<HTMLInputElement>(null);
  const resolvedRef = externalRef || internalRef;
  const containerRef = useRef<HTMLDivElement | null>(null);

  const [focused, setFocused] = useState(false);
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [activeIndex, setActiveIndex] = useState(-1);

  useEffect(() => {
    const handleOutside = (e: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(e.target as Node)
      ) {
        setFocused(false);
      }
    };
    document.addEventListener("mousedown", handleOutside);
    return () => document.removeEventListener("mousedown", handleOutside);
  }, []);

  useEffect(() => {
    const trimmed = query.trim();
    if (!focused || trimmed.length < 2) {
      setSuggestions([]);
      return;
    }

    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const res = await fetch(
          apiUrl(`/suggest?q=${encodeURIComponent(trimmed)}&limit=6`),
          { signal: controller.signal },
        );
        if (!res.ok) return;
        const data = await res.json();
        const items: string[] = Array.isArray(data?.suggestions)
          ? data.suggestions
          : Array.isArray(data)
            ? data
            : [];
        setSuggestions(
          items
            .filter((s) => typeof s === "string" && s.toLowerCase() !== trimmed.toLowerCase())
            .slice(0, 6),
        );
      } catch {
        // Ignore aborted or failed suggestion fetches
      }
    }, 120);

    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [query, focused]);

  const showRecent = focused && query.trim().length === 0 && recentQueries.length > 0;
  const showSuggestions = focused && suggestions.length > 0 && query.trim().length >= 2;
  const dropdownItems = showRecent
    ? recentQueries.slice(0, 5)
    : showSuggestions
      ? suggestions
      : [];

  useEffect(() => {
    setActiveIndex(-1);
  }, [query, focused]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const chosen =
      activeIndex >= 0 && dropdownItems[activeIndex]
        ? dropdownItems[activeIndex]
        : query;
    const trimmed = chosen.trim();
    if (!trimmed) return;
    setFocused(false);
    onChange(trimmed);
    onSubmit(trimmed);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (dropdownItems.length === 0) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((prev) => (prev + 1) % dropdownItems.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((prev) =>
        prev <= 0 ? dropdownItems.length - 1 : prev - 1,
      );
    } else if (e.key === "Escape") {
      setFocused(false);
      resolvedRef.current?.blur();
    }
  };

  return (
    <div ref={containerRef} className="relative w-full">
      <form
        onSubmit={handleSubmit}
        role="search"
        className={`search-field ${focused ? "search-field-focused" : ""} ${compact ? "search-field-compact" : ""}`}
      >
        <Search className={`shrink-0 text-indigo ${compact ? "w-5 h-5" : "w-6 h-6"}`} />
        <input
          ref={resolvedRef}
          type="text"
          value={query}
          onChange={(e) => onChange(e.target.value)}
          onFocus={() => setFocused(true)}
          onKeyDown={handleKeyDown}
          placeholder="Ask a question or search"
          aria-label="Search query"
          autoComplete="off"
          spellCheck="false"
        />

        {query.length > 0 && (
          <button
            type="button"
            onClick={() => {
              onChange("");
              resolvedRef.current?.focus();
            }}
            aria-label="Clear query"
            className="p-1.5 text-g-mid hover:text-black"
          >
            <X className="w-5 h-5" />
          </button>
        )}

        <button
          type="submit"
          disabled={loading || !query.trim()}
          aria-label="Submit search"
          className="search-submit"
        >
          {!compact && <span>Search</span>}
          {loading ? <Loader2 className="w-5 h-5 animate-spin" /> : <ArrowRight className="w-5 h-5" />}
        </button>
      </form>

      {dropdownItems.length > 0 && (
        <div className="search-options">
          {showRecent && (
            <div className="flex items-center justify-between px-3.5 pt-1.5 pb-2 text-sm text-g-mid">
              <span>Recent searches</span>
              {onClearRecent && (
                <button type="button" onClick={onClearRecent} className="hover:text-indigo">
                  Clear
                </button>
              )}
            </div>
          )}
          <ul>
            {dropdownItems.map((item, idx) => (
              <li key={item}>
                <button
                  type="button"
                  onMouseDown={(e) => {
                    e.preventDefault();
                    setFocused(false);
                    onChange(item);
                    onSubmit(item);
                  }}
                  className={`search-option ${idx === activeIndex ? "search-option-active" : ""}`}
                >
                  {showRecent ? <History /> : <Search />}
                  <span className="truncate">{item}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
};
