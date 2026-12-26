import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, ArrowUpRight, RotateCcw } from "lucide-react";
import { RECORDED_EVENTS, RECORDED_QUERY, type TraceEvent } from "../../data/recordedSearch";
import { apiUrl } from "../../utils/api";
import { SystemDiagram } from "./SystemDiagram";
import { pages, readTrace, seconds, type Trace } from "./trace";

const LIVE_EVENTS = ["cached_results", "discovery_start", "discovery_result", "live_result", "answer", "done"];
const LIVE_LIMIT_MS = 75_000;
const SLOW = 1 / 3;

/** Say in one or two sentences what is happening at a moment of the search. */
function describe(trace: Trace, t: number): string {
  const by = (time?: number) => time !== undefined && time <= t;
  if (by(trace.doneAt) && !trace.answer) {
    return "No excerpt covered enough of the question, so Neutron shows the pages without an answer.";
  }
  if (by(trace.indexAt) && trace.fromMemory) {
    return "This question was asked in the last five minutes, so the gateway answers from memory.";
  }
  if (by(trace.writeFrom)) return "Every page is cut into short excerpts. The best ones become the answer.";
  const read = trace.pageTimes.filter((time) => time <= t).length;
  if (read) return `${pages(read)} read. Each one goes to the browser as soon as it is ready.`;
  if (by(trace.sourcesAt)) {
    const working = trace.sources.filter((item) => item.found);
    if (working.length === 1 && working[0].source === "wikipedia") {
      return `Wikipedia suggests ${pages(working[0].found)} and sends their text along, so nothing has to be downloaded.`;
    }
    return `The sources suggest ${pages(working.reduce((sum, item) => sum + item.found, 0))}. The crawler reads them side by side.`;
  }
  if (by(trace.indexAt)) {
    return trace.usedWeb
      ? `The index replies with ${trace.matches ? pages(trace.matches) : "no matching pages"}. The live search is already on its way.`
      : "The stored pages cover the question well, so the live search is stopped.";
  }
  return "The gateway asks the stored index and the live web at the same moment, so neither waits for the other.";
}

interface Lane {
  name: string;
  from?: number;
  to?: number;
}

function lanesOf(trace: Trace, now: number): Lane[] {
  if (trace.fromMemory) return [{ name: "Answer from memory", from: 0, to: trace.doneAt ?? now }];
  const stopped = trace.indexAt !== undefined && !trace.usedWeb;
  const lastPage = trace.pageTimes[trace.pageTimes.length - 1];
  return [
    { name: "Check the index", from: 0, to: trace.indexAt ?? now },
    { name: "Ask live sources", from: 0, to: trace.sourcesAt ?? (stopped ? trace.indexAt : trace.doneAt ?? now) },
    { name: "Read the pages", from: trace.sourcesAt, to: trace.writeFrom ?? trace.doneAt ?? lastPage ?? now },
    { name: "Rank and answer", from: trace.writeFrom, to: trace.answerAt ?? trace.doneAt ?? now },
  ];
}

export const SearchTrace: React.FC<{ pagesIndexed?: number }> = ({ pagesIndexed }) => {
  const [query, setQuery] = useState(RECORDED_QUERY);
  const [draft, setDraft] = useState("");
  const [events, setEvents] = useState<TraceEvent[]>(RECORDED_EVENTS);
  const [isLive, setIsLive] = useState(false);
  const [mode, setMode] = useState<"playing" | "streaming" | "still">("playing");
  const [slow, setSlow] = useState(true);
  const [t, setT] = useState(0);
  const [problem, setProblem] = useState("");
  const stream = useRef<EventSource | null>(null);

  const trace = useMemo(() => readTrace(events, t), [events, mode === "streaming" ? t : 0]);
  const end = mode === "streaming" ? t : trace.doneAt ?? t;
  const scale = Math.max(1000, Math.ceil((Math.max(end, mode === "streaming" ? 4000 : 0) + 1) / 500) * 500);

  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setT(RECORDED_EVENTS[RECORDED_EVENTS.length - 1].t);
      setMode("still");
    }
    return () => stream.current?.close();
  }, []);

  useEffect(() => {
    if (mode === "still") return;
    let frame = 0;
    let last = performance.now();
    const tick = (now: number) => {
      const passed = now - last;
      last = now;
      setT((value) => value + passed * (mode === "playing" && slow ? SLOW : 1));
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [mode, slow]);

  useEffect(() => {
    if (mode === "playing" && t >= end) {
      setT(end);
      setMode("still");
    }
  }, [mode, t, end]);

  const replay = useCallback(() => {
    setT(0);
    setMode("playing");
  }, []);

  const showRecording = useCallback(() => {
    stream.current?.close();
    setProblem("");
    setIsLive(false);
    setQuery(RECORDED_QUERY);
    setEvents(RECORDED_EVENTS);
    replay();
  }, [replay]);

  const runLive = (event: React.FormEvent) => {
    event.preventDefault();
    const question = draft.trim();
    if (!question || mode === "streaming") return;
    stream.current?.close();
    setProblem("");
    setIsLive(true);
    setQuery(question);
    setEvents([]);
    setT(0);
    setMode("streaming");

    const started = performance.now();
    const source = new EventSource(apiUrl(`/search/stream?${new URLSearchParams({ q: question, mode: "all" })}`));
    stream.current = source;
    const giveUp = () => {
      window.clearTimeout(timer);
      source.close();
      if (stream.current !== source) return;
      showRecording();
      setProblem("The server did not answer. Free servers sleep when nobody uses them and need about a minute to wake up. Here is the recording again.");
    };
    const timer = window.setTimeout(giveUp, LIVE_LIMIT_MS);
    source.onerror = giveUp;
    source.addEventListener("backend_error", giveUp);
    for (const type of LIVE_EVENTS) {
      source.addEventListener(type, (message) => {
        if (stream.current !== source) return;
        const at = performance.now() - started;
        let data: any = {};
        try {
          data = JSON.parse((message as MessageEvent).data);
        } catch {
          // An unreadable event still marks a moment in time
        }
        setEvents((list) => [...list, { t: at, type, data }]);
        if (type === "done") {
          window.clearTimeout(timer);
          source.close();
          setT(at);
          setMode("still");
        }
      });
    }
  };

  const finished = trace.doneAt !== undefined && t >= trace.doneAt;
  const lanes = lanesOf(trace, t);
  const at = (ms: number) => `${Math.min(100, (ms / scale) * 100)}%`;
  const ticks = Array.from({ length: Math.floor(scale / 1000) + 1 }, (_, n) => n * 1000).filter((ms) => scale <= 9000 || ms % 5000 === 0);

  return (
    <section className="stage" aria-labelledby="architecture-title">
      <div className="stage-intro">
        <h1 id="architecture-title" className="page-title">How Neutron finds an answer</h1>
        <p>
          A real search on the public server, recorded on 26 December 2026. Drag the timeline, or run your own question.
        </p>
      </div>

      {problem && <p className="notice mt-6" role="status">{problem}</p>}

      <div className="stage-question">
        <p>
          <span className="stage-label">{isLive ? "Your question, live" : "Recorded question"}</span>
          <span className="stage-query">{query}</span>
        </p>
        <form className="search-field search-field-compact stage-form" onSubmit={runLive}>
          <input
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="Ask your own question"
            aria-label="Your question"
            maxLength={256}
          />
          <button type="submit" className="button button-primary" disabled={!draft.trim() || mode === "streaming"}>
            {mode === "streaming" ? "Running" : "Run it live"} <ArrowRight />
          </button>
        </form>
      </div>

      <SystemDiagram trace={trace} t={t} pagesIndexed={pagesIndexed} />

      <div className="stage-now">
        <div className="stage-caption" aria-live={isLive ? "polite" : "off"}>
        {finished && trace.answer ? (
          <figure>
            <blockquote>{trace.answer.text}</blockquote>
            {trace.answer.title && (
              <figcaption>
                {trace.answer.url ? (
                  <a href={trace.answer.url} target="_blank" rel="noreferrer">
                    {trace.answer.title} <ArrowUpRight />
                  </a>
                ) : (
                  trace.answer.title
                )}
              </figcaption>
            )}
          </figure>
        ) : (
          <p>{describe(trace, t)}</p>
        )}
        </div>
        <p className="stage-clock" aria-hidden="true">{seconds(t)}</p>
      </div>

      <div className="lanes">
        <div className="lane-rows">
          {lanes.map((lane) => (
            <div key={lane.name} className="lane">
              <span className="lane-name">{lane.name}</span>
              <span className="lane-track">
                {lane.from !== undefined && lane.to !== undefined && lane.to > lane.from && (
                  <>
                    <span className="lane-bar lane-bar-rest" style={{ left: at(lane.from), width: at(lane.to - lane.from) }} />
                    {t > lane.from && <span className="lane-bar" style={{ left: at(lane.from), width: at(Math.min(t, lane.to) - lane.from) }} />}
                    {t >= lane.to && (
                      <span className="lane-time" style={lane.to / scale > 0.8 ? { right: `calc(${100 - (lane.from / scale) * 100}% + 8px)` } : { left: `calc(${at(lane.to)} + 8px)` }}>
                        {seconds(lane.to - lane.from)}
                      </span>
                    )}
                  </>
                )}
              </span>
            </div>
          ))}
          <div className="lane-axis" aria-hidden="true">
            {ticks.map((ms) => (
              <span key={ms} style={{ left: at(ms) }}>{ms / 1000} s</span>
            ))}
          </div>
          <div className="lane-scrub">
            <span className="lane-head" style={{ left: at(t) }} />
            <input
              type="range"
              min={0}
              max={scale}
              step={10}
              value={Math.min(t, scale)}
              disabled={mode === "streaming"}
              onChange={(event) => {
                setMode("still");
                setT(Math.min(Number(event.target.value), end));
              }}
              aria-label="Moment in the search"
              aria-valuetext={seconds(t)}
            />
          </div>
        </div>
      </div>

      <div className="stage-controls">
        <button type="button" className="button stage-button" onClick={replay} disabled={mode === "streaming"}>
          <RotateCcw /> Replay
        </button>
        <div className="segments stage-segments" role="group" aria-label="Replay speed">
          <button type="button" className="segment" aria-pressed={!slow} onClick={() => setSlow(false)}>Real speed</button>
          <button type="button" className="segment" aria-pressed={slow} onClick={() => setSlow(true)}>3× slower</button>
        </div>
        {isLive && (
          <button type="button" className="button stage-button" onClick={showRecording} disabled={mode === "streaming"}>
            Show the recording
          </button>
        )}
      </div>
    </section>
  );
};
