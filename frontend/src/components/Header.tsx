import React, { useState } from "react";
import { Bookmark, ChevronDown, Database, Menu, X } from "lucide-react";
import { apiUrl } from "../utils/api";

interface HeaderProps {
  onGoHome: () => void;
  onOpenSaved: () => void;
  onOpenStats: () => void;
  onOpenArchitecture: () => void;
  onOpenPlayground: () => void;
  currentView?: "search" | "architecture" | "playground" | "saved";
  pagesIndexed?: number;
  savedCount?: number;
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
}) => {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [developersOpen, setDevelopersOpen] = useState(false);

  const closeMobile = () => setMobileOpen(false);

  return (
    <header className="site-header">
      <div className="max-w-6xl mx-auto px-4 sm:px-6 h-[68px] flex items-center justify-between gap-6">
        <button type="button" onClick={onGoHome} className="brand-mark" aria-label="Neutron home">
          <span className="brand-symbol" aria-hidden="true">N</span>
          <span>Neutron</span>
        </button>

        <nav className="hidden sm:flex items-center gap-1.5 text-sm">
          <button type="button" onClick={onGoHome} className={`nav-link ${currentView === "search" ? "nav-link-current" : ""}`}>Search</button>
          <button type="button" onClick={onOpenSaved} className={`nav-link inline-flex items-center gap-2 ${currentView === "saved" ? "nav-link-current" : ""}`}>
            <Bookmark className="w-3.5 h-3.5" /> Saved
            {savedCount > 0 && <span className="nav-count">{savedCount}</span>}
          </button>
          <button type="button" onClick={onOpenStats} className="nav-link inline-flex items-center gap-2">
            <Database className="w-3.5 h-3.5" /> Index
            {typeof pagesIndexed === "number" && pagesIndexed > 0 && <span className="nav-count">{pagesIndexed.toLocaleString()}</span>}
          </button>
          <div className="relative">
            <button type="button" onClick={() => setDevelopersOpen((open) => !open)} className={`nav-link inline-flex items-center gap-1.5 ${currentView === "playground" || currentView === "architecture" ? "nav-link-current" : ""}`} aria-expanded={developersOpen}>
              Developers <ChevronDown className={`w-3.5 h-3.5 transition-transform ${developersOpen ? "rotate-180" : ""}`} />
            </button>
            {developersOpen && (
              <div className="developer-menu">
                <button type="button" onClick={() => { onOpenPlayground(); setDevelopersOpen(false); }} className="developer-menu-item">API Playground</button>
                <a href={apiUrl("/docs")} target="_blank" rel="noreferrer" onClick={() => setDevelopersOpen(false)} className="developer-menu-item">API reference</a>
                <button type="button" onClick={() => { onOpenArchitecture(); setDevelopersOpen(false); }} className="developer-menu-item">Architecture</button>
              </div>
            )}
          </div>
          <a href={apiUrl("/privacy")} className="nav-link">Privacy</a>
        </nav>

        <button type="button" onClick={() => setMobileOpen((open) => !open)} aria-label="Toggle navigation" className="mobile-menu-button sm:hidden">
          {mobileOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
        </button>
      </div>

      {mobileOpen && (
        <nav className="mobile-navigation sm:hidden">
          <button type="button" onClick={() => { onGoHome(); closeMobile(); }}>Search</button>
          <button type="button" onClick={() => { onOpenSaved(); closeMobile(); }}>Saved pages{savedCount ? ` (${savedCount})` : ""}</button>
          <button type="button" onClick={() => { onOpenStats(); closeMobile(); }}>Index overview</button>
          <button type="button" onClick={() => { onOpenPlayground(); closeMobile(); }}>API Playground</button>
          <button type="button" onClick={() => { onOpenArchitecture(); closeMobile(); }}>Architecture</button>
          <a href={apiUrl("/docs")} target="_blank" rel="noreferrer" onClick={closeMobile}>API reference</a>
          <a href={apiUrl("/privacy")} onClick={closeMobile}>Privacy</a>
        </nav>
      )}
    </header>
  );
};
