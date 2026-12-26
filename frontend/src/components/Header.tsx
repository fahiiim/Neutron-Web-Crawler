import React, { useEffect, useRef, useState } from "react";
import { ChevronDown, Menu, X } from "lucide-react";
import { apiUrl } from "../utils/api";
import { BrandMark } from "./BrandMark";

interface HeaderProps {
  onGoHome: () => void;
  onOpenSaved: () => void;
  onOpenStats: () => void;
  onOpenArchitecture: () => void;
  onOpenPlayground: () => void;
  currentView?: "search" | "architecture" | "playground" | "saved" | "privacy";
  pagesIndexed?: number;
  savedCount?: number;
  /** "indigo" blends into the home page's hero. */
  tone?: "light" | "indigo";
}

export const Header: React.FC<HeaderProps> = ({
  onGoHome,
  onOpenSaved,
  onOpenStats,
  onOpenArchitecture,
  onOpenPlayground,
  currentView = "search",
  pagesIndexed,
  savedCount = 0,
  tone = "light",
}) => {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [developersOpen, setDevelopersOpen] = useState(false);
  const developersRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!developersOpen) return;
    const onPointer = (event: MouseEvent) => {
      if (!developersRef.current?.contains(event.target as Node)) setDevelopersOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setDevelopersOpen(false);
    };
    document.addEventListener("mousedown", onPointer);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      window.removeEventListener("keydown", onKey);
    };
  }, [developersOpen]);

  const current = (active: boolean) => (active ? ("page" as const) : undefined);
  const inDevelopers = currentView === "playground" || currentView === "architecture";
  const pick = (action: () => void) => () => {
    action();
    setDevelopersOpen(false);
    setMobileOpen(false);
  };

  return (
    <header className="site-header" data-tone={tone}>
      <div className="site-header-row">
        <button type="button" onClick={pick(onGoHome)} className="brand" aria-label="Neutron home">
          <BrandMark />
          <span>Neutron</span>
        </button>

        <nav className="hidden md:flex items-center gap-1" aria-label="Main">
          <button type="button" onClick={onGoHome} className="nav-link" aria-current={current(currentView === "search")}>Search</button>
          <button type="button" onClick={onOpenSaved} className="nav-link" aria-current={current(currentView === "saved")}>
            Saved
            {savedCount > 0 && <span className="nav-count">{savedCount}</span>}
          </button>
          <button type="button" onClick={onOpenStats} className="nav-link">
            Index
            {typeof pagesIndexed === "number" && pagesIndexed > 0 && <span className="nav-count">{pagesIndexed.toLocaleString()}</span>}
          </button>
          <div className="relative" ref={developersRef}>
            <button type="button" onClick={() => setDevelopersOpen((open) => !open)} className="nav-link" aria-current={current(inDevelopers)} aria-expanded={developersOpen}>
              Developers <ChevronDown className={`w-4 h-4 transition-transform ${developersOpen ? "rotate-180" : ""}`} />
            </button>
            {developersOpen && (
              <div className="menu">
                <button type="button" onClick={pick(onOpenPlayground)} className="menu-item">API playground</button>
                <a href={apiUrl("/docs")} target="_blank" rel="noreferrer" onClick={() => setDevelopersOpen(false)} className="menu-item">API reference</a>
                <button type="button" onClick={pick(onOpenArchitecture)} className="menu-item">Architecture</button>
              </div>
            )}
          </div>
        </nav>

        <button type="button" onClick={() => setMobileOpen((open) => !open)} aria-label="Toggle navigation" aria-expanded={mobileOpen} className="md:hidden p-2 -mr-2">
          {mobileOpen ? <X className="w-6 h-6" /> : <Menu className="w-6 h-6" />}
        </button>
      </div>

      {mobileOpen && (
        <nav className="mobile-nav md:hidden" aria-label="Main">
          <button type="button" onClick={pick(onGoHome)}>Search</button>
          <button type="button" onClick={pick(onOpenSaved)}>Saved pages{savedCount ? ` (${savedCount})` : ""}</button>
          <button type="button" onClick={pick(onOpenStats)}>Index overview</button>
          <button type="button" onClick={pick(onOpenPlayground)}>API playground</button>
          <button type="button" onClick={pick(onOpenArchitecture)}>Architecture</button>
          <a href={apiUrl("/docs")} target="_blank" rel="noreferrer" onClick={() => setMobileOpen(false)}>API reference</a>
        </nav>
      )}
    </header>
  );
};
