import React from "react";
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

  const citations = answer.citations || [];

  return (
    <section aria-label="Answer from search sources" className="answer mb-6">
      <div>
        <h2 className="mb-4 text-[15px] font-medium text-indigo">Answer</h2>
        <p className="answer-text">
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
                title={citation ? `${citation.domain}: ${citation.title}` : `Source ${citationIndex}`}
                aria-label={`Read source ${citationIndex}`}
                className="citation"
              >
                {citationIndex}
              </button>
            );
          })}
        </p>
      </div>

      {citations.length > 0 && (
        <div>
          <h3 className="mb-3 text-[15px] font-medium">Sources used</h3>
          {citations.map((citation) => (
            <button key={citation.index} type="button" onClick={() => openCitation(citation.index)} className="answer-source" title={citation.title}>
              <span className="text-sm text-indigo font-medium tabular-nums leading-6">{citation.index}</span>
              <span className="min-w-0">
                <span className="answer-source-title block truncate text-[15px] font-medium">{citation.title || citation.domain}</span>
                <span className="block truncate text-sm text-g-mid">{citation.domain}</span>
              </span>
            </button>
          ))}
        </div>
      )}
    </section>
  );
};
