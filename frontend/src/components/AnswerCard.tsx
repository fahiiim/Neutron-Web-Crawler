import React from "react";
import { ArrowUpRight, BookOpenText } from "lucide-react";
import type { AnswerCitation, GroundedAnswer, SearchResult } from "../types";
import type { ReaderTarget } from "./DocumentModal";

interface AnswerCardProps {
  answer: GroundedAnswer;
  results: SearchResult[];
  onOpenReader: (target: ReaderTarget) => void;
}

export const AnswerCard: React.FC<AnswerCardProps> = ({ answer, results, onOpenReader }) => {
  if (!answer.summary?.trim()) return null;

  const citationMap = new Map<number, AnswerCitation>();
  for (const citation of answer.citations || []) citationMap.set(citation.index, citation);

  const openCitation = (index: number) => {
    const citation = citationMap.get(index);
    const result = citation?.url ? results.find((item) => item.url === citation.url) : results[index - 1];
    const url = citation?.url || result?.url;
    if (!url) return;
    onOpenReader({
      url,
      urlHash: citation?.url_hash || result?.url_hash,
      title: citation?.title || result?.title,
    });
  };

  const tokens = answer.summary.split(/(\[\d+\])/g);

  return (
    <section aria-label="Summary from search sources" className="answer-card">
      <div className="flex items-center justify-between gap-3 mb-3">
        <div className="flex items-center gap-2.5">
          <BookOpenText className="w-4 h-4 text-accent" />
          <h2 className="text-sm font-semibold text-ink">Summary</h2>
          <span className="text-xs text-muted">From {answer.citations?.length || results.length} sources</span>
        </div>
        <span className="evidence-label">Citations open the source text</span>
      </div>

      <p className="summary-copy">
        {tokens.map((token, index) => {
          const match = /^\[(\d+)\]$/.exec(token);
          if (!match) return <React.Fragment key={index}>{token}</React.Fragment>;
          const citationIndex = Number(match[1]);
          const citation = citationMap.get(citationIndex);
          return (
            <button
              key={index}
              type="button"
              onClick={() => openCitation(citationIndex)}
              title={citation ? `${citation.domain} — ${citation.title}` : `Source ${citationIndex}`}
              className="citation-mark"
            >
              {citationIndex}
            </button>
          );
        })}
      </p>

      {answer.citations && answer.citations.length > 0 && (
        <div className="mt-5 pt-4 border-t border-line flex flex-wrap gap-2">
          {answer.citations.map((citation) => (
            <button key={citation.index} type="button" onClick={() => openCitation(citation.index)} className="citation-source" title={citation.title}>
              <span className="citation-index">{citation.index}</span>
              <span className="truncate max-w-[200px]">{citation.domain}</span>
              <ArrowUpRight className="w-3 h-3" />
            </button>
          ))}
        </div>
      )}
    </section>
  );
};
