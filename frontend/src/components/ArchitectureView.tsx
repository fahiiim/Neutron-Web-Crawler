import React from "react";
import { ArrowUpRight, FileDown } from "lucide-react";
import { RankingExplorer } from "./architecture/RankingExplorer";
import { SearchTrace } from "./architecture/SearchTrace";
import { WikipediaIndex } from "./architecture/WikipediaIndex";

const BASE = import.meta.env.BASE_URL || "/";
const REPO = "https://github.com/fahiiim/Neutron-Web-Crawler/blob/main/";

const ACCURACY = [
  { name: "On a page it returned", value: 77 },
  { name: "In the excerpts of the top five results", value: 61.5 },
  { name: "In the written answer", value: 47 },
];

const CHOICES = [
  {
    choice: "Ask the index and the web together",
    why: "The live search starts before anyone knows whether it is needed, so its time overlaps with the index check.",
    cost: "When the index is enough, the live search was started for nothing.",
  },
  {
    choice: "Rank with arithmetic, not a model",
    why: "The free servers have 512 MB of memory and a tenth of a processor. Plain scoring fits there, and I can see why each excerpt won.",
    cost: "An answer that shares no words with the question is hard to find. “How” and “why” questions are the weakest.",
  },
  {
    choice: "Quote pages instead of writing",
    why: "Each sentence of the answer comes from a page and links to it. A language model can be switched on, but the public server runs without one.",
    cost: "Quotes read less smoothly than written prose.",
  },
  {
    choice: "Show no answer rather than a weak one",
    why: "In 200 test questions, no answer was right when its excerpt covered under 40% of the question. Those are left out.",
    cost: "Some questions get a list of pages and nothing else.",
  },
  {
    choice: "Keep the crawler in its own service",
    why: "Reading strangers’ websites is the slow and risky part. When it fails, stored pages still answer.",
    cost: "Every search crosses the network between services.",
  },
];

const FAILURES = [
  ["A source blocks the server", "After two empty replies it is skipped for ten minutes. DuckDuckGo is paused in the recording above."],
  ["One website is slow", "Once four pages are readable, the others get half a second more."],
  ["The crawler is asleep", "The gateway tries up to three times. Results from the index are already on screen."],
  ["Wikipedia stops sending text", "The crawler downloads the articles like any other page."],
  ["The visitor closes the page", "The search stops and its open requests are cancelled."],
];

const CODE = [
  ["services/gateway/app.py", "Runs both searches and streams the events you saw"],
  ["spaces/crawler/passages.py", "Cuts pages into excerpts and scores them"],
  ["spaces/crawler/discovery.py", "Asks the live sources and drops the slow ones"],
  ["spaces/crawler/wiki_search.py", "Turns a question into two Wikipedia searches"],
  ["proto/neutron/v1/neutron.proto", "The contract between the three services"],
  ["scripts/benchmark_answers.py", "Repeats the measurements on this page"],
];

const STACK = [
  ["python", "Python 3.12"],
  ["fastapi", "FastAPI"],
  ["connectrpc", "ConnectRPC"],
  ["turso", "Turso"],
  ["sqlite", "SQLite FTS5"],
  ["react", "React 18"],
  ["typescript", "TypeScript"],
  ["render", "Render"],
  ["githubpages", "GitHub Pages"],
];

export const ArchitectureView: React.FC<{ pagesIndexed?: number }> = ({ pagesIndexed }) => (
  <main className="flex-1">
    <SearchTrace pagesIndexed={pagesIndexed} />
    <RankingExplorer />
    <WikipediaIndex />

    <section className="arch-section" aria-labelledby="results-title">
      <div className="arch-heading">
        <h2 id="results-title" className="arch-title">What it gets right, and how fast</h2>
        <p>
          200 questions from OpenAI’s public SimpleQA set, run on one desktop computer on 24 December 2026 without a language model. The check is plain text matching, so these numbers cannot be compared directly with scores judged by a model.
        </p>
      </div>
      <div className="results-grid">
        <div>
          <h3 className="arch-subtitle">Where the right answer appeared</h3>
          <dl className="accuracy">
            {ACCURACY.map((item) => (
              <div key={item.name}>
                <dt>{item.name}</dt>
                <dd>
                  <span className="accuracy-track"><span style={{ width: `${item.value}%` }} /></span>
                  <span className="accuracy-value">{item.value}%</span>
                </dd>
              </div>
            ))}
          </dl>
          <p className="mt-6 max-w-xl text-g-dark">
            The gaps show where to work next. Neutron often has the right page and then shows the wrong part of it.
          </p>
        </div>
        <div>
          <h3 className="arch-subtitle">Time for one search</h3>
          <dl className="times">
            <div><dt>Desktop, median of 200</dt><dd>1.85 s</dd></div>
            <div><dt>Desktop, 90th percentile</dt><dd>2.61 s</dd></div>
            <div><dt>Free public server, the recording above</dt><dd>3.59 s</dd></div>
          </dl>
          <p className="mt-6 max-w-xl text-g-dark">
            In the recording, 1.5 s went on waiting for live sources and 1.0 s on ranking and answering with a tenth of a processor.
          </p>
        </div>
      </div>
    </section>

    <section className="arch-section arch-tint" aria-labelledby="choices-title">
      <h2 id="choices-title" className="arch-title">Design choices and what they cost</h2>
      <div className="choices">
        <div className="choice choice-head" aria-hidden="true"><span>Choice</span><span>Reason</span><span>Cost</span></div>
        {CHOICES.map((item) => (
          <div key={item.choice} className="choice">
            <h3>{item.choice}</h3>
            <p><span className="choice-label">Reason</span>{item.why}</p>
            <p><span className="choice-label">Cost</span>{item.cost}</p>
          </div>
        ))}
      </div>
    </section>

    <section className="arch-section arch-pair">
      <div>
        <h2 className="arch-title">When something fails</h2>
        <dl className="failures">
          {FAILURES.map(([problem, response]) => (
            <div key={problem}>
              <dt>{problem}</dt>
              <dd>{response}</dd>
            </div>
          ))}
        </dl>
      </div>
      <div>
        <h2 className="arch-title">Read the code</h2>
        <ul className="code-links">
          {CODE.map(([file, purpose]) => (
            <li key={file}>
              <a href={`${REPO}${file}`} target="_blank" rel="noreferrer">
                <span className="code">{file}</span>
                <span>{purpose}</span>
                <ArrowUpRight />
              </a>
            </li>
          ))}
        </ul>
        <div className="mt-7 flex flex-wrap gap-2">
          <a href={`${REPO}docs/ARCHITECTURE.md`} target="_blank" rel="noreferrer" className="button button-primary">
            Full documentation <ArrowUpRight />
          </a>
          <a href={`${BASE}Neutron_Architecture_Whitepaper.pdf`} target="_blank" rel="noreferrer" className="button button-quiet">
            <FileDown /> Earlier whitepaper (PDF)
          </a>
        </div>
        <ul className="mt-9 flex flex-wrap gap-x-6 gap-y-3" aria-label="Built with">
          {STACK.map(([file, name]) => (
            <li key={file} className="inline-flex items-center gap-2 text-[15px] text-g-dark">
              <img src={`${BASE}logos/${file}.svg`} alt="" className="w-[18px] h-[18px] object-contain grayscale" />
              {name}
            </li>
          ))}
        </ul>
      </div>
    </section>
  </main>
);
