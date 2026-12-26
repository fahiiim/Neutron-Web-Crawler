"""Tests for the Wikipedia search database kept in Turso."""

import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np

from scripts import build_turso_wiki as builder
from spaces.crawler import turso_wiki, wiki_search, wiki_store as store

ARTICLES = [  # best known first
    ("Medal", "A medal is a small piece of metal given as an award. " * 8),
    ("Eddington Medal", "The Eddington Medal is an astronomy prize. In 1993 it was won by Leon Mestel."),
    ("Canberra", "Canberra is the capital city of Australia."),
    ("Zürich", "Zürich is the largest city in Switzerland."),
]


def _write_database(path, with_text=2):
    """Write a small database by hand, straight from the format's own functions."""
    lists = {}
    for doc, (title, body) in enumerate(ARTICLES):
        for field, keys in ((0, store.term_keys(body)), (1, store.term_keys(title) + store.pair_keys(title))):
            for key in keys:
                lists.setdefault(key, {}).setdefault(doc, [0, 0])[field] = 12
    database = sqlite3.connect(path)
    for statement in store.SCHEMA:
        database.execute(statement)
    for bucket, keys in store.group_by_bucket(lists).items():
        sizes = [len(lists[key]) for key in keys]
        rows = [(doc, *scores) for key in keys for doc, scores in sorted(lists[key].items())]
        docs, body, title = zip(*rows)
        packed = store.pack_bucket(
            [store.fingerprint_of(key) for key in keys], sizes, sizes, docs, body, title
        )
        database.execute("INSERT INTO wiki_terms VALUES (?, ?)", (bucket, packed))
    dictionary = b"is the capital city of an astronomy prize medal"
    codec = store.TextCodec(dictionary)
    database.execute(
        "INSERT INTO wiki_titles VALUES (0, ?)", (store.pack_titles([t for t, _ in ARTICLES]),)
    )
    for doc, (title, body) in enumerate(ARTICLES[:with_text]):
        database.execute("INSERT INTO wiki_text VALUES (?, ?)", (doc, codec.pack(title, body)))
    meta = {
        "version": b"1",
        "articles": str(len(ARTICLES)).encode(),
        "articles_with_text": str(with_text).encode(),
        "levels": np.full(1001, len(ARTICLES), "<u4").tobytes(),
        "dictionary": dictionary,
    }
    database.executemany("INSERT INTO wiki_meta VALUES (?, ?)", meta.items())
    database.commit()
    database.close()


class TestStorageFormat(unittest.TestCase):
    def test_a_word_reads_back_exactly_from_a_shared_row(self):
        docs = [[5, 70_000, 6_499_999], [0], [1, 2, 3, 300]]
        packed = store.pack_bucket(
            [11, 22, 33], [900, 1, 4], [3, 1, 4], sum(docs, []), range(1, 9), [0] * 7 + [31]
        )
        frequency, listed, body, title = store.read_word(packed, 11)
        self.assertEqual((frequency, listed.tolist(), body.tolist()), (900, docs[0], [1, 2, 3]))
        self.assertEqual(store.read_word(packed, 22)[1].tolist(), docs[1])
        frequency, listed, body, title = store.read_word(packed, 33)
        self.assertEqual((listed.tolist(), title.tolist()), (docs[2], [0, 0, 0, 31]))
        self.assertIsNone(store.read_word(packed, 44))

    def test_words_match_across_forms_and_accents(self):
        self.assertEqual(store.term_keys("Zürich's medals"), store.term_keys("zurich medal"))
        self.assertEqual(store.term_keys("What is the of"), [])
        self.assertEqual(len(store.pair_keys("New York City")), 2)

    def test_the_row_and_fingerprint_come_from_different_parts_of_the_key(self):
        key = (0xABCDE << 44) | (0x12345678 << 12) | 0xFFF
        self.assertEqual((store.bucket_of(key), store.fingerprint_of(key)), (0xABCDE, 0x12345678))


class TestTursoWikiSearch(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "wiki.db")
        _write_database(self.path)
        self.wiki = turso_wiki.TursoWiki()
        self.addAsyncCleanup(self.wiki.close)
        address = patch.object(turso_wiki.settings, "WIKI_DATABASE_URL", f"file:{self.path}")
        address.start()
        self.addCleanup(address.stop)

    async def test_finds_the_article_named_in_the_question(self):
        found = await self.wiki.search("Who won the Eddington Medal in 1993?", limit=3)
        self.assertEqual([item["title"] for item in found], ["Eddington Medal", "Medal"])
        self.assertIn("Leon Mestel", found[0]["text"])

    async def test_articles_without_stored_text_still_come_back(self):
        found = await self.wiki.search("What is the capital of Australia?", limit=3)
        self.assertEqual(found[0], {"title": "Canberra", "text": ""})
        self.assertEqual((await self.wiki.search("zurich", limit=1))[0]["title"], "Zürich")

    async def test_nothing_to_find(self):
        self.assertEqual(await self.wiki.search("xylophone", limit=3), [])
        self.assertEqual(await self.wiki.search("what is it", limit=3), [])

    async def test_a_broken_database_is_not_retried_on_every_search(self):
        with patch.object(turso_wiki.settings, "WIKI_DATABASE_URL", "file:/nonexistent/x.db"):
            self.assertEqual(await self.wiki.search("Eddington Medal", limit=3), [])
            with patch.object(turso_wiki.libsql_client, "create_client") as connect:
                self.assertEqual(await self.wiki.search("Eddington Medal", limit=3), [])
                connect.assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec("pyarrow"), "pyarrow is optional")
    async def test_the_builder_writes_a_searchable_database(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        with tempfile.TemporaryDirectory() as folder:
            data, work, out = Path(folder), Path(folder) / "work", Path(folder) / "wiki.db"
            (data / "parts").mkdir()
            work.mkdir()
            rows = [
                {"title": t, "text": b, "infoboxes": "[]", "wikidata_id": f"Q{10 ** n}", "bytes_html": 900}
                for n, (t, b) in enumerate(ARTICLES + ARTICLES[:1], 1)
            ]
            pq.write_table(pa.Table.from_pylist(rows), data / "parts" / "00-0000.parquet")
            (work / "average.json").write_text(json.dumps({"words": 12}))
            (work / "dictionary").write_bytes(b"is the capital city of")
            builder.prepare(data, work, 1)
            builder.index_words(work, 1, 100)
            builder.export(work, out, 1.0)
            with patch.object(turso_wiki.settings, "WIKI_DATABASE_URL", f"file:{out}"):
                found = await self.wiki.search("Who won the Eddington Medal in 1993?", limit=5)
        self.assertEqual([item["title"] for item in found], ["Eddington Medal", "Medal"])
        self.assertIn("Leon Mestel", found[0]["text"])


class _LocalTurso(builder.Turso):
    """Turso's interface on a local file, so uploads can be tested without a network."""

    def __init__(self, path):
        self.path, self.fail_after = path, None

    def run(self, *statements):
        database = sqlite3.connect(self.path)
        results = []
        for sql, values in statements:
            if self.fail_after is not None and sql.startswith("INSERT"):
                self.fail_after -= 1
                if self.fail_after < 0:
                    raise SystemExit("connection lost")
            rows = database.execute(sql, values).fetchall()
            results.append({"rows": [[self._value(v) for v in row] for row in rows]})
        database.commit()
        database.close()
        return results


class TestUpload(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source, self.target = Path(folder.name) / "wiki.db", Path(folder.name) / "live.db"
        _write_database(self.source)
        with sqlite3.connect(self.target) as live:
            live.execute("CREATE TABLE search_index (url TEXT)")
            live.execute("INSERT INTO search_index VALUES ('https://example.org')")
        self.turso = _LocalTurso(self.target)

    async def _titles(self):
        wiki = turso_wiki.TursoWiki()
        self.addAsyncCleanup(wiki.close)
        with patch.object(turso_wiki.settings, "WIKI_DATABASE_URL", f"file:{self.target}"):
            return [x["title"] for x in await wiki.search("Who won the Eddington Medal?", limit=3)]

    async def test_a_stopped_upload_stays_hidden_and_then_resumes(self):
        self.turso.fail_after = 5
        with self.assertRaises(SystemExit):
            builder.upload(self.turso, self.source, 1.0, batch_mb=0.0001)
        self.assertEqual(await self._titles(), [])
        self.turso.fail_after = None
        builder.upload(self.turso, self.source, 1.0, batch_mb=0.0001)
        self.assertEqual(await self._titles(), ["Eddington Medal", "Medal"])
        self.assertEqual(self.turso.number("SELECT count(*) FROM search_index"), 1)

    def test_refuses_to_outgrow_the_plan_or_mix_two_builds(self):
        with self.assertRaisesRegex(SystemExit, "over"):
            builder.upload(self.turso, self.source, 0.00001, 1.0)
        self.assertFalse(self.turso.has_tables())
        builder.upload(self.turso, self.source, 1.0, 1.0)
        with sqlite3.connect(self.source) as other:
            other.execute("UPDATE wiki_meta SET value = x'31' WHERE name = 'articles'")
        with self.assertRaisesRegex(SystemExit, "another build"):
            builder.upload(self.turso, self.source, 1.0, 1.0)


class TestSearchFlowWithTurso(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        wiki_search._pages.clear()
        self.addCleanup(wiki_search._pages.clear)

    async def _search(self, question, stored, fetched):
        self.request = AsyncMock(return_value=fetched)
        with (
            patch.object(wiki_search, "is_available", return_value=False),
            patch.object(wiki_search.turso_wiki, "is_configured", return_value=True),
            patch.object(wiki_search.turso_wiki, "search", AsyncMock(return_value=stored)),
            patch.object(wiki_search, "_request_articles", self.request),
        ):
            return await wiki_search.search_articles(MagicMock(), question, user_agent="t")

    async def test_stored_text_needs_no_request_to_wikipedia(self):
        stored = [{"title": "Eddington Medal", "text": ARTICLES[1][1]}]
        found = await self._search("Who won the Eddington Medal in 1993?", stored, [])
        self.assertEqual([item["title"] for item in found], ["Eddington Medal"])
        self.request.assert_not_awaited()

    async def test_missing_text_is_fetched_for_all_articles_in_one_request(self):
        stored = [{"title": "Eddington Medal", "text": ""}, {"title": "Medal", "text": ""}]
        fetched = [{"title": "Eddington Medal", "text": ARTICLES[1][1]}]
        found = await self._search("Who won the Eddington Medal in 1993?", stored, fetched)
        self.assertEqual([item["title"] for item in found], ["Eddington Medal"])
        self.request.assert_awaited_once()
        self.assertEqual(self.request.await_args.args[1]["titles"], "Eddington Medal|Medal")

    async def test_wikipedia_search_is_the_fallback(self):
        found = await self._search(
            "Who won the Eddington Medal in 1993?", [], [{"title": "Live", "text": "Live text."}]
        )
        self.assertEqual([item["title"] for item in found], ["Live"])
        self.assertIn("gsrsearch", self.request.await_args.args[1])


if __name__ == "__main__":
    unittest.main()
