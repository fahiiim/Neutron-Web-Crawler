import React, { useState } from "react";
import { ArrowUpRight, Check, Copy } from "lucide-react";
import { apiUrl, getApiBaseUrl } from "../utils/api";
import { safeHttpUrl } from "../utils/format";

export const PlaygroundView: React.FC = () => {
  const [query, setQuery] = useState(
    "who invented the world wide web",
  );
  const [searchType, setSearchType] = useState<"auto" | "keyword">(
    "auto",
  );
  const [category, setCategory] = useState<string>("all");
  const [numResults, setNumResults] = useState<number>(5);
  const [subpages, setSubpages] = useState<number>(2);
  const [subpageTargets, setSubpageTargets] = useState<string>("docs, api");
  const [includeText, setIncludeText] = useState<boolean>(true);
  const [includeHighlights, setIncludeHighlights] = useState<boolean>(true);
  const [livecrawl, setLivecrawl] = useState<"fallback" | "always" | "never">(
    "fallback",
  );
  const [includeDomains, setIncludeDomains] = useState<string>("");
  const [excludeDomains, setExcludeDomains] = useState<string>("");

  const [activeCodeTab, setActiveCodeTab] = useState<
    "python" | "curl" | "typescript"
  >("python");
  const [activeViewTab, setActiveViewTab] = useState<"visual" | "json">(
    "visual",
  );
  const [copiedCode, setCopiedCode] = useState(false);
  const [copiedJson, setCopiedJson] = useState(false);

  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [responseJson, setResponseJson] = useState<any>(null);

  // The API can live on another server than this page
  const apiBase = getApiBaseUrl() || window.location.origin;

  // Build Python code snippet
  const pythonSnippet = `import requests

# Query Neutron Agent Retrieval API:
url = "${apiBase}/search"
payload = {
    "query": "${query.replace(/"/g, '\\"')}",
    "type": "${searchType}",
    "numResults": ${numResults},${
      category !== "all" ? `\n    "category": "${category}",` : ""
    }${
      includeDomains
        ? `\n    "includeDomains": [${includeDomains
            .split(",")
            .map((d) => `"${d.trim()}"`)
            .join(", ")}],`
        : ""
    }${
      excludeDomains
        ? `\n    "excludeDomains": [${excludeDomains
            .split(",")
            .map((d) => `"${d.trim()}"`)
            .join(", ")}],`
        : ""
    }
    "contents": {
        "text": ${includeText ? "True" : "False"},
        "highlights": ${includeHighlights ? "True" : "False"},
        "subpages": ${subpages},${
      subpages > 0 && subpageTargets
        ? `\n        "subpageTarget": [${subpageTargets
            .split(",")
            .map((t) => `"${t.trim()}"`)
            .join(", ")}],`
        : ""
    }
        "livecrawl": "${livecrawl}",
    },
}

response = requests.post(url, json=payload).json()
print("Resolved Search Type:", response.get("resolvedSearchType"))
print("Evaluation:", response.get("evaluation"))
for result in response.get("results", []):
    print(f"[{result.get('score', 0):.2f}] {result.get('title')} -> {result.get('url')}")
    if result.get("highlights"):
        print("  Highlights:", result.get("highlights"))
    if result.get("subpages"):
        print("  Subpages:", [sp.get("title") for sp in result.get("subpages")])
`;

  // Build cURL code snippet
  const curlSnippet = `curl -X POST "${apiBase}/search" \\
  -H "Content-Type: application/json" \\
  -d '{
    "query": "${query.replace(/"/g, '\\"')}",
    "type": "${searchType}",
    "numResults": ${numResults},${
      category !== "all" ? `\n    "category": "${category}",` : ""
    }${
      includeDomains
        ? `\n    "includeDomains": [${includeDomains
            .split(",")
            .map((d) => `"${d.trim()}"`)
            .join(", ")}],`
        : ""
    }${
      excludeDomains
        ? `\n    "excludeDomains": [${excludeDomains
            .split(",")
            .map((d) => `"${d.trim()}"`)
            .join(", ")}],`
        : ""
    }
    "contents": {
      "text": ${includeText},
      "highlights": ${includeHighlights},
      "subpages": ${subpages},
      "subpageTarget": [${subpageTargets
        .split(",")
        .map((t) => `"${t.trim()}"`)
        .join(", ")}],
      "livecrawl": "${livecrawl}"
    }
  }'`;

  // Build TypeScript fetch snippet
  const tsSnippet = `const res = await fetch("${apiBase}/search", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    query: "${query.replace(/"/g, '\\"')}",
    type: "${searchType}",
    numResults: ${numResults},${
      category !== "all" ? `\n    category: "${category}",` : ""
    }
    contents: {
      text: ${includeText},
      highlights: ${includeHighlights},
      subpages: ${subpages},
      subpageTarget: [${subpageTargets
        .split(",")
        .map((t) => `"${t.trim()}"`)
        .join(", ")}],
      livecrawl: "${livecrawl}"
    }
  })
});
const data = await res.json();
console.log(data);`;

  const getActiveCode = () => {
    switch (activeCodeTab) {
      case "python":
        return pythonSnippet;
      case "curl":
        return curlSnippet;
      case "typescript":
        return tsSnippet;
    }
  };

  const handleCopyCode = async () => {
    try {
      await navigator.clipboard.writeText(getActiveCode());
      setCopiedCode(true);
      setTimeout(() => setCopiedCode(false), 1600);
    } catch {}
  };

  const handleCopyJson = async () => {
    if (!responseJson) return;
    try {
      await navigator.clipboard.writeText(
        JSON.stringify(responseJson, null, 2),
      );
      setCopiedJson(true);
      setTimeout(() => setCopiedJson(false), 1600);
    } catch {}
  };

  const executeSearch = async () => {
    if (!query.trim()) return;
    setLoading(true);
    setErrorMsg(null);
    try {
      const inc = includeDomains
        .split(",")
        .map((d) => d.trim())
        .filter(Boolean);
      const exc = excludeDomains
        .split(",")
        .map((d) => d.trim())
        .filter(Boolean);
      const targets = subpageTargets
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);

      const requestBody: any = {
        query: query.trim(),
        type: searchType,
        numResults,
        livecrawl,
        contents: {
          text: includeText,
          highlights: includeHighlights,
          subpages,
          subpageTarget: targets,
          livecrawl,
        },
      };
      if (category !== "all") requestBody.category = category;
      if (inc.length) requestBody.includeDomains = inc;
      if (exc.length) requestBody.excludeDomains = exc;

      const res = await fetch(apiUrl("/search"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(requestBody),
      });

      const data = await res.json();
      if (!res.ok) {
        throw new Error(data?.detail || `API error ${res.status}`);
      }
      setResponseJson(data);
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to execute playground search");
    } finally {
      setLoading(false);
    }
  };

  const evaluation = responseJson?.evaluation;

  return (
    <main className="page">
      <div className="flex flex-col md:flex-row md:items-end md:justify-between gap-6 mb-10">
        <div>
          <h1 className="page-title">API playground</h1>
          <p className="mt-4 max-w-2xl text-lg text-g-dark tracking-tight">Build a search request, run it, and copy the code.</p>
        </div>
        <a href={apiUrl("/docs")} target="_blank" rel="noreferrer" className="button button-quiet self-start md:self-auto">
          API reference <ArrowUpRight />
        </a>
      </div>

      <div className="grid lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] gap-6 items-start">
        <form
          className="panel space-y-6"
          onSubmit={(e) => {
            e.preventDefault();
            void executeSearch();
          }}
        >
          <label className="field-label">
            Query
            <textarea value={query} onChange={(e) => setQuery(e.target.value)} rows={3} className="field" placeholder="A question or keywords" />
          </label>

          <div className="grid sm:grid-cols-2 gap-4">
            <label className="field-label">
              Search type
              <select value={searchType} onChange={(e) => setSearchType(e.target.value as "auto" | "keyword")} className="field">
                <option value="auto">auto</option>
                <option value="keyword">keyword</option>
              </select>
            </label>
            <label className="field-label">
              Category
              <select value={category} onChange={(e) => setCategory(e.target.value)} className="field">
                <option value="all">Any</option>
                <option value="research paper">Research papers</option>
                <option value="github">GitHub</option>
                <option value="company">Companies</option>
                <option value="news">News</option>
                <option value="blog">Blogs</option>
              </select>
            </label>
          </div>
          <p className="-mt-3 text-sm text-g-mid">Both types use the keyword index. Vector search is not available.</p>

          <div className="grid sm:grid-cols-2 gap-x-6 gap-y-4">
            <label className="field-label">
              <span className="flex justify-between">Results <span className="text-indigo tabular-nums">{numResults}</span></span>
              <input type="range" min="1" max="20" value={numResults} onChange={(e) => setNumResults(Number(e.target.value))} />
            </label>
            <label className="field-label">
              <span className="flex justify-between">Subpages per result <span className="text-indigo tabular-nums">{subpages}</span></span>
              <input type="range" min="0" max="5" value={subpages} onChange={(e) => setSubpages(Number(e.target.value))} />
            </label>
          </div>

          {subpages > 0 && (
            <label className="field-label">
              Look for subpages about
              <input type="text" value={subpageTargets} onChange={(e) => setSubpageTargets(e.target.value)} placeholder="docs, pricing, api" className="field" />
            </label>
          )}

          <fieldset>
            <legend className="text-sm font-medium text-g-dark mb-2">Read live pages</legend>
            <div className="segments !bg-white">
              {([
                ["fallback", "If needed"],
                ["always", "Always"],
                ["never", "Never"],
              ] as const).map(([value, label]) => (
                <button key={value} type="button" onClick={() => setLivecrawl(value)} aria-pressed={livecrawl === value} className="segment aria-pressed:!bg-indigo aria-pressed:!text-white">
                  {label}
                </button>
              ))}
            </div>
          </fieldset>

          <div className="flex flex-wrap gap-x-6 gap-y-3 text-[15px]">
            <label className="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={includeText} onChange={(e) => setIncludeText(e.target.checked)} className="w-[18px] h-[18px]" />
              Full page text
            </label>
            <label className="flex items-center gap-2.5 cursor-pointer">
              <input type="checkbox" checked={includeHighlights} onChange={(e) => setIncludeHighlights(e.target.checked)} className="w-[18px] h-[18px]" />
              Highlights
            </label>
          </div>

          <div className="grid sm:grid-cols-2 gap-4">
            <label className="field-label">
              Only these sites
              <input type="text" value={includeDomains} onChange={(e) => setIncludeDomains(e.target.value)} placeholder="arxiv.org, github.com" className="field" />
            </label>
            <label className="field-label">
              Leave out these sites
              <input type="text" value={excludeDomains} onChange={(e) => setExcludeDomains(e.target.value)} placeholder="pinterest.com" className="field" />
            </label>
          </div>

          <button type="submit" disabled={loading || !query.trim()} className="button button-primary w-full min-h-[50px]">
            {loading ? "Running…" : "Run request"}
          </button>
        </form>

        <div className="space-y-6 min-w-0">
          <section className="rounded-[20px] bg-black text-offblue overflow-hidden" aria-label="Request code">
            <div className="flex items-center justify-between gap-3 pl-3 pr-4 pt-3">
              <div className="flex gap-1">
                {([
                  ["python", "Python"],
                  ["curl", "cURL"],
                  ["typescript", "TypeScript"],
                ] as const).map(([value, label]) => (
                  <button
                    key={value}
                    type="button"
                    onClick={() => setActiveCodeTab(value)}
                    aria-pressed={activeCodeTab === value}
                    className={`px-3 py-1.5 rounded-lg text-sm font-medium ${activeCodeTab === value ? "bg-g-dark text-white" : "text-g-light hover:text-white"}`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <button type="button" onClick={handleCopyCode} className="inline-flex items-center gap-2 text-sm text-g-light hover:text-white">
                {copiedCode ? <Check className="w-4 h-4" /> : <Copy className="w-4 h-4" />} {copiedCode ? "Copied" : "Copy"}
              </button>
            </div>
            <pre className="code p-5 overflow-auto max-h-80">{getActiveCode()}</pre>
          </section>

          <section className="panel-line" aria-label="Response">
            <div className="flex items-center justify-between gap-3 mb-5">
              <h2 className="text-xl font-medium tracking-tight">Response</h2>
              <div className="flex items-center gap-2">
                {responseJson && (
                  <button type="button" onClick={handleCopyJson} className="text-button" aria-label="Copy the response as JSON">
                    {copiedJson ? <Check /> : <Copy />}
                  </button>
                )}
                <div className="segments">
                  <button type="button" onClick={() => setActiveViewTab("visual")} aria-pressed={activeViewTab === "visual"} className="segment">Results</button>
                  <button type="button" onClick={() => setActiveViewTab("json")} aria-pressed={activeViewTab === "json"} className="segment">JSON</button>
                </div>
              </div>
            </div>

            {loading ? (
              <div className="min-h-64 flex items-center justify-center gap-3 text-g-mid">
                <span className="spinner" /> Running the request
              </div>
            ) : errorMsg ? (
              <p role="alert" className="notice">{errorMsg}</p>
            ) : !responseJson ? (
              <p className="min-h-64 flex items-center justify-center text-center text-g-mid">Run the request to see the response here.</p>
            ) : activeViewTab === "json" ? (
              <pre className="code overflow-auto max-h-[640px]">{JSON.stringify(responseJson, null, 2)}</pre>
            ) : (
              <div>
                {responseJson.answer && (
                  <div className="panel mb-4">
                    <h3 className="mb-2 text-[15px] font-medium text-indigo">Answer</h3>
                    <p className="text-lg leading-normal tracking-tight">{responseJson.answer}</p>
                  </div>
                )}

                {evaluation && (
                  <dl className="grid sm:grid-cols-3 gap-3 mb-4">
                    {[
                      ["Relevance", evaluation.relevance_grade || "Moderate"],
                      ["Question words found", `${Math.round((evaluation.query_coverage || 0) * 100)}%`],
                      ["Answer words in sources", `${Math.round((evaluation.grounding_faithfulness || 0) * 100)}%`],
                    ].map(([name, value]) => (
                      <div key={name} className="stat flex flex-col-reverse justify-end">
                        <dt className="mt-1 text-sm text-g-mid">{name}</dt>
                        <dd className="text-2xl font-medium tracking-tight">{value}</dd>
                      </div>
                    ))}
                  </dl>
                )}

                {Array.isArray(responseJson.results) && responseJson.results.length > 0 ? (
                  responseJson.results.map((res: any, idx: number) => (
                    <article key={idx} className="py-5 border-b border-offblue last:border-0 last:pb-0">
                      <div className="flex justify-between gap-4 text-sm text-g-mid">
                        <span className="truncate">{res.url}</span>
                        {typeof res.score === "number" && <span className="shrink-0 tabular-nums">Score {res.score.toFixed(3)}</span>}
                      </div>
                      <h3 className="mt-1 text-lg font-medium leading-snug tracking-tight">
                        <a href={safeHttpUrl(res.url)} target="_blank" rel="noreferrer" className="hover:text-indigo">{res.title || res.url}</a>
                      </h3>
                      {res.highlights?.map((hl: string, hIdx: number) => (
                        <p key={hIdx} className="result-quote mt-2">{hl}</p>
                      ))}
                      {res.subpages?.length > 0 && (
                        <div className="mt-3 flex flex-wrap gap-2">
                          {res.subpages.map((sp: any, spIdx: number) => (
                            <a key={spIdx} href={safeHttpUrl(sp.url)} target="_blank" rel="noreferrer" className="link-chip">
                              <span className="truncate">{sp.title || sp.url.split("/").pop()}</span>
                              <ArrowUpRight className="w-3.5 h-3.5 shrink-0" />
                            </a>
                          ))}
                        </div>
                      )}
                    </article>
                  ))
                ) : (
                  <p className="py-10 text-center text-g-mid">No results for this query.</p>
                )}
              </div>
            )}
          </section>
        </div>
      </div>
    </main>
  );
};
