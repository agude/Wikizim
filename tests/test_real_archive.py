"""Checks against a real Kiwix archive. Run them with `just test-archive`.

They hold for any English Wikipedia archive, so they name no articles.
"""

import os
import random
from pathlib import Path

import pytest
from libzim.reader import Archive

from wikizim.models import NotFoundError
from wikizim.wiki import ZimWiki

ARCHIVE = os.environ.get("TEST_WIKI_ZIM_PATH")
SAMPLE_SIZE = 400

pytestmark = pytest.mark.skipif(not ARCHIVE, reason="TEST_WIKI_ZIM_PATH is not set")


@pytest.fixture(scope="module")
def sampled_paths() -> list[str]:
    archive = Archive(Path(ARCHIVE or "").expanduser())
    chooser = random.Random(0)
    entries = (
        archive.get_entry_by_id(chooser.randrange(archive.entry_count))
        for _ in range(SAMPLE_SIZE * 50)
    )
    pages = (
        entry.path
        for entry in entries
        if not entry.is_redirect and entry.get_item().mimetype.startswith("text/html")
    )
    return [path for path, _ in zip(pages, range(SAMPLE_SIZE), strict=False)]


@pytest.fixture(scope="module")
def real_wiki() -> ZimWiki:
    return ZimWiki(ARCHIVE or "")


def test_archive_has_both_indexes(real_wiki: ZimWiki) -> None:
    info = real_wiki.info()
    assert info.snapshot_date
    assert info.has_title_index
    assert info.has_fulltext_index


def test_sampled_articles_have_text_and_consistent_sizes(
    real_wiki: ZimWiki, sampled_paths: list[str]
) -> None:
    read_count = 0
    for path in sampled_paths:
        try:
            outline = real_wiki.outline(path)
        except NotFoundError:
            # A subject archive has redirects to articles it leaves out.
            continue
        assert outline.article.url.startswith("https://en.wikipedia.org/wiki/"), path
        text = real_wiki.read(path, max_chars=10_000_000, include_links=False).text
        assert text, path
        assert "mw-parser-output" not in text, path
        if not outline.article.is_disambiguation:
            assert outline.total_chars == real_wiki.read(path, max_chars=1).total_chars, path
        read_count += 1
    assert read_count > SAMPLE_SIZE // 2


def test_article_is_found_by_its_own_title(real_wiki: ZimWiki, sampled_paths: list[str]) -> None:
    tried = found = 0
    for path in sampled_paths[:100]:
        try:
            entry = real_wiki.resolve(path)
        except NotFoundError:
            continue
        hits = real_wiki.search(entry.title, limit=5, snippets=False).hits
        tried += 1
        found += entry.path in [hit.path for hit in hits]
    assert tried
    assert found / tried > 0.9
