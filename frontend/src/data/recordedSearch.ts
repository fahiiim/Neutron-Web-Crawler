/**
 * A real search on the public server, recorded on 26 December 2026.
 * Times are milliseconds until each event arrived, including the network.
 */
export interface TraceEvent {
  t: number;
  type: string;
  data: any;
}

export const RECORDED_QUERY = "who wrote the art of computer programming";

export const RECORDED_EVENTS: TraceEvent[] = [
  {
    "t": 483,
    "type": "cached_results",
    "data": {
      "count": 0,
      "cache_hit": false
    }
  },
  {
    "t": 1473,
    "type": "discovery_result",
    "data": {
      "source": "duckduckgo",
      "urls_found": 0,
      "status": "paused"
    }
  },
  {
    "t": 1474,
    "type": "discovery_result",
    "data": {
      "source": "wikipedia",
      "urls_found": 8,
      "status": "ok"
    }
  },
  {
    "t": 2486,
    "type": "live_result",
    "data": {
      "title": "Function (computer programming)",
      "url": "https://en.wikipedia.org/wiki/Function_(computer_programming)"
    }
  },
  {
    "t": 2487,
    "type": "live_result",
    "data": {
      "title": "Peter Wegner (computer scientist)",
      "url": "https://en.wikipedia.org/wiki/Peter_Wegner_(computer_scientist)"
    }
  },
  {
    "t": 2567,
    "type": "live_result",
    "data": {
      "title": "Jonathan Blow",
      "url": "https://en.wikipedia.org/wiki/Jonathan_Blow"
    }
  },
  {
    "t": 2568,
    "type": "live_result",
    "data": {
      "title": "Donald Knuth",
      "url": "https://en.wikipedia.org/wiki/Donald_Knuth"
    }
  },
  {
    "t": 2572,
    "type": "live_result",
    "data": {
      "title": "Computer program",
      "url": "https://en.wikipedia.org/wiki/Computer_program"
    }
  },
  {
    "t": 2575,
    "type": "live_result",
    "data": {
      "title": "Chromatic (programmer)",
      "url": "https://en.wikipedia.org/wiki/Chromatic_(programmer)"
    }
  },
  {
    "t": 2578,
    "type": "live_result",
    "data": {
      "title": "Computer",
      "url": "https://en.wikipedia.org/wiki/Computer"
    }
  },
  {
    "t": 2578,
    "type": "live_result",
    "data": {
      "title": "The Art of Computer Programming",
      "url": "https://en.wikipedia.org/wiki/The_Art_of_Computer_Programming"
    }
  },
  {
    "t": 3590,
    "type": "answer",
    "data": {
      "summary": "The Art of Computer Programming (TAOCP) is a comprehensive multi-volume monograph (Volumes 1–7) written by the computer scientist Donald Knuth presenting programming algorithms and their analysis. [1] The Art of Computer Programming The Art of Computer Programming, Volume 1: Fundamental Algorithms Author Donald Knuth Language English Genre Non-fiction Monograph Publisher Addison-Wesley Publication date 1968–present Publication place United States Media type Print (Hardcover) ISBN 0-201-03801-3 Dewey Decimal 519 LC Class QA76.75 [1] He wrote Extreme Programming Pocket Guide, was the lead author of Perl Hacks, co-wrote Perl Testing: A Developer's Notebook, and is an uncredited contributor to The Art of Agile Development. [2]",
      "citations": [
        {
          "index": 1,
          "title": "The Art of Computer Programming",
          "url": "https://en.wikipedia.org/wiki/The_Art_of_Computer_Programming"
        },
        {
          "index": 2,
          "title": "Chromatic (programmer)",
          "url": "https://en.wikipedia.org/wiki/Chromatic_(programmer)"
        }
      ]
    }
  },
  {
    "t": 3590,
    "type": "done",
    "data": {
      "cache_hit": false,
      "timings": {
        "index_ms": 157,
        "crawl_ms": 2095,
        "synth_ms": 1010,
        "total_ms": 3291
      }
    }
  }
];

export interface ScoredExcerpt {
  rank: number;
  title: string;
  /** Plain text and matched question words, in turn. */
  text: string[];
  score: number;
  parts: Record<"coverage" | "words" | "title" | "opening" | "phrase" | "answer_type" | "references", number>;
}

/** The pages of that search, scored by spaces/crawler/passages.py. */
export const SCORED = { pages: 8, characters: 344608, excerpts: 1475 };

export const SCORED_EXCERPTS: ScoredExcerpt[] = [
  {
    "rank": 1,
    "title": "The Art of Computer Programming",
    "text": [
      "The ",
      "Art",
      " of ",
      "Computer",
      " ",
      "Programming",
      " (TAOCP) is a comprehensive multi-volume monograph (Volumes 1–7) ",
      "written",
      " by the ",
      "computer",
      " scientist Donald Knuth presenting ",
      "programming",
      " algorithms and their analysis. As of 2026 it consists of published volumes 1, 2, 3, 4A, and 4B, with more expected to be released in the future."
    ],
    "score": 31.55,
    "parts": {
      "coverage": 12.0,
      "words": 8.55,
      "title": 4.0,
      "opening": 3.0,
      "phrase": 0.5,
      "answer_type": 3.5,
      "references": 0
    }
  },
  {
    "rank": 2,
    "title": "The Art of Computer Programming",
    "text": [
      "The ",
      "Art",
      " of ",
      "Computer",
      " ",
      "Programming",
      " The ",
      "Art",
      " of ",
      "Computer",
      " ",
      "Programming",
      ", Volume 1: Fundamental Algorithms ",
      "Author",
      " Donald Knuth Language English Genre Non-fiction Monograph Publisher Addison-Wesley Publication date 1968–present Publication place United States Media type Print (Hardcover) ISBN 0-201-03801-3 Dewey Decimal 519 LC Class QA76.75"
    ],
    "score": 27.09,
    "parts": {
      "coverage": 12.0,
      "words": 9.59,
      "title": 4.0,
      "opening": 0,
      "phrase": 1.0,
      "answer_type": 3.5,
      "references": -3.0
    }
  },
  {
    "rank": 4,
    "title": "Chromatic (programmer)",
    "text": [
      "Chromatic is a writer and free software ",
      "programmer",
      " best known for his work in the Perl ",
      "programming",
      " language. He lives in Hillsboro, Oregon, United States. He ",
      "wrote",
      " Extreme ",
      "Programming",
      " Pocket Guide, was the lead ",
      "author",
      " of Perl Hacks, co-",
      "wrote",
      " Perl Testing: A Developer's Notebook, and is an uncredited contributor to The ",
      "Art",
      " of Agile Development."
    ],
    "score": 26.07,
    "parts": {
      "coverage": 10.38,
      "words": 8.69,
      "title": 2.0,
      "opening": 1.5,
      "phrase": 0.0,
      "answer_type": 3.5,
      "references": 0
    }
  },
  {
    "rank": 13,
    "title": "Donald Knuth",
    "text": [
      "In addition to his writings on ",
      "computer",
      " science, Knuth, a Lutheran, is also the ",
      "author",
      " of 3:16 Bible Texts Illuminated, in which he examines the Bible by a process of systematic sampling, namely an analysis of chapter 3, verse 16 of each book. Each verse is accompanied by a rendering in calligraphic ",
      "art",
      ", contributed by a group of calligraphers led by Hermann Zapf."
    ],
    "score": 20.29,
    "parts": {
      "coverage": 10.34,
      "words": 6.46,
      "title": 0.0,
      "opening": 0,
      "phrase": 0.0,
      "answer_type": 3.5,
      "references": 0
    }
  },
  {
    "rank": 60,
    "title": "Computer",
    "text": [
      "While it is possible to ",
      "write",
      " ",
      "computer",
      " ",
      "programs",
      " as long lists of numbers (machine language) and while this technique was used with many early ",
      "computers",
      ", it is extremely tedious and potentially error-prone to do so in practice, especially for complicated ",
      "programs",
      ". Instead, each basic instruction can be given a short name that is indicative of its function and easy to remember – a mnemonic such as ADD, SUB, MULT or JUMP."
    ],
    "score": 17.09,
    "parts": {
      "coverage": 7.37,
      "words": 5.22,
      "title": 4.0,
      "opening": 0,
      "phrase": 0.5,
      "answer_type": 0.0,
      "references": 0
    }
  }
];
