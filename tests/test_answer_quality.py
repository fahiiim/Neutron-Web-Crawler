"""Tests for passage ranking, Wikipedia search, source time limits and site pauses."""

import asyncio
import importlib.util
import json
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from spaces.crawler import app as crawler_app
from spaces.crawler import discovery, local_wiki, passages, reranker, wiki_search
from spaces.crawler.parser import is_waf_challenge_page, parse_page_content
from spaces.crawler.passages import (
    fold,
    group_by_document,
    pick_sentence,
    question_words,
    rank_passages,
    share_of_question_covered,
)
from spaces.crawler.synthesis import (
    attach_synthesis_and_excerpts,
    synthesize_grounded_answer,
    synthesize_with_gemini,
)

FILLER = "The town has a long history of trade along the river and hosts a yearly fair. " * 40


def _article(title: str, text: str, tables=()) -> dict:
    return {
        "title": title,
        "cirrusdoc": [{"source": {"title": title, "text": text, "auxiliary_text": list(tables)}}],
    }


def _response(payload=None, status=200, headers=None) -> MagicMock:
    response = MagicMock(status_code=status, headers=headers or {})
    response.json = lambda: payload or {}
    return response


class TestPassages(unittest.TestCase):
    def test_finds_an_answer_deep_inside_a_long_page(self):
        page = {
            "title": "Karl Folkers",
            "text": FILLER + "Folkers received the Award in Pure Chemistry in 1941. " + FILLER,
        }
        best = rank_passages("What year did Karl Folkers receive the Award in Pure Chemistry?", [page])[0]
        self.assertIn("1941", best.text)
        self.assertLessEqual(len(best.text), 480)

    def test_table_rows_keep_their_heading_as_context(self):
        rows = "\n\n".join(f"{year} | Winner {year}" for year in range(1950, 2010))
        page = {"title": "Eddington Medal", "text": f"## Recipients\n\nYear | Recipient\n\n{rows}"}
        best = rank_passages("Who was the 1993 recipient of the Eddington Medal?", [page])[0]
        self.assertIn("Winner 1993", best.text)

    def test_reference_lists_rank_below_prose(self):
        docs = [
            {"title": "A", "text": "Ada Lovelace wrote notes. Retrieved 3 May 2019. www.example.org ISBN 12."},
            {"title": "B", "text": "Ada Lovelace wrote notes on the Analytical Engine."},
        ]
        self.assertEqual(rank_passages("What notes did Ada Lovelace write?", docs)[0].doc_index, 1)

    def test_matches_word_forms_accents_and_spellings(self):
        self.assertEqual(len(fold("Raúl Łódź İzmir")), len("Raúl Łódź İzmir"))
        for question, text in (
            ("Raul Alfonsin", "Raúl Alfonsín"),
            ("lake width in kilometers", "The lake width is 2 kilometres"),
            ("when was he born", "Date of birth"),
            ("who founded the club", "The club's founder"),
        ):
            self.assertEqual(share_of_question_covered(question, text), 1.0, question)

    def test_question_phrasing_is_not_searched_for(self):
        self.assertEqual(question_words("how does crispr work"), ["crispr"])
        self.assertEqual(question_words("What does DNA stand for?"), ["dna"])
        self.assertEqual(question_words("fastapi routing best practices"), ["fastapi", "routing"])
        self.assertEqual(question_words("What is a tutorial?"), ["tutorial"])
        self.assertEqual(question_words("What is the name of the?"), [])
        self.assertEqual(rank_passages("what is it", [{"title": "x", "text": "it is"}]), [])

    def test_short_questions_prefer_the_opening_of_the_main_article(self):
        docs = [
            {"title": "Isleworth Mona Lisa", "text": "The Mona Lisa painting was shown in 2012. " * 3},
            {
                "title": "Mona Lisa",
                "text": "The Mona Lisa is a portrait painting by Leonardo da Vinci. "
                + FILLER
                + "Visitors to the Mona Lisa painting queue daily to see the Mona Lisa.",
            },
        ]
        best = rank_passages("Who painted the Mona Lisa?", docs)[0]
        self.assertIn("Leonardo da Vinci", best.text)

    def test_sentence_choice_looks_past_words_the_title_covers(self):
        sentences = [
            "Mount Everest attracts many climbers.",
            "Its height was measured as 8,848.86 m in 2020.",
        ]
        self.assertEqual(
            pick_sentence("How tall is Mount Everest?", "Mount Everest", sentences), sentences[1]
        )

    def test_grouping_drops_overlapping_excerpts(self):
        text = "Marie Curie won the Nobel Prize in 1903. " * 30
        grouped = group_by_document(rank_passages("When did Marie Curie win the Nobel Prize?", [{"text": text}]))
        self.assertEqual(len(grouped[0]), 1)


class TestAnswers(unittest.TestCase):
    def test_answer_quotes_the_page_that_holds_the_fact(self):
        docs = [
            {"url": "https://a.example.org/fair", "title": "Fair", "full_text": FILLER},
            {
                "url": "https://b.example.org/medal",
                "title": "Eddington Medal",
                "full_text": FILLER + "The Eddington Medal was won by Leon Mestel in 1993. " + FILLER,
            },
        ]
        answer = synthesize_grounded_answer("Who won the Eddington Medal in 1993?", docs)
        self.assertIn("Leon Mestel", answer["summary"])
        self.assertEqual(answer["citations"][0]["url"], "https://b.example.org/medal")

    def test_results_are_ordered_by_best_passage(self):
        docs = [
            {"url": "https://a.example.org/1", "title": "Fair", "snippet": "A fair.", "_full_text": FILLER},
            {
                "url": "https://a.example.org/2",
                "title": "Medal",
                "snippet": "A medal.",
                "_full_text": FILLER + "Leon Mestel won the Eddington Medal in 1993.",
            },
        ]
        results, _ = asyncio.run(
            attach_synthesis_and_excerpts("Who won the Eddington Medal in 1993?", docs)
        )
        self.assertEqual(results[0]["url"], "https://a.example.org/2")
        self.assertIn("Leon Mestel", results[0]["highlights"][0])
        self.assertNotIn("_full_text", results[0])

    def test_confidence_follows_how_much_of_the_question_is_covered(self):
        def answer_for(question):
            doc = {
                "url": "https://b.example.org/medal",
                "title": "Eddington Medal",
                "snippet": "",
                "_full_text": FILLER + "Leon Mestel won the Eddington Medal in 1993.",
            }
            return asyncio.run(attach_synthesis_and_excerpts(question, [doc]))[1]

        good = answer_for("Who won the Eddington Medal in 1993?")
        self.assertEqual(good["evaluation"]["relevance_grade"], "High")
        self.assertIsNone(answer_for("Which Eddington biography won the Hawthornden literary prize?"))

    def test_gemini_is_given_the_relevant_part_of_a_long_page(self):
        doc = {
            "url": "https://b.example.org/medal",
            "title": "Eddington Medal",
            "full_text": FILLER + "Leon Mestel won the Eddington Medal in 1993.",
        }
        post = AsyncMock(return_value=MagicMock(status_code=500))
        with patch("httpx.AsyncClient.post", post):
            asyncio.run(
                synthesize_with_gemini("Who won the Eddington Medal in 1993?", [doc], api_key="k")
            )
        prompt = post.await_args.kwargs["json"]["contents"][0]["parts"][0]["text"]
        self.assertIn("Leon Mestel", prompt)


class TestPageParsing(unittest.TestCase):
    def test_short_table_cells_are_kept_with_their_row(self):
        html = (
            "<html><head><title>Medal</title></head><body><main><p>"
            + FILLER
            + "</p><table><tr><th>Year</th><th>Name</th></tr>"
            "<tr><td>1993</td><td>Leon Mestel</td></tr></table></main></body></html>"
        )
        text = parse_page_content(html, "https://example.org/medal")["text"]
        self.assertIn("1993 | Leon Mestel", text)
        self.assertEqual(text.count("Leon Mestel"), 1)

    def test_missing_page_is_not_a_block(self):
        self.assertFalse(is_waf_challenge_page("404 Not Found", "nothing here"))
        self.assertTrue(is_waf_challenge_page("Just a moment...", ""))


class TestWikipediaSearch(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        wiki_search._pages.clear()
        wiki_search._request_times.clear()
        wiki_search._paused_until = 0.0

    def test_sends_the_names_and_any_word(self):
        by_name, any_word = wiki_search.build_phrasings(
            "What year did Karl August Folkers receive the American Chemical Society Award?"
        )
        self.assertEqual(by_name, "Karl August Folkers American Chemical Society Award")
        self.assertIn('"Karl August Folkers" OR ', any_word)
        self.assertNotIn("year", any_word)
        self.assertEqual(wiki_search.build_phrasings("  "), [])

    async def test_very_long_questions_stay_within_the_search_limit(self):
        question = "Which " + " ".join(f"Longword{number} and thing{number}" for number in range(400))
        for phrasing in wiki_search.build_phrasings(question):
            self.assertLessEqual(len(phrasing), 300)
        self.assertLessEqual(len(question_words(question)), 32)

    async def test_asks_once_more_when_wikipedia_is_busy(self):
        busy = _response({"error": {"code": "cirrussearch-too-busy-error"}})
        found = _response({"query": {"pages": [_article("Eddington Medal", "Awarded yearly.")]}})
        client = MagicMock()
        client.get = AsyncMock(side_effect=[busy, found])
        with (
            patch.object(wiki_search, "_RETRY_DELAY_SECONDS", 0),
            patch.object(wiki_search, "build_phrasings", lambda _question: ["medal"]),
        ):
            articles = await wiki_search.search_articles(client, "medal", user_agent="t")
        self.assertEqual(articles[0]["title"], "Eddington Medal")

    async def test_keeps_article_text_for_the_crawler(self):
        client = MagicMock()
        client.get = AsyncMock(
            return_value=_response({"query": {"pages": [_article("Eddington Medal", "Awarded yearly.", ["1993 Leon Mestel"])]}})
        )
        articles = await wiki_search.search_articles(client, "Eddington Medal 1993", user_agent="t")
        page = wiki_search.get_prefetched_page(articles[0]["url"])
        self.assertIn("1993 Leon Mestel", page["text"])

        with patch.object(crawler_app, "_store_document", AsyncMock(return_value=True)):
            session = MagicMock()
            session.get = AsyncMock(side_effect=AssertionError("must not download the page"))
            doc = await crawler_app.fetch_and_index_document(
                session, articles[0]["url"], query="Eddington Medal 1993", fast_live=True,
                include_full_text=True, defer_indexing=True,
            )
        self.assertIn("Leon Mestel", doc["_full_text"])

    async def test_falls_back_to_links_when_text_is_not_included(self):
        client = MagicMock()
        client.get = AsyncMock(
            return_value=_response({"query": {"pages": [{"title": "Eddington Medal", "index": 1}]}})
        )
        articles = await wiki_search.search_articles(client, "Eddington Medal", user_agent="t")
        self.assertEqual(articles[0]["url"], "https://en.wikipedia.org/wiki/Eddington_Medal")
        self.assertIsNone(wiki_search.get_prefetched_page(articles[0]["url"]))

    async def test_stops_asking_when_wikipedia_says_slow_down(self):
        client = MagicMock()
        client.get = AsyncMock(return_value=_response(status=429, headers={"retry-after": "60"}))
        await wiki_search.search_articles(client, "Eddington Medal", user_agent="t")
        sent = client.get.await_count
        self.assertEqual(await wiki_search.search_articles(client, "Leon Mestel", user_agent="t"), [])
        self.assertEqual(client.get.await_count, sent)

    async def test_stays_under_the_request_limit(self):
        client = MagicMock()
        client.get = AsyncMock(return_value=_response({"query": {"pages": []}}))
        wiki_search._request_times.extend(
            [time.monotonic()] * wiki_search._MAX_REQUESTS_PER_MINUTE
        )
        await wiki_search.search_articles(client, "Eddington Medal", user_agent="t")
        client.get.assert_not_awaited()


class TestLocalWikipedia(unittest.IsolatedAsyncioTestCase):
    """A local index answers first, and the network fills in what it cannot."""

    ARTICLE = {
        "title": "Eddington Medal",
        "text": "The Eddington Medal was won by Leon Mestel in 1993.",
        "prior": 1.0,
    }

    def setUp(self):
        TestWikipediaSearch.setUp(self)
        self.client = MagicMock()
        self.client.get = AsyncMock(
            return_value=_response({"query": {"pages": [_article("Live Article", "Live text.")]}})
        )

    async def _search(self, question):
        with (
            patch.object(wiki_search, "is_available", return_value=True),
            patch.object(
                wiki_search, "search_local_articles", AsyncMock(return_value=[dict(self.ARTICLE)])
            ),
        ):
            return await wiki_search.search_articles(self.client, question, user_agent="t")

    async def test_a_covered_question_never_leaves_the_computer(self):
        articles = await self._search("Who won the Eddington Medal in 1993?")
        self.client.get.assert_not_awaited()
        self.assertEqual([a["title"] for a in articles], ["Eddington Medal"])
        self.assertIsNotNone(wiki_search.get_prefetched_page(articles[0]["url"]))

    async def test_questions_about_now_or_not_covered_also_ask_wikipedia(self):
        for question in (
            "Who won the latest Eddington Medal?",
            "who is the holder of the Eddington Medal",
            "Which river flows through the Peruvian town of Iquitos?",
        ):
            self.client.get.reset_mock()
            titles = [a["title"] for a in await self._search(question)]
            self.client.get.assert_awaited()
            self.assertEqual(titles, ["Live Article", "Eddington Medal"], question)

    async def test_a_missing_index_changes_nothing(self):
        with patch.object(local_wiki.settings, "LOCAL_WIKI_INDEX", "/nonexistent/index"):
            self.assertFalse(local_wiki.is_available())
        with patch.object(local_wiki.settings, "LOCAL_WIKI_INDEX", ""):
            self.assertFalse(local_wiki.is_available())

    @unittest.skipUnless(importlib.util.find_spec("tantivy"), "tantivy is optional")
    async def test_builds_and_searches_a_real_index(self):
        import tantivy

        from scripts.build_wiki_index import clean_article

        facts = json.dumps([{"title": "x", "data": {"First awarded": "1953"}}])
        body = clean_article(
            "Eddington Medal",
            "# Eddington Medal\nAn astronomy prize.\n\n## Recipients\n| Year   | Name        |\n"
            "|--------|-------------|\n| 1993   | Leon Mestel |",
            facts,
        )
        self.assertIn("## Key facts\nFirst awarded: 1953", body)
        self.assertIn("| 1993 | Leon Mestel |", body)
        self.assertNotIn("---", body)
        with tempfile.TemporaryDirectory() as folder:
            writer = (index := tantivy.Index(local_wiki.create_schema(), path=folder)).writer(
                20_000_000, 1
            )
            for title, text in (("Eddington Medal", body), ("Medal", FILLER)):
                writer.add_document(tantivy.Document(title=title, body=text, prominence=5))
            writer.commit()
            writer.wait_merging_threads()
            del index
            with patch.object(local_wiki.settings, "LOCAL_WIKI_INDEX", folder):
                found = await local_wiki.search_local_articles(
                    "Who won the Eddington Medal in 1993?", ["Eddington Medal"]
                )
            local_wiki._opened.pop(folder)
        self.assertEqual(found[0]["title"], "Eddington Medal")
        self.assertIn("Leon Mestel", found[0]["text"])


class TestReranker(unittest.TestCase):
    DOCS = [{"title": "Medal", "text": ""}]

    def _passages(self, count):
        return [passages.Passage(float(count - i), 0, f"passage {i}", 1.0) for i in range(count)]

    def test_without_a_model_the_order_is_kept(self):
        found = self._passages(3)
        for folder in ("", "/nonexistent/model"):
            with patch.object(reranker.settings, "RERANK_MODEL", folder):
                self.assertEqual(reranker.rerank("q", self.DOCS, found), found)

    def test_the_model_reorders_only_the_leading_passages(self):
        found = self._passages(reranker._PASSAGES_READ + 2)
        with (
            patch.object(reranker, "_load", return_value=object()),
            patch.object(reranker, "_score", side_effect=lambda _m, _q, texts: [
                50.0 if "passage 5" in text else 0.0 for text in texts
            ]),
        ):
            order = [item.text for item in reranker.rerank("q", self.DOCS, found)]
        self.assertEqual(order[:2], ["passage 5", "passage 0"])
        self.assertEqual(order[-2:], [item.text for item in found[-2:]])

    def test_a_failing_model_does_not_break_the_search(self):
        found = self._passages(3)
        with (
            patch.object(reranker, "_load", return_value=object()),
            patch.object(reranker, "_score", side_effect=RuntimeError("bad input")),
        ):
            self.assertEqual(reranker.rerank("q", self.DOCS, found), found)


class TestDiscoveryTimeLimits(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._clear()
        self.addCleanup(self._clear)

    @staticmethod
    def _clear():
        discovery._source_failures.clear()
        discovery._source_paused_until.clear()
        wiki_search._pages.clear()

    @staticmethod
    async def _slow(*_args):
        await asyncio.sleep(30)
        return ["https://late.example.org/"]

    def _patch(self, **sources):
        async def nothing(*_args):
            return []

        names = {
            "duckduckgo": "_discover_duckduckgo_html",
            "wikipedia": "_discover_wikipedia_fulltext",
            "hackernews": "_discover_hackernews",
            "reddit": "_discover_reddit",
            "arxiv": "_discover_arxiv",
            "github": "_discover_github",
        }
        for source, name in names.items():
            patcher = patch.object(discovery, name, sources.get(source, nothing))
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_a_stalled_source_cannot_hold_up_the_search(self):
        async def github(*_args):
            return ["https://github.com/rust-lang/rust"]

        self._patch(duckduckgo=self._slow, github=github)
        started = time.perf_counter()
        with patch.object(discovery.settings, "DISCOVERY_DEADLINE_SECONDS", 0.1):
            urls, metrics = await discovery.discover_seed_urls_detailed("rust language")
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertEqual(urls, ["https://github.com/rust-lang/rust"])
        self.assertEqual({m["source"]: m["status"] for m in metrics}["duckduckgo"], "timeout")

    async def test_the_only_useful_source_is_not_cut_off_for_being_slow(self):
        url = "https://en.wikipedia.org/wiki/Eddington_Medal"

        async def slow_wikipedia(*_args):
            await asyncio.sleep(0.3)
            return [url]

        self._patch(wikipedia=slow_wikipedia)
        with patch.object(discovery.settings, "DISCOVERY_DEADLINE_SECONDS", 0.05):
            urls, _ = await discovery.discover_seed_urls_detailed("eddington medal")
        self.assertEqual(urls, [url])

    async def test_a_search_with_no_results_still_ends(self):
        self._patch(duckduckgo=self._slow, wikipedia=self._slow)
        started = time.perf_counter()
        with patch.object(discovery.settings, "DISCOVERY_MAX_SECONDS", 0.1):
            urls, _ = await discovery.discover_seed_urls_detailed("eddington medal")
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertEqual(urls, [])

    async def test_a_source_that_keeps_failing_is_paused_then_recovers(self):
        self._patch()
        for _ in range(2):
            await discovery.discover_seed_urls_detailed("rust language")
        _, metrics = await discovery.discover_seed_urls_detailed("rust language")
        statuses = {m["source"]: m["status"] for m in metrics}
        self.assertEqual(statuses["duckduckgo"], "paused")
        self.assertEqual(statuses["github"], "empty")
        discovery._record_outcome("duckduckgo", True)
        self.assertFalse(discovery._is_paused("duckduckgo"))

    async def test_a_factual_question_finishes_once_an_article_covers_it(self):
        url = "https://en.wikipedia.org/wiki/Eddington_Medal"

        async def wikipedia(*_args):
            wiki_search._store_page(
                {"url": url, "title": "Eddington Medal", "text": "Won by Leon Mestel in 1993."}
            )
            return [url]

        self._patch(duckduckgo=self._slow, wikipedia=wikipedia)
        started = time.perf_counter()
        urls, metrics = await discovery.discover_seed_urls_detailed("Who won the Eddington Medal in 1993?")
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertEqual(urls, [url])
        self.assertEqual({m["source"]: m["status"] for m in metrics}, {"wikipedia": "ok", "duckduckgo": "skipped"})
        self.assertNotIn("duckduckgo", discovery._source_failures)


class TestSitePauses(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        crawler_app._waf_domain_cooldown.clear()
        crawler_app._waf_domain_refusals.clear()
        self.addCleanup(crawler_app._waf_domain_cooldown.clear)
        self.addCleanup(crawler_app._waf_domain_refusals.clear)

    async def _fetch(self, page: str, status: int, html: str = "<html></html>"):
        response = MagicMock(status_code=status, headers={"content-type": "text/html"}, text=html)
        session = MagicMock()
        session.get = AsyncMock(return_value=response)
        with patch.object(crawler_app, "normalize_public_http_url", AsyncMock(side_effect=lambda url: url)), \
             patch.object(crawler_app.settings, "RENDERER_SERVICE_URL", ""):
            return await crawler_app.fetch_and_index_document(
                session, f"https://site.example.org/{page}", check_robots=False, fast_live=True
            )

    async def test_missing_empty_or_timed_out_pages_do_not_pause_a_site(self):
        for page, status in (("missing", 404), ("empty", 200), ("broken", 500)):
            self.assertIsNone(await self._fetch(page, status))
        with patch.object(crawler_app, "fetch_with_retry", AsyncMock(return_value=None)):
            await self._fetch("timeout", 200)
        self.assertEqual(crawler_app._get_active_waf_domains(), set())

    async def test_repeated_refusals_pause_a_site(self):
        await self._fetch("one", 403)
        self.assertEqual(crawler_app._get_active_waf_domains(), set())
        await self._fetch("two", 403)
        self.assertEqual(crawler_app._get_active_waf_domains(), {"site.example.org"})

    async def test_an_anti_bot_page_pauses_a_site_at_once(self):
        await self._fetch("home", 403, "<html><head><title>Just a moment...</title></head></html>")
        self.assertEqual(crawler_app._get_active_waf_domains(), {"site.example.org"})


class TestWaitForPages(unittest.IsolatedAsyncioTestCase):
    async def test_stragglers_are_dropped_once_there_is_enough(self):
        async def page(delay):
            await asyncio.sleep(delay)
            return {"url": "x"}

        tasks = [asyncio.create_task(page(0)) for _ in range(4)] + [asyncio.create_task(page(30))]
        started = time.perf_counter()
        with patch.object(crawler_app, "_STRAGGLER_GRACE_SECONDS", 0.05):
            await crawler_app.wait_for_pages(tasks, 20.0)
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertEqual([task.cancelled() for task in tasks], [False] * 4 + [True])


if __name__ == "__main__":
    unittest.main()
