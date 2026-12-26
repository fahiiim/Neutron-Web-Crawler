import React, { useState } from "react";
import { RECORDED_QUERY, SCORED, SCORED_EXCERPTS, type ScoredExcerpt } from "../../data/recordedSearch";

const SIGNALS: { key: keyof ScoredExcerpt["parts"]; name: string; meaning: string }[] = [
  { key: "coverage", name: "Covers the question", meaning: "Share of the question found in the excerpt and its page title" },
  { key: "words", name: "Word match", meaning: "BM25, where rare words count for more" },
  { key: "title", name: "Title match", meaning: "How much of the page title the question names" },
  { key: "answer_type", name: "Right kind of answer", meaning: "“Who” needs a person’s name, best next to the word asked about" },
  { key: "opening", name: "Opening of the article", meaning: "Where articles state the basic facts" },
  { key: "phrase", name: "Words in order", meaning: "Question words that follow each other" },
  { key: "references", name: "Reference list", meaning: "Lost for ISBNs, links and citations" },
];
const LONGEST = 12;

const REASONS: Record<number, string> = {
  1: "It opens the right article and puts a person’s name close to “written by”.",
  2: "The right book, but this is its facts box. The ISBN marks it as reference material.",
  4: "A programmer who wrote books, one of them with “Art” in its title. It never says “computer”.",
  13: "The right person, but this passage is about his book on the Bible.",
  60: "It explains how programs are written and names nobody, so it cannot answer “who”.",
};

export const RankingExplorer: React.FC = () => {
  const [rank, setRank] = useState(1);
  const chosen = SCORED_EXCERPTS.find((item) => item.rank === rank) || SCORED_EXCERPTS[0];

  return (
    <section className="arch-section" aria-labelledby="ranking-title">
      <div className="arch-heading">
        <h2 id="ranking-title" className="arch-title">Choosing one excerpt out of {SCORED.excerpts.toLocaleString("en")}</h2>
        <p>
          The {SCORED.pages} pages of that search hold {SCORED.characters.toLocaleString("en")} characters. Neutron cuts them into excerpts, scores every one, and shows the best. There is no model involved: scoring all of them takes 46 ms on a desktop computer, and every point can be explained.
        </p>
      </div>

      <div className="ranking">
        <div>
          <p className="ranking-question">{RECORDED_QUERY}</p>
          <ol className="ranking-list">
            {SCORED_EXCERPTS.map((item) => (
              <li key={item.rank}>
                <button type="button" aria-pressed={item.rank === rank} onClick={() => setRank(item.rank)}>
                  <span className="ranking-place">{item.rank}</span>
                  <span className="min-w-0">
                    <span className="block truncate">{item.title}</span>
                    <span className="ranking-meter"><span style={{ width: `${(item.score / SCORED_EXCERPTS[0].score) * 100}%` }} /></span>
                  </span>
                  <span className="ranking-score">{item.score.toFixed(1)}</span>
                </button>
              </li>
            ))}
          </ol>
          <p className="mt-4 text-[15px] text-g-mid">Five of the excerpts, with their place among all of them.</p>
        </div>

        <div className="ranking-detail" aria-live="polite">
          <p className="ranking-reason">{REASONS[chosen.rank]}</p>
          <blockquote className="ranking-text">
            {chosen.text.map((part, n) => (n % 2 ? <mark key={n}>{part}</mark> : <React.Fragment key={n}>{part}</React.Fragment>))}
          </blockquote>
          <dl className="signals">
            {SIGNALS.map(({ key, name, meaning }) => {
              const value = chosen.parts[key];
              return (
                <div key={key} className="signal" data-empty={value === 0}>
                  <dt>
                    {name}
                    <span>{meaning}</span>
                  </dt>
                  <dd>
                    <span className="signal-track">
                      <span className="signal-bar" data-negative={value < 0} style={{ width: `${(Math.abs(value) / LONGEST) * 100}%` }} />
                    </span>
                    <span className="signal-value">{value > 0 ? "+" : value < 0 ? "−" : ""}{Math.abs(value).toFixed(1)}</span>
                  </dd>
                </div>
              );
            })}
          </dl>
        </div>
      </div>
    </section>
  );
};
