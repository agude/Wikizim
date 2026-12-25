"""Read a Kiwix ZIM archive. No other module imports libzim."""

import html
import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from itertools import chain, count, islice, takewhile
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from libzim.reader import Archive, Entry
from libzim.search import Query, Searcher
from libzim.suggestion import SuggestionSearcher

from wikizim.inline import article_link_target
from wikizim.models import ArchiveInfo, Candidate, NotFoundError, ResolvedEntry, WikiError

MAX_REDIRECTS = 10
SUGGESTION_COUNT = 5
RESULT_BATCH_SIZE = 25

# Kiwix stores a redirect to a section as a small page that refreshes to it.
MAX_STUB_BYTES = 4096
# The target can contain unescaped quotes, so match up to the end of the tag.
STUB_TARGET = re.compile(r"""http-equiv="refresh"\s+content="\d+;\s*URL='(.*?)'"\s*/?>""", re.I)

# The index ignores none of these, and a query must match every word. A
# question would otherwise rank articles by how often they contain "what".
QUESTION_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "at",
        "be",
        "by",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "whose",
        "why",
        "with",
    ]
)


class ArticleArchive:
    def __init__(self, archive_path: Path) -> None:
        if not archive_path.is_file():
            raise WikiError(f"Archive not found: {archive_path}")
        self.archive_path = archive_path
        with self._damage_reported():
            self._archive = Archive(archive_path)
        self.snapshot_date = self._metadata("Date")

    @property
    def has_fulltext_index(self) -> bool:
        return bool(self._archive.has_fulltext_index)

    def info(self) -> ArchiveInfo:
        return ArchiveInfo(
            title=self._metadata("Title"),
            description=self._metadata("Description"),
            language=self._metadata("Language"),
            snapshot_date=self.snapshot_date,
            article_count=self._archive.article_count,
            has_title_index=self._archive.has_title_index,
            has_fulltext_index=self.has_fulltext_index,
            archive_path=str(self.archive_path),
        )

    def article_url(self, path: str) -> str:
        source = self._metadata("Source") or "en.wikipedia.org"
        # The ZIM specification asks for a URL, but mwoffliner writes a host name.
        host = urlsplit(source).netloc or source
        return f"https://{host}/wiki/{quote(path, safe='/:(),')}"

    def article_html(self, path: str) -> str:
        with self._damage_reported():
            return _decode(self._archive.get_entry_by_path(path).get_item().content)

    def resolve(self, name: str) -> ResolvedEntry:
        """Find an article by path or title, and follow its redirects."""
        with self._damage_reported():
            for path in _path_spellings(name):
                if self._archive.has_entry_by_path(path):
                    resolved = self._follow(self._archive.get_entry_by_path(path))
                    if resolved is not None:
                        return resolved
            for title in _title_spellings(name):
                if self._archive.has_entry_by_title(title):
                    resolved = self._follow(self._archive.get_entry_by_title(title))
                    if resolved is not None:
                        return resolved
        raise NotFoundError(f"No article named {name!r}.", self._suggestions(name))

    def title_matches(self, query: str) -> Iterator[ResolvedEntry]:
        """Yield distinct articles whose title, or a redirect to it, matches."""
        with self._damage_reported():
            search = SuggestionSearcher(self._archive).suggest(query)
        batches = (
            list(search.get_results(start, RESULT_BATCH_SIZE))
            for start in count(0, RESULT_BATCH_SIZE)
        )
        return self._resolve_distinct(batches)

    def text_matches(self, query: str) -> tuple[Iterator[ResolvedEntry], int]:
        """Return distinct full-text matches, and the estimated number of all."""
        text_query = Query().set_query(" ".join(keywords(query)))
        with self._damage_reported():
            search = Searcher(self._archive).search(text_query)
            estimated_total = search.get_estimated_matches()
        batches = (
            [result.path for result in search.get_results(start, RESULT_BATCH_SIZE)]
            for start in count(0, RESULT_BATCH_SIZE)
        )
        return self._resolve_distinct(batches), estimated_total

    @contextmanager
    def _damage_reported(self) -> Iterator[None]:
        try:
            yield
        except (RuntimeError, UnicodeDecodeError) as error:
            # libzim quotes the damaged bytes, and those need not be text.
            raise WikiError(f"Cannot read {self.archive_path}: {error}") from error

    def _metadata(self, name: str) -> str:
        if name not in self._archive.metadata_keys:
            return ""
        with self._damage_reported():
            return _decode(self._archive.get_metadata(name))

    def _suggestions(self, name: str) -> list[Candidate]:
        words = name.replace("_", " ")
        found = list(islice(self.title_matches(words), SUGGESTION_COUNT))
        if not found and self.has_fulltext_index:
            text_matches, _ = self.text_matches(words)
            found = list(islice(text_matches, SUGGESTION_COUNT))
        return [Candidate(entry.path, entry.title) for entry in found]

    def _resolve_distinct(self, batches: Iterable[list[str]]) -> Iterator[ResolvedEntry]:
        """Yield the articles that batches of paths lead to, up to an empty batch."""
        paths = chain.from_iterable(takewhile(bool, batches))
        followed = (self._follow(self._archive.get_entry_by_path(path)) for path in paths)
        with self._damage_reported():
            yield from distinct_articles(entry for entry in followed if entry is not None)

    def _follow(self, entry: Entry) -> ResolvedEntry | None:
        """Follow redirects to an article. Return None if they lead elsewhere."""
        requested_title = entry.title
        requested_path = entry.path
        anchor: str | None = None
        for _ in range(MAX_REDIRECTS):
            if entry.is_redirect:
                entry = entry.get_redirect_entry()
                continue
            item = entry.get_item()
            if not item.mimetype.startswith("text/html"):
                return None

            is_stub = item.size <= MAX_STUB_BYTES
            target = STUB_TARGET.search(_decode(item.content)) if is_stub else None
            if target is None:
                was_redirected = entry.path != requested_path
                return ResolvedEntry(
                    path=entry.path,
                    title=entry.title,
                    redirected_from=requested_title if was_redirected else None,
                    redirect_anchor=anchor,
                )
            href, _, fragment = html.unescape(target.group(1)).partition("#")
            anchor = unquote(fragment) or None
            path = article_link_target(href, entry.path)
            # A subject archive can redirect to an article it leaves out.
            if path is None or not self._archive.has_entry_by_path(path):
                return None
            entry = self._archive.get_entry_by_path(path)
        return None


def distinct_articles(entries: Iterable[ResolvedEntry]) -> Iterator[ResolvedEntry]:
    """Drop repeats of an article, because several redirects can lead to it."""
    seen: set[str] = set()
    for entry in entries:
        if entry.path not in seen:
            seen.add(entry.path)
            yield entry


def keywords(query: str) -> list[str]:
    """Return the words of a query without those that only phrase a question."""
    words = re.findall(r"[^\s?!]+", query)
    return [word for word in words if not _is_question_word(word, query)] or words


def _is_question_word(word: str, query: str) -> bool:
    if word.isupper() and not query.isupper():
        # A name, as in "vitamin A" or "WHO guidelines".
        return False
    return re.sub(r"['\u2019]s$", "", word.lower()) in QUESTION_WORDS


def _decode(content: bytes | memoryview) -> str:
    return bytes(content).decode("utf-8", errors="replace")


def _path_spellings(name: str) -> list[str]:
    underscored = "_".join(name.split())
    return list(dict.fromkeys([name, underscored, _capitalized(underscored)]))


def _title_spellings(name: str) -> list[str]:
    spaced = " ".join(name.replace("_", " ").split())
    return list(dict.fromkeys([spaced, _capitalized(spaced)]))


def _capitalized(name: str) -> str:
    # str.capitalize would also lower the case of the remaining letters.
    return name[:1].upper() + name[1:]
