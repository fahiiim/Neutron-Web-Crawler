import React, { useState } from "react";
import { ArrowUpRight } from "lucide-react";

const REPO = "https://github.com/fahiiim/Neutron-Web-Crawler/blob/d47867a/";

/** Counted on a full copy of English Wikipedia. "matching" articles contain at least one of the words. */
const QUESTIONS = [
  { label: "The Art of Computer Programming", question: "who wrote the art of computer programming", matching: 1_458_431, rows: 21 },
  { label: "The World Wide Web", question: "who invented the world wide web", matching: 1_792_584, rows: 21 },
  { label: "Apollo 11", question: "when did apollo 11 land on the moon", matching: 2_211_553, rows: 21 },
];

const STEPS = [
  { title: "Score before anyone asks", text: "What a word adds to a BM25 score depends on the word and the article, not on the rest of the question. So it is worked out once, while the index is built." },
  { title: "Store one row per word", text: "The row lists the articles where the word matters most, each with its score, packed with zstd." },
  { title: "Add up a few rows", text: "A question reads one row for each word and word pair, adds the scores, and has its ranking." },
  { title: "Fetch only the winners", text: "A second read brings the text of the best 14 articles. Two round trips, however common the words are." },
];

export const WikipediaIndex: React.FC = () => {
  const [picked, setPicked] = useState(0);
  const { question, matching, rows } = QUESTIONS[picked];
  const side = Math.sqrt(rows / matching);

  return (
    <section className="arch-dark" aria-labelledby="wikipedia-title">
      <div className="arch-heading">
        <h2 id="wikipedia-title" className="arch-title">Searching all of Wikipedia by reading 21 rows</h2>
        <div>
          <p>
            The slowest step above is waiting for somebody else’s search. So I built a replacement: 6.5 million articles in a form that a small SQL database can search quickly.
          </p>
          <p className="mt-4">
            <strong>Built and tested, not live yet.</strong> The public site still asks Wikipedia’s own search.
          </p>
        </div>
      </div>

      <div className="scale-tabs" role="group" aria-label="Question">
        {QUESTIONS.map((item, n) => (
          <button key={item.label} type="button" aria-pressed={n === picked} onClick={() => setPicked(n)}>{item.label}</button>
        ))}
      </div>

      <div className="scale" role="img" aria-label={`For “${question}”, ${matching.toLocaleString("en")} articles match, and Neutron reads ${rows} rows. The two squares are drawn to the same scale.`}>
        <div className="scale-big">
          <p className="scale-number">{matching.toLocaleString("en")}</p>
          <p>articles contain at least one word of “{question}”. SQLite’s own full-text ranking, FTS5, scores every one of them.</p>
        </div>
        <div className="scale-small">
          <span className="scale-ring"><span className="scale-dot" style={{ width: `calc(var(--side) * ${side.toFixed(6)})` }} /></span>
          <div>
            <p className="scale-number">{rows}</p>
            <p>rows are read by this index. The dot in the ring has the same scale as the square.</p>
          </div>
        </div>
      </div>

      <ol className="arch-steps">
        {STEPS.map((step, n) => (
          <li key={step.title}>
            <span aria-hidden="true">{n + 1}</span>
            <h3>{step.title}</h3>
            <p>{step.text}</p>
          </li>
        ))}
      </ol>

      <p className="arch-dark-note">
        These searches took 17 to 20 ms on a desktop, reading from a local file. The cost of the design: lists have a maximum length, so an article where every word is only mentioned in passing can be missed, and new articles need a rebuild.{" "}
        <a href={`${REPO}spaces/crawler/turso_wiki.py`} target="_blank" rel="noreferrer">
          Read the code <ArrowUpRight />
        </a>
      </p>
    </section>
  );
};
