import type { TraceEvent } from "../../data/recordedSearch";

export interface SourceReport {
  source: string;
  found: number;
  status: string;
}

export interface Trace {
  indexAt?: number;
  matches: number;
  fromMemory: boolean;
  /** False when the stored index was enough and the live search was stopped. */
  usedWeb: boolean;
  sources: SourceReport[];
  sourcesAt?: number;
  pageTimes: number[];
  writeFrom?: number;
  answerAt?: number;
  answer?: { text: string; title: string; url: string };
  doneAt?: number;
}

/** With no news from the crawler for this long, the pages are taken to be complete. */
const QUIET_MS = 400;
const MAX_ANSWER_CHARS = 280;

function readAnswer(data: any): Trace["answer"] {
  const summary = String(data?.summary || "");
  const cited = summary.match(/^(.*?)\s*\[(\d+)\]/s);
  const text = (cited ? cited[1] : summary).trim();
  if (!text) return undefined;
  const sources: any[] = Array.isArray(data?.citations) ? data.citations : [];
  const source = sources.find((item) => String(item?.index) === cited?.[2]) || sources[0];
  const url = String(source?.url || "");
  return {
    text: text.length > MAX_ANSWER_CHARS ? `${text.slice(0, MAX_ANSWER_CHARS).replace(/\s+\S*$/, "")}…` : text,
    title: String(source?.title || ""),
    url: /^https?:\/\//i.test(url) ? url : "",
  };
}

/** Work out what happened in a search from the events the server sent. */
export function readTrace(events: TraceEvent[], now: number): Trace {
  const trace: Trace = { matches: 0, fromMemory: false, usedWeb: false, sources: [], pageTimes: [] };
  let writingMs: number | undefined;
  for (const { t, type, data } of events) {
    if (type === "cached_results") {
      trace.indexAt = t;
      trace.matches = Number(data?.count) || 0;
      trace.fromMemory = Boolean(data?.cache_hit);
    } else if (type === "discovery_start") {
      trace.usedWeb = true;
    } else if (type === "discovery_result") {
      trace.usedWeb = true;
      trace.sourcesAt = t;
      trace.sources.push({ source: String(data?.source), found: Number(data?.urls_found) || 0, status: String(data?.status) });
    } else if (type === "live_result") {
      trace.pageTimes.push(t);
    } else if (type === "answer") {
      trace.answerAt = t;
      trace.answer = readAnswer(data);
    } else if (type === "done") {
      trace.doneAt = t;
      writingMs = Number(data?.timings?.synth_ms) || undefined;
    }
  }
  const lastPage = trace.pageTimes[trace.pageTimes.length - 1];
  if (lastPage !== undefined) {
    const end = trace.answerAt ?? trace.doneAt;
    if (end !== undefined) trace.writeFrom = Math.max(lastPage, writingMs ? end - writingMs : lastPage);
    else if (now - lastPage > QUIET_MS) trace.writeFrom = lastPage;
  }
  return trace;
}

export const seconds = (ms: number, digits = 2) => `${(ms / 1000).toFixed(digits)} s`;
export const pages = (count: number) => `${count} ${count === 1 ? "page" : "pages"}`;
