import React, { useEffect, useRef, useState } from "react";
import type { Trace } from "./trace";
import { pages, seconds } from "./trace";

const LOGOS = `${import.meta.env.BASE_URL || "/"}logos/`;
const SOURCES = [
  ["wikipedia", "Wikipedia"],
  ["duckduckgo", "DuckDuckGo"],
  ["hackernews", "Hacker News"],
  ["arxiv", "arXiv"],
  ["github", "GitHub"],
  ["reddit", "Reddit"],
] as const;

type NodeId = "you" | "gateway" | "search" | "crawler" | "index" | "web";
interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

const NARROW = 960;

/** Place the six parts for the width available. x and y are the centre of each box. */
function placeNodes(width: number): { height: number; boxes: Record<NodeId, Box> } {
  if (width < NARROW) {
    const half = (width - 14) / 2;
    const left = half / 2;
    const right = width - half / 2;
    return {
      height: 640,
      boxes: {
        you: { x: width / 2, y: 46, w: width * 0.72, h: 92 },
        gateway: { x: width / 2, y: 188, w: width * 0.72, h: 92 },
        search: { x: left, y: 340, w: half, h: 112 },
        crawler: { x: right, y: 340, w: half, h: 112 },
        index: { x: left, y: 526, w: half, h: 112 },
        web: { x: right, y: 546, w: half, h: 176 },
      },
    };
  }
  const w = width * 0.19;
  const wide = width * 0.215;
  return {
    height: 330,
    boxes: {
      you: { x: w / 2, y: 165, w, h: 104 },
      gateway: { x: width * 0.355, y: 165, w, h: 104 },
      search: { x: width * 0.625, y: 53, w, h: 104 },
      crawler: { x: width * 0.625, y: 277, w, h: 104 },
      index: { x: width - wide / 2, y: 53, w: wide, h: 104 },
      web: { x: width - wide / 2, y: 261, w: wide, h: 136 },
    },
  };
}

function link(from: Box, to: Box, narrow: boolean, shiftFrom = 0, shiftTo = 0): string {
  if (narrow) {
    const x1 = from.x + shiftFrom;
    const x2 = to.x + shiftTo;
    const y1 = from.y + from.h / 2;
    const y2 = to.y - to.h / 2;
    const middle = (y1 + y2) / 2;
    return `M ${x1} ${y1} C ${x1} ${middle}, ${x2} ${middle}, ${x2} ${y2}`;
  }
  const x1 = from.x + from.w / 2;
  const x2 = to.x - to.w / 2;
  const y1 = from.y + shiftFrom;
  const y2 = to.y + shiftTo;
  const middle = (x1 + x2) / 2;
  return `M ${x1} ${y1} C ${middle} ${y1}, ${middle} ${y2}, ${x2} ${y2}`;
}

interface Wire {
  id: string;
  path: string;
  used: boolean;
  /** "out" follows a request, "back" follows its reply. */
  flow?: "out" | "back";
  rounds?: number;
}

const Packets: React.FC<{ wire: Wire }> = ({ wire }) => (
  <>
    {[0, 1, 2].map((n) => (
      <circle
        key={`${wire.flow}-${n}`}
        r="4.5"
        className="packet"
        style={{
          offsetPath: `path("${wire.path}")`,
          animationDelay: `${n * 0.36}s`,
          animationDirection: wire.flow === "back" ? "reverse" : "normal",
          animationIterationCount: wire.rounds ?? "infinite",
        }}
      />
    ))}
  </>
);

interface SystemDiagramProps {
  trace: Trace;
  t: number;
  pagesIndexed?: number;
}

export const SystemDiagram: React.FC<SystemDiagramProps> = ({ trace, t, pagesIndexed }) => {
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!frame.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(frame.current);
    return () => observer.disconnect();
  }, []);

  const by = (time?: number) => time !== undefined && time <= t;
  const checked = by(trace.indexAt);
  const memory = checked && trace.fromMemory;
  const stopped = checked && !memory && !trace.usedWeb;
  const found = by(trace.sourcesAt);
  const finished = by(trace.doneAt);
  const answered = by(trace.answerAt) || finished;
  const writing = by(trace.writeFrom) && !answered;
  const read = trace.pageTimes.filter((time) => time <= t).length;
  const suggested = trace.sources.reduce((sum, item) => sum + item.found, 0);
  const asking = !found && !memory && !stopped && !answered;

  const status: Record<NodeId, string> = {
    you: finished
      ? trace.answer ? `Answer after ${seconds(trace.doneAt!)}` : `Finished after ${seconds(trace.doneAt!)}`
      : read ? `${pages(read)} on screen` : "Question sent",
    gateway: memory ? "Answered from memory" : finished ? "All sent" : read ? "Passing pages on" : checked ? "Waiting for live pages" : "Asking both sides at once",
    search: memory ? "Not needed" : writing ? "Choosing the best excerpt" : answered ? "Answer ready" : checked ? `${pages(trace.matches)} found` : "Checking stored pages",
    crawler: memory ? "Not needed" : stopped ? "Stopped, not needed" : finished ? "Saving the new pages" : read ? `${pages(read)} read` : found ? `Reading ${pages(suggested)}` : "Asking live sources",
    index: memory ? "Not needed" : checked ? `Checked in ${seconds(trace.indexAt!)}` : "Full-text search",
    web: "",
  };
  const working: Record<NodeId, boolean> = {
    you: finished,
    gateway: !finished && !memory,
    search: !memory && (!checked || writing),
    crawler: !memory && !stopped && !answered && !writing,
    index: !checked,
    web: asking,
  };

  const { height, boxes } = placeNodes(width || 1200);
  const narrow = (width || 1200) < NARROW;
  const spread = narrow ? 36 : 16;
  const wires: Wire[] = [
    { id: "ask", path: link(boxes.you, boxes.gateway, narrow), used: true, flow: finished ? "back" : read && !writing ? "back" : t < 260 ? "out" : undefined, rounds: finished ? 2 : undefined },
    { id: "check", path: link(boxes.gateway, boxes.search, narrow, -spread), used: !memory, flow: !checked || writing ? "out" : undefined },
    { id: "lookup", path: link(boxes.search, boxes.index, narrow), used: !memory, flow: !checked ? "out" : undefined },
    { id: "crawl", path: link(boxes.gateway, boxes.crawler, narrow, spread), used: !memory, flow: asking ? "out" : found && !writing && !answered ? "back" : undefined },
    { id: "web", path: link(boxes.crawler, boxes.web, narrow, narrow ? 0 : 12, narrow ? 0 : 28), used: !memory, flow: asking ? "out" : found && !writing && !answered ? "back" : undefined },
    { id: "save", path: link(boxes.crawler, boxes.index, narrow, narrow ? -spread : -30, narrow ? spread : 28), used: finished && read > 0, flow: finished && read > 0 ? "out" : undefined, rounds: 4 },
  ];

  const nodes: { id: NodeId; name: string; role: string }[] = [
    { id: "you", name: "You", role: "Browser" },
    { id: "gateway", name: "Gateway", role: "One public address" },
    { id: "search", name: "Search service", role: "Ranks and answers" },
    { id: "crawler", name: "Crawler", role: "Reads live pages" },
    { id: "index", name: "Stored index", role: pagesIndexed ? `${pagesIndexed.toLocaleString("en")} pages in Turso` : "Pages in Turso" },
    { id: "web", name: "Live web", role: "" },
  ];

  return (
    <div ref={frame} className="diagram" data-narrow={narrow} style={{ height }}>
      {width > 0 && (
        <>
          <svg width={width} height={height} aria-hidden="true">
            {wires.map((wire) => (
              <path key={wire.id} d={wire.path} className="wire" data-used={wire.used} data-active={Boolean(wire.flow)} />
            ))}
            {wires.map((wire) => wire.flow && <Packets key={wire.id} wire={wire} />)}
          </svg>
          {nodes.map(({ id, name, role }) => {
            const box = boxes[id];
            return (
              <div
                key={id}
                className="node"
                data-working={working[id]}
                data-idle={(memory && id !== "you" && id !== "gateway") || (stopped && (id === "crawler" || id === "web"))}
                style={{ left: box.x - box.w / 2, top: box.y - box.h / 2, width: box.w, height: box.h }}
              >
                <p className="node-name">{name}</p>
                {id === "web" ? (
                  <>
                    <ul className="node-sources">
                      {SOURCES.map(([key, label]) => {
                        const report = found ? trace.sources.find((item) => item.source === key) : undefined;
                        const state = report ? (report.found ? "found" : "empty") : found || memory || stopped ? "unused" : "asked";
                        return (
                          <li key={key} data-state={state} title={`${label}: ${report ? (report.found ? pages(report.found) : report.status) : state === "asked" ? "available" : "not used"}`}>
                            <img src={`${LOGOS}${key}.svg`} alt={label} />
                          </li>
                        );
                      })}
                    </ul>
                    <p className="node-status">
                      {memory || stopped
                        ? "Not needed"
                        : found
                          ? trace.sources
                              .filter((item) => item.found || item.status === "paused")
                              .sort((a, b) => b.found - a.found)
                              .slice(0, 2)
                              .map((item) => `${SOURCES.find(([key]) => key === item.source)?.[1] ?? item.source}: ${item.found || "paused"}`)
                              .join(", ") || "Nothing found"
                          : "Waiting for replies"}
                    </p>
                  </>
                ) : (
                  <>
                    <p className="node-role">{role}</p>
                    <p className="node-status">{status[id]}</p>
                  </>
                )}
              </div>
            );
          })}
        </>
      )}
    </div>
  );
};
