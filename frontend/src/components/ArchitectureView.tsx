import React, { useState } from "react";
import { ArrowRight, ArrowUpRight, FileDown } from "lucide-react";

interface ArchitectureViewProps {
  pagesIndexed?: number;
}

type ArchTab = "cloud" | "hld" | "lld" | "schema";

interface NodeSpec {
  id: string;
  title: string;
  layer: string;
  logos: { src: string; alt: string }[];
  file: string;
  summary: string;
  bullets: string[];
}

const BASE = import.meta.env.BASE_URL || "/";
const logo = (name: string) => `${BASE}logos/${name}.svg`;

const STACK_LOGOS = [
  { name: "React 18", src: logo("react") },
  { name: "TypeScript", src: logo("typescript") },
  { name: "Vite 6", src: logo("vite") },
  { name: "Tailwind v4", src: logo("tailwindcss") },
  { name: "FastAPI", src: logo("fastapi") },
  { name: "Python 3.12", src: logo("python") },
  { name: "ConnectRPC", src: logo("connectrpc") },
  { name: "Turso LibSQL", src: logo("turso") },
  { name: "SQLite FTS5", src: logo("sqlite") },
  { name: "Render Free", src: logo("render") },
  { name: "GitHub Pages", src: logo("github") },
  { name: "Gemini 2.5", src: logo("gemini") },
];

const CLOUD_NODES: NodeSpec[] = [
  {
    id: "edge",
    title: "GitHub Pages · Browser SPA",
    layer: "Edge Presentation",
    logos: [
      { src: logo("github"), alt: "GitHub Pages" },
      { src: logo("react"), alt: "React" },
      { src: logo("typescript"), alt: "TypeScript" },
    ],
    file: "frontend/src/App.tsx · .github/workflows/deploy_pages.yml",
    summary:
      "Static React 18 + Tailwind v4 client pre-connecting TLS to Render, caching hot queries in sessionStorage (5m TTL), and sanitizing Reader Markdown via marked + DOMPurify.",
    bullets: [
      "Zero external tracking scripts, zero cookies, zero referrer leaks",
      "SSE EventSource streaming with automatic JSON fallback & backend_error recovery",
      "Safe <mark> React highlighting + safeHttpUrl anchor guard",
    ],
  },
  {
    id: "gateway",
    title: "Render · neutron-gateway",
    layer: "Public Edge Coordinator",
    logos: [
      { src: logo("render"), alt: "Render" },
      { src: logo("fastapi"), alt: "FastAPI" },
      { src: logo("connectrpc"), alt: "ConnectRPC" },
    ],
    file: "services/gateway/app.py · services/common/config.py",
    summary:
      "Public REST, SSE, and GatewayService edge router coordinating SearchService and CrawlerService over pyqwest HTTPTransport + certifi TLS roots.",
    bullets: [
      "Bounded _TTLCache: 256 query slots (300s) + connected stats (30s)",
      "slowapi volatile IP rate limits (30/min search, 15/min stream, 20/min research)",
      "X-Request-Id tracing, 55s cold-start RPC envelope & 180s throttled warm-up",
    ],
  },
  {
    id: "search",
    title: "Render · neutron-search",
    layer: "Index Query & AI Synthesis",
    logos: [
      { src: logo("fastapi"), alt: "FastAPI" },
      { src: logo("python"), alt: "Python" },
      { src: logo("gemini"), alt: "Gemini 2.5" },
    ],
    file: "services/search/app.py · spaces/crawler/synthesis.py",
    summary:
      "ConnectRPC SearchService executing wide-pool stemmed FTS5 lookups, multi-signal concept re-ranking, Zstd payload hydration, and cited answer generation.",
    bullets: [
      "MetadataInterceptor enforcing constant-time hmac.compare_digest Bearer auth",
      "Fetches 3x FTS candidates in filtered modes so vertical recall stays high",
      "Gemini 2.5 Flash REST (4.5s timeout) with seamless extractive citation fallback",
    ],
  },
  {
    id: "crawler",
    title: "Render · neutron-crawler",
    layer: "Live Discovery & Ingestion",
    logos: [
      { src: logo("curl"), alt: "curl_cffi" },
      { src: logo("python"), alt: "Python" },
      { src: logo("connectrpc"), alt: "StreamCrawl" },
    ],
    file: "services/crawler/app.py · spaces/crawler/discovery.py",
    summary:
      "Server-streaming CrawlerService running 6 discovery adapters concurrently, Chrome 124 TLS-impersonated fetches, Selectolax parsing, and deduplication.",
    bullets: [
      "Strict 8.5s JIT batch deadline with clean task cancellation on client disconnect",
      "robots.txt (NeutronBot/3.0, 24h TTL) & 24h WAF cooldown domain filtering",
      "1M-slot mmh3 Bloom filter + 12KB bounded Charikar SimHash (Hamming <= 3)",
    ],
  },
  {
    id: "turso",
    title: "Turso LibSQL · FTS5 & Zstd Store",
    layer: "Serverless Persistence",
    logos: [
      { src: logo("turso"), alt: "Turso" },
      { src: logo("sqlite"), alt: "SQLite FTS5" },
    ],
    file: "migrations/03_turso_fts5_schema.sql · spaces/crawler/db_turso.py",
    summary:
      "Single-DB serverless LibSQL store unifying relational index catalog, Porter unicode61 FTS5 triggers, Zstd level-3 page Markdown blobs, and frontier queues.",
    bullets: [
      "Signed 64-bit xxHash64 keys serialized as strings past JS 2^53 - 1 safety",
      "BM25 (4.0 title, 1.5 snippet, 0.5 URL) + >= 70% multi-term quorum fallback",
      "Atomic batch writes across domains, search_index, and page_payloads",
    ],
  },
  {
    id: "web",
    title: "6 Open-Web Discovery Adapters",
    layer: "Live Data Acquisition",
    logos: [
      { src: logo("duckduckgo"), alt: "DuckDuckGo" },
      { src: logo("wikipedia"), alt: "Wikipedia" },
      { src: logo("arxiv"), alt: "arXiv" },
      { src: logo("github"), alt: "GitHub" },
      { src: logo("reddit"), alt: "Reddit" },
      { src: logo("hackernews"), alt: "HackerNews" },
    ],
    file: "spaces/crawler/discovery.py · spaces/crawler/parser.py",
    summary:
      "Two-pass domain diversity scheduler querying public APIs & HTML engines concurrently, plus optional Brave Search when configured.",
    bullets: [
      "Pass 1 enforces 1 URL per domain; Pass 2 backfills multi-article hubs cleanly",
      "Extracts __NEXT_DATA__ SSR props, JSON-LD metadata & up to 80 clean links",
      "Zero browser-side third-party requests — all crawling happens server-side",
    ],
  },
];

const SCHEMA_TABLES = [
  {
    name: "search_index",
    role: "Core URL catalog, OPIC authority & SimHash",
    cols: ["PK url_hash (INT64)", "domain_hash", "canonical_url", "title", "snippet", "opic_authority", "simhash", "crawled_at"],
  },
  {
    name: "search_fts",
    role: "Porter unicode61 FTS5 virtual table (AI/AD/AU triggers)",
    cols: ["rowid = url_hash", "title (weight 4.0)", "snippet (weight 1.5)", "canonical_url (weight 0.5)"],
  },
  {
    name: "page_payloads",
    role: "Zstandard level-3 compressed full-page Markdown",
    cols: ["PK/FK url_hash -> search_index", "compressed_text (BLOB)", "updated_at (ON DELETE CASCADE)"],
  },
  {
    name: "domains",
    role: "Per-host politeness & exponential backoff state",
    cols: ["PK domain_hash", "hostname (UNIQUE)", "crawl_delay_ms", "next_fetch_at", "total_crawled", "is_blacklisted"],
  },
  {
    name: "frontier_queue",
    role: "Leased background & sitemap discovery queue",
    cols: ["PK url_hash", "FK domain_hash -> domains", "url", "priority_score", "status (0..3)", "lease_expires_at"],
  },
  {
    name: "hot_topics",
    role: "Anonymous search frequency counters for trending & suggest",
    cols: ["PK term (<= 40 chars)", "frequency", "last_searched_at (No user/IP fields)"],
  },
];

export const ArchitectureView: React.FC<ArchitectureViewProps> = ({
  pagesIndexed,
}) => {
  const [tab, setTab] = useState<ArchTab>("cloud");
  const [selectedNodeId, setSelectedNodeId] = useState<string>("gateway");
  const selectedNode =
    CLOUD_NODES.find((n) => n.id === selectedNodeId) || CLOUD_NODES[0];

  const tabs: { id: ArchTab; label: string }[] = [
    { id: "cloud", label: "Services" },
    { id: "hld", label: "How a search runs" },
    { id: "lld", label: "Inside the engine" },
    { id: "schema", label: "Database and limits" },
  ];

  const facts = [
    { value: "$0", label: "a month, on free hosting" },
    { value: "3", label: "services talking over ConnectRPC" },
    {
      value: typeof pagesIndexed === "number" && pagesIndexed > 0 ? pagesIndexed.toLocaleString() : "FTS5",
      label: typeof pagesIndexed === "number" && pagesIndexed > 0 ? "pages in the index" : "full-text index in Turso",
    },
    { value: "0", label: "accounts, cookies or trackers" },
  ];

  return (
    <main className="page">
      <div className="grid lg:grid-cols-[minmax(0,1fr)_auto] items-end gap-8">
        <div>
          <h1 className="page-title">How Neutron works</h1>
          <p className="mt-5 max-w-2xl text-lg text-g-dark tracking-tight">
            A search engine, a live web crawler and an answer writer that cites its sources, built as three small services on free hosting.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <a href={`${BASE}Neutron_Architecture_Whitepaper.pdf`} target="_blank" rel="noreferrer" className="button button-primary">
            <FileDown /> Whitepaper (PDF)
          </a>
          <a href="https://github.com/fahiiim/Neutron-Web-Crawler/blob/main/docs/ARCHITECTURE.md" target="_blank" rel="noreferrer" className="button button-quiet">
            Full documentation <ArrowUpRight />
          </a>
        </div>
      </div>

      <dl className="mt-12 grid grid-cols-2 lg:grid-cols-4 gap-3">
        {facts.map((fact) => (
          <div key={fact.label} className="stat flex flex-col-reverse justify-end">
            <dt className="mt-1.5 text-[15px] text-g-dark">{fact.label}</dt>
            <dd className="stat-value">{fact.value}</dd>
          </div>
        ))}
      </dl>

      <ul className="mt-8 flex flex-wrap gap-x-7 gap-y-3" aria-label="Built with">
        {STACK_LOGOS.map((item) => (
          <li key={item.name} className="inline-flex items-center gap-2 text-[15px] text-g-dark">
            <img src={item.src} alt="" className="w-[18px] h-[18px] object-contain grayscale" />
            {item.name}
          </li>
        ))}
      </ul>

      <div className="mt-14 mb-8 overflow-x-auto [scrollbar-width:none]">
        <div className="segments">
          {tabs.map((item) => (
            <button key={item.id} type="button" onClick={() => setTab(item.id)} aria-pressed={tab === item.id} className="segment whitespace-nowrap">
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {tab === "cloud" && (
        <section className="grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-6 items-start">
          <div className="grid sm:grid-cols-2 gap-3">
            {CLOUD_NODES.map((node) => {
              const active = node.id === selectedNode.id;
              return (
                <button
                  key={node.id}
                  type="button"
                  onClick={() => setSelectedNodeId(node.id)}
                  aria-pressed={active}
                  className={`text-left rounded-[18px] p-5 transition-colors ${active ? "bg-indigo text-white" : "bg-offblue hover:bg-pastel"}`}
                >
                  <span className="flex items-center gap-2 h-5">
                    {node.logos.map((l) => (
                      <img key={l.alt} src={l.src} alt={l.alt} title={l.alt} className={`object-contain grayscale ${active ? "w-[22px] h-[22px] p-[3px] rounded-md bg-white" : "w-[18px] h-[18px]"}`} />
                    ))}
                  </span>
                  <span className="mt-5 block text-lg font-medium leading-tight tracking-tight">{node.title}</span>
                  <span className={`mt-1 block text-[15px] ${active ? "text-offblue" : "text-g-dark"}`}>{node.layer}</span>
                </button>
              );
            })}
          </div>

          <aside className="panel-line lg:sticky lg:top-24">
            <h2 className="section-title">{selectedNode.title}</h2>
            <p className="mt-3 text-g-dark">{selectedNode.summary}</p>
            <ul className="mt-5 space-y-3">
              {selectedNode.bullets.map((b) => (
                <li key={b} className="grid grid-cols-[8px_1fr] gap-3 text-[15px]">
                  <span className="mt-2 w-2 h-2 rounded-full bg-indigo" />
                  <span>{b}</span>
                </li>
              ))}
            </ul>
            <p className="mt-6 pt-4 border-t border-g-light code text-g-mid break-words">{selectedNode.file}</p>
          </aside>
        </section>
      )}

      {tab === "hld" && (
        <section>
          <h2 className="section-title">Stored pages first, live pages when needed</h2>
          <p className="mt-3 max-w-2xl text-g-dark">
            Live reading starts when fewer than <code className="code-inline">JIT_CACHE_THRESHOLD = 5</code> stored pages match, and stops after{" "}
            <code className="code-inline">LIVE_JIT_DEADLINE_SECONDS = 8.5</code>.
          </p>
          <ol className="mt-8 grid md:grid-cols-3 gap-3">
            <li className="panel">
              <h3 className="text-xl font-medium tracking-tight">1. Recent searches</h3>
              <p className="mt-3 text-[15px] text-g-dark">
                The browser keeps results for 5 minutes and the gateway keeps 256 searches for 300 seconds, so a repeated search returns at once.{" "}
                <code className="code-inline">?refresh=true</code> skips both.
              </p>
            </li>
            <li className="panel">
              <h3 className="text-xl font-medium tracking-tight">2. The index</h3>
              <p className="mt-3 text-[15px] text-g-dark">
                <code className="code-inline">SearchService.QueryIndex</code> ranks stored pages with FTS5 BM25, loads the text of the best five, and writes a cited answer with Gemini 2.5 Flash or by quoting the pages.
              </p>
            </li>
            <li className="panel">
              <h3 className="text-xl font-medium tracking-tight">3. The live web</h3>
              <p className="mt-3 text-[15px] text-g-dark">
                <code className="code-inline">CrawlerService.StreamCrawl</code> asks six discovery sources, reads the pages they suggest, and streams each result to the browser as it arrives.
              </p>
            </li>
          </ol>

          <h3 className="mt-12 text-xl font-medium tracking-tight">Events sent by /search/stream</h3>
          <ol className="mt-4 flex flex-wrap items-center gap-2">
            {[
              "cached_results",
              "discovery_start",
              "discovery_result",
              "crawl_start",
              "crawl_success",
              "live_result",
              "answer",
              "done",
            ].map((ev, i, arr) => (
              <li key={ev} className="flex items-center gap-2">
                <span className="code px-3 py-1.5 rounded-lg bg-offblue">{ev}</span>
                {i < arr.length - 1 && <ArrowRight className="w-4 h-4 text-g-mid" />}
              </li>
            ))}
          </ol>
        </section>
      )}

      {tab === "lld" && (
        <section>
          <h2 className="section-title">From a question to an index query</h2>
          <p className="mt-3 max-w-2xl text-g-dark">
            What happens in <code className="code-inline">spaces/crawler/db_turso.py</code> before SQLite FTS5 is asked.
          </p>
          <ol className="mt-8 grid md:grid-cols-2 xl:grid-cols-4 gap-3">
            {[
              { title: "1. The question", body: '"what is the main purpose of the joining in SQL"' },
              { title: "2. Filler words removed", body: '["joining", "sql"]' },
              { title: "3. Word forms added", body: '("joining" OR "join" OR "joins" OR "joined") AND "sql"' },
              { title: "4. Results ranked again", body: "Title +4.0, URL and snippet +1.5, authority +1.5, boilerplate -4.0" },
            ].map((step) => (
              <li key={step.title} className="panel">
                <h3 className="font-medium">{step.title}</h3>
                <p className="mt-3 code break-words">{step.body}</p>
              </li>
            ))}
          </ol>

          <div className="mt-12 grid lg:grid-cols-2 gap-x-14 gap-y-10">
            {[
              {
                title: "Made for a tenth of a processor",
                points: [
                  ["12 KB SimHash limit", "Duplicate checks read only the start of a page, so a 2 MB article costs no more than a short one."],
                  ["80 links per page", "Encyclopedia pages can hold thousands of navigation links. Only the first 80 useful ones are looked at."],
                  ["1M-slot Bloom filter", "Known addresses are skipped without asking the database."],
                  ["Zstd level 3", "Page text is stored compressed in Turso."],
                ],
              },
              {
                title: "Safe between services and in the browser",
                points: [
                  ["Authenticated calls", "Every call between services, including streams, is checked with a constant-time comparison."],
                  ["64-bit page numbers", "Sent as text, because JavaScript rounds numbers above 2^53 - 1."],
                  ["Cleaned page text", "Reader pages pass through DOMPurify, snippets are plain text, and only http and https links open."],
                ],
              },
            ].map((group) => (
              <div key={group.title}>
                <h3 className="text-xl font-medium tracking-tight">{group.title}</h3>
                <dl className="mt-3">
                  {group.points.map(([name, text]) => (
                    <div key={name} className="py-4 border-t border-g-light">
                      <dt className="font-medium">{name}</dt>
                      <dd className="mt-1 text-[15px] text-g-dark">{text}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            ))}
          </div>
        </section>
      )}

      {tab === "schema" && (
        <section>
          <h2 className="section-title">Tables in Turso</h2>
          <div className="mt-6 grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {SCHEMA_TABLES.map((tbl) => (
              <div key={tbl.name} className="panel">
                <h3 className="font-mono text-base font-medium">{tbl.name}</h3>
                <p className="mt-1 text-[15px] text-g-dark">{tbl.role}</p>
                <ul className="mt-4 pt-3 border-t border-g-light space-y-0.5">
                  {tbl.cols.map((col) => <li key={col} className="code break-words">{col}</li>)}
                </ul>
              </div>
            ))}
          </div>

          <h2 className="section-title mt-14">Time limits</h2>
          <div className="mt-6 space-y-5 max-w-3xl">
            {[
              { label: "Reading one live page", time: "3.5 s", pct: 41 },
              { label: "Gemini answer, before falling back to quotes", time: "4.5 s", pct: 53 },
              { label: "All live reading for one search", time: "8.5 s", pct: 100 },
            ].map((row) => (
              <div key={row.label}>
                <div className="flex justify-between gap-4">
                  <span>{row.label}</span>
                  <span className="font-medium tabular-nums">{row.time}</span>
                </div>
                <div className="mt-2 h-2 rounded-full bg-offblue overflow-hidden">
                  <div className="h-full rounded-full bg-indigo" style={{ width: `${row.pct}%` }} />
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </main>
  );
};
