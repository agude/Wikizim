"""Search and read an offline Wikipedia archive."""

import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from itertools import chain, islice
from pathlib import Path
from typing import Literal

from wikizim.archive import ArticleArchive, distinct_articles, keywords
from wikizim.article import INFOBOX_ID, LEAD_ID, Article, join_blocks, parse_article, starts_table
from wikizim.inline import TextOptions, cited_labels
from wikizim.models import (
    ArchiveInfo,
    ArticleHeader,
    ArticleOutline,
    Block,
    Candidate,
    FindResult,
    NotFoundError,
    Passage,
    PassageParagraph,
    ReadResult,
    ResolvedEntry,
    SearchHit,
    SearchMode,
    SearchResult,
    Section,
    SectionSummary,
    Spans,
    UsageError,
)

DEFAULT_MAX_CHARS = 10_000
SNIPPET_CHARS = 240
# Title matches are precise, but a common word has dozens. Leave most of the
# first page to full-text matches.
AUTO_TITLE_HITS = 3

# Finds the spans of a paragraph that match a query.
SpanFinder = Callable[[str], list[tuple[int, int]]]


class ZimWiki:
    def __init__(self, zim_path: str | Path) -> None:
        self._archive = ArticleArchive(Path(zim_path).expanduser())

    def info(self) -> ArchiveInfo:
        return self._archive.info()

    def resolve(self, article: str) -> ResolvedEntry:
        return self._archive.resolve(article)

    def search(
        self,
        query: str,
        *,
        mode: SearchMode = "auto",
        limit: int = 10,
        offset: int = 0,
        snippets: bool = True,
    ) -> SearchResult:
        """Find articles. Auto mode puts a few title matches before text matches."""
        if not query.strip():
            raise UsageError("The search query is empty.")
        _require_at_least(1, limit=limit)
        _require_at_least(0, offset=offset)

        warnings: list[str] = []
        if mode != "title" and not self._archive.has_fulltext_index:
            warnings.append("This archive has no full-text index. Searching titles only.")
            mode = "title"

        matches, estimated_total = self._matches(query, mode)
        # One match more than the page holds tells whether another page follows.
        entries = list(islice(matches, offset, offset + limit + 1))
        return SearchResult(
            query=query,
            mode=mode,
            offset=offset,
            hits=[self._describe_hit(entry, query, snippets) for entry in entries[:limit]],
            estimated_total=estimated_total,
            next_offset=offset + limit if len(entries) > limit else None,
            snapshot_date=self._archive.snapshot_date,
            warnings=warnings,
        )

    def outline(self, article: str, *, include_lead: bool = True) -> ArticleOutline:
        entry, parsed = self._load_to_read(article, TextOptions())
        lead_blocks = parsed.sections[0].blocks
        return ArticleOutline(
            article=self._header(entry, parsed),
            total_chars=_size_of(parsed.sections),
            infobox_field_count=len(parsed.infobox.blocks),
            hatnotes=[block.text for block in lead_blocks if block.kind == "hatnote"],
            lead=_text_of(block for block in lead_blocks if block.kind != "hatnote")
            if include_lead
            else None,
            sections=[
                SectionSummary(
                    section.id,
                    section.title,
                    section.depth,
                    _size_of(parsed.section_tree(section.id)),
                )
                for section in parsed.sections
            ],
        )

    def find(
        self,
        article: str,
        query: str,
        *,
        regex: bool = False,
        case_sensitive: bool = False,
        context: int = 1,
        limit: int = 10,
    ) -> FindResult:
        """Find paragraphs in one article, with neighboring paragraphs.

        A match in the header of a table counts as one in its first row. The
        passages of a disambiguation page have links, but only the text that a
        reader sees is searched.

        A phrase that occurs nowhere falls back to paragraphs that contain
        all of its words. Matching ignores accents unless it is case-sensitive.
        """
        if not query.strip():
            raise UsageError("The query is empty.")
        _require_at_least(1, limit=limit)
        _require_at_least(0, context=context)

        entry, parsed = self._load(article, TextOptions())
        sections = [parsed.infobox, *parsed.sections]
        matched_by: Literal["phrase", "all_words", "regex"] = "regex" if regex else "phrase"
        find_spans = (
            _regex_finder(query, case_sensitive) if regex else _phrase_finder(query, case_sensitive)
        )
        matches = [_find_blocks(section, find_spans) for section in sections]
        if not any(matches) and not regex and len(query.split()) > 1:
            matched_by = "all_words"
            find_spans = _all_words_finder(query, case_sensitive)
            matches = [_find_blocks(section, find_spans) for section in sections]
        total = sum(len(matched) for matched in matches)

        # Links change the text of a block, but not which blocks there are.
        linked = self._with_needed_links(entry, parsed, TextOptions())
        passages: list[Passage] = []
        remaining = limit
        for section, matched in zip([linked.infobox, *linked.sections], matches, strict=True):
            shown = matched[:remaining]
            passages += _section_passages(section, shown, find_spans, context)
            remaining -= len(shown)
        return FindResult(
            article=self._header(entry, parsed),
            query=query,
            matched_by=matched_by,
            total_matches=total,
            passages=passages,
            truncated=total > limit,
        )

    def read(
        self,
        article: str,
        *,
        sections: list[str] | None = None,
        include_subsections: bool = True,
        offset: int = 0,
        max_chars: int = DEFAULT_MAX_CHARS,
        include_links: bool = False,
        include_refs: bool = False,
    ) -> ReadResult:
        """Read an article, or some of its sections, up to max_chars.

        The offset counts characters of the text that the same sections and
        options produce. Cited notes come in addition to max_chars.
        """
        _require_at_least(1, max_chars=max_chars)
        _require_at_least(0, offset=offset)

        options = TextOptions(include_links=include_links, include_refs=include_refs)
        entry, parsed = self._load_to_read(article, options)
        chosen = _choose_sections(parsed, sections, include_subsections)
        blocks = [block for section in chosen for block in section.blocks]
        page = _Page(blocks, offset, max_chars)
        return ReadResult(
            article=self._header(entry, parsed),
            section_ids=[section.id for section in chosen],
            text=page.text,
            offset=page.offset,
            total_chars=page.total_chars,
            truncated=page.end < page.total_chars,
            next_offset=page.end if page.end < page.total_chars else None,
            infobox_field_count=len(parsed.infobox.blocks),
            notes={
                label: parsed.notes[label]
                for label in cited_labels(page.text)
                if label in parsed.notes
            },
        )

    def _matches(self, query: str, mode: SearchMode) -> tuple[Iterator[ResolvedEntry], int | None]:
        """Return distinct articles in order, and the estimated text matches."""
        if mode == "title":
            return self._archive.title_matches(query), None
        text_matches, estimated_total = self._archive.text_matches(query)
        if mode == "fulltext":
            return text_matches, estimated_total
        first_titles = islice(self._archive.title_matches(query), AUTO_TITLE_HITS)
        return distinct_articles(chain(first_titles, text_matches)), estimated_total

    def _load(self, name: str, options: TextOptions) -> tuple[ResolvedEntry, Article]:
        entry = self._archive.resolve(name)
        return entry, self._parse(entry, options)

    def _load_to_read(self, name: str, options: TextOptions) -> tuple[ResolvedEntry, Article]:
        entry, parsed = self._load(name, options)
        return entry, self._with_needed_links(entry, parsed, options)

    def _with_needed_links(
        self, entry: ResolvedEntry, parsed: Article, options: TextOptions
    ) -> Article:
        """Add links to a disambiguation page, because they are its content."""
        if parsed.is_disambiguation and not options.include_links:
            return self._parse(entry, replace(options, include_links=True))
        return parsed

    def _parse(self, entry: ResolvedEntry, options: TextOptions) -> Article:
        return parse_article(
            self._archive.article_html(entry.path),
            entry.path,
            entry.title,
            options,
            entry.redirect_anchor,
        )

    def _header(self, entry: ResolvedEntry, parsed: Article) -> ArticleHeader:
        return ArticleHeader(
            path=entry.path,
            title=entry.title,
            url=self._archive.article_url(entry.path),
            snapshot_date=self._archive.snapshot_date,
            redirected_from=entry.redirected_from,
            redirect_section_id=parsed.anchor_section_id,
            is_disambiguation=parsed.is_disambiguation,
        )

    def _describe_hit(self, entry: ResolvedEntry, query: str, snippets: bool) -> SearchHit:
        parsed = self._parse(entry, TextOptions())
        section, snippet = _best_snippet(parsed, query) if snippets else (parsed.sections[0], "")
        return SearchHit(
            path=entry.path,
            title=entry.title,
            via_redirect=entry.redirected_from,
            is_disambiguation=parsed.is_disambiguation,
            size_chars=_size_of(parsed.sections),
            section_count=len(parsed.sections),
            snippet=snippet,
            snippet_section_id=section.id if snippets else "",
            snippet_section_title=section.title if snippets else "",
        )


class _Page:
    """The part of some blocks that starts at an offset and fits a limit."""

    def __init__(self, blocks: list[Block], offset: int, max_chars: int) -> None:
        full_text, starts = join_blocks(blocks)
        self.total_chars = len(full_text)
        if offset and offset >= self.total_chars:
            raise UsageError(f"Offset {offset} is past the end ({self.total_chars} characters).")

        # An offset between two blocks means the start of the second.
        while full_text.startswith("\n", offset):
            offset += 1
        self.offset = offset
        self.end = _page_end(full_text, starts, offset, max_chars)
        self.text = full_text[offset : self.end].strip("\n")
        header = _resumed_table_header(blocks, starts, offset)
        if header:
            self.text = f"{header}\n{self.text}"


def _resumed_table_header(blocks: list[Block], starts: list[int], offset: int) -> str:
    """Return the header of the table that a page starts in the middle of."""
    if offset not in starts:
        return ""
    index = starts.index(offset)
    header = blocks[index].table_header
    is_resumed = index > 0 and blocks[index - 1].table_header is header
    return header if is_resumed else ""


def _page_end(text: str, starts: list[int], offset: int, max_chars: int) -> int:
    limit = offset + max_chars
    if limit >= len(text):
        return len(text)
    block_starts = [start for start in starts if offset < start <= limit]
    if block_starts:
        return block_starts[-1]
    # One block is longer than the whole page, so break it between words.
    last_space = text.rfind(" ", offset + 1, limit)
    return last_space + 1 if last_space > offset else limit


def _choose_sections(
    parsed: Article, names: list[str] | None, include_subsections: bool
) -> list[Section]:
    if not names:
        return parsed.sections
    chosen: dict[str, Section] = {}
    for name in names:
        section = _find_section(parsed, name)
        is_tree = include_subsections and section.id not in (INFOBOX_ID, LEAD_ID)
        for member in parsed.section_tree(section.id) if is_tree else [section]:
            chosen.setdefault(member.id, member)
    return list(chosen.values())


def _find_section(parsed: Article, name: str) -> Section:
    """Match an ID, then a whole heading, then part of one heading."""
    wanted = _fold(name.strip())
    # The command prints an ID in brackets, so accept it that way.
    wanted_id = wanted.removeprefix("[").removesuffix("]")
    infobox = [parsed.infobox] if parsed.infobox.blocks else []
    for section in [*infobox, *parsed.sections]:
        if section.id == wanted_id:
            return section

    exact = [section for section in parsed.sections if _fold(section.title) == wanted]
    partial = [section for section in parsed.sections if wanted and wanted in _fold(section.title)]
    matches = exact or partial
    if len(matches) == 1:
        return matches[0]

    problem = "matches several sections" if matches else "matches no section"
    raise NotFoundError(
        f"{name!r} {problem} of {parsed.title!r}.",
        [
            Candidate(section.id, section.title)
            for section in matches or [*infobox, *parsed.sections]
        ],
    )


def _best_snippet(parsed: Article, query: str) -> tuple[Section, str]:
    """Pick the earliest paragraph that contains the most query words.

    An infobox field is chosen only if no paragraph is as good.
    """
    words = _query_words(query)
    best_section, best_block, best_score = parsed.sections[0], Block("paragraph", ""), -1
    for section in [*parsed.sections, parsed.infobox]:
        for block in section.blocks:
            if block.kind in ("heading", "hatnote", "code"):
                continue
            folded = _fold(block.text)
            score = sum(any(_find_word(folded, word)) for word in words)
            if score > best_score:
                best_section, best_block, best_score = section, block, score
    return best_section, _excerpt(best_block, words)


def _excerpt(block: Block, words: list[str]) -> str:
    """Cut a text to the snippet length, around its first match.

    Cut between words, unless that would leave the match out.
    """
    text = block.text
    spans = _word_spans(text, words)
    markable = _outside_verbatim(spans, block.verbatim)
    match_start, match_end = next(iter(markable or spans), (0, 0))
    start = 0
    if match_start > SNIPPET_CHARS // 2:
        latest_start = match_start - SNIPPET_CHARS // 4
        space = text.rfind(" ", match_start - SNIPPET_CHARS // 2, latest_start)
        start = latest_start if space == -1 else space + 1
    end = len(text)
    if end - start > SNIPPET_CHARS:
        space = text.rfind(" ", max(start, match_end), start + SNIPPET_CHARS)
        end = start + SNIPPET_CHARS if space == -1 else space
    shown = [
        (first - start, last - start) for first, last in markable if start <= first and last <= end
    ]
    highlighted = _highlight(text[start:end], shown)
    return f"{'…' if start else ''}{highlighted}{'…' if end < len(text) else ''}"


def _find_blocks(section: Section, find_spans: SpanFinder) -> list[int]:
    """Return the indexes of the blocks that match."""
    found: list[int] = []
    previous: Block | None = None
    for index, block in enumerate(_body_blocks(section)):
        if find_spans(block.text) or (
            starts_table(previous, block) and find_spans(_column_names(block))
        ):
            found.append(index)
        previous = block
    return found


def _section_passages(
    section: Section, matches: list[int], find_spans: SpanFinder, context: int
) -> list[Passage]:
    """Return the matches with their context, joining those that overlap."""
    blocks = _body_blocks(section)
    windows: list[tuple[int, int]] = []
    for index in matches:
        start, end = max(index - context, 0), min(index + context + 1, len(blocks))
        if windows and start <= windows[-1][1]:
            windows[-1] = (windows[-1][0], end)
        else:
            windows.append((start, end))

    # The rows of a table share one header object, which tells its rows from
    # those of the next table. Highlight it once, so that they still do.
    headers: dict[int, str] = {}

    def highlighted_header(block: Block) -> str:
        key = id(block.table_header)
        if key not in headers:
            spans = _outside_verbatim(find_spans(_column_names(block)), block.header_verbatim)
            headers[key] = _highlight(block.table_header, spans)
        return headers[key]

    def paragraph(index: int) -> PassageParagraph:
        block = blocks[index]
        is_match = index in matches
        spans = _outside_verbatim(find_spans(block.text), block.verbatim) if is_match else []
        return PassageParagraph(
            index=index,
            kind=block.kind,
            text=_highlight(block.text, spans),
            is_match=is_match,
            table_header=highlighted_header(block),
        )

    return [
        Passage(section.id, section.title, [paragraph(index) for index in range(start, end)])
        for start, end in windows
    ]


def _column_names(block: Block) -> str:
    return block.table_header.partition("\n")[0]


def _body_blocks(section: Section) -> list[Block]:
    return [block for block in section.blocks if block.kind != "heading"]


def _regex_finder(pattern: str, case_sensitive: bool) -> SpanFinder:
    try:
        compiled = re.compile(pattern, 0 if case_sensitive else re.IGNORECASE)
    except re.error as error:
        raise UsageError(f"Invalid regular expression {pattern!r}: {error}") from error
    return lambda text: [match.span() for match in compiled.finditer(text) if match.group()]


def _phrase_finder(phrase: str, case_sensitive: bool) -> SpanFinder:
    normalize = str if case_sensitive else _fold
    wanted = re.compile(re.escape(normalize(" ".join(phrase.split()))))
    return lambda text: [match.span() for match in wanted.finditer(normalize(text))]


def _all_words_finder(query: str, case_sensitive: bool) -> SpanFinder:
    finders = [_phrase_finder(word, case_sensitive) for word in query.split()]

    def find_spans(text: str) -> list[tuple[int, int]]:
        found = [finder(text) for finder in finders]
        return _merge_spans(span for spans in found for span in spans) if all(found) else []

    return find_spans


def _find_word(folded_text: str, word: str) -> Iterator[tuple[int, int]]:
    """Yield the spans of a word where it begins a word of the text.

    The index finds "ions" for "ion", but it does not find "question". It does
    find any part of a Chinese or Japanese phrase, which has no spaces.
    """
    for match in re.finditer(re.escape(word), folded_text):
        before = folded_text[max(match.start() - 1, 0) : match.start()]
        if not (_is_letter_of_spaced_text(before) and _is_letter_of_spaced_text(word[0])):
            yield match.span()


def _is_letter_of_spaced_text(character: str) -> bool:
    # Alphabets with capitals put spaces between words.
    return character.isdigit() or character.lower() != character.upper()


def _word_spans(text: str, words: list[str]) -> list[tuple[int, int]]:
    folded = _fold(text)
    return _merge_spans(span for word in words for span in _find_word(folded, word))


def _merge_spans(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def _outside_verbatim(spans: list[tuple[int, int]], verbatim: Spans) -> list[tuple[int, int]]:
    """Return the spans that can have bold marks without breaking a formula."""
    return [
        (start, end)
        for start, end in spans
        if not any(start < stop and end > begin for begin, stop in verbatim)
    ]


def _highlight(text: str, spans: list[tuple[int, int]]) -> str:
    pieces: list[str] = []
    position = 0
    for start, end in spans:
        pieces += [text[position:start], "**", text[start:end], "**"]
        position = end
    return "".join([*pieces, text[position:]])


def _query_words(query: str) -> list[str]:
    words = [_fold(word) for word in re.findall(r"\w+", " ".join(keywords(query)))]
    # Short words match inside unrelated ones and clutter the highlighting.
    return [word for word in words if len(word) > 2] or words


def _fold(text: str) -> str:
    """Lower the case and drop accents, keeping one character for each."""
    return "".join(_fold_character(character) for character in text)


def _fold_character(character: str) -> str:
    if character.isascii():
        return character.lower()
    decomposed = unicodedata.normalize("NFKD", character)
    base, marks = decomposed[0], decomposed[1:]
    # A character such as ½ stands for several, so its first is not its base.
    if not all(unicodedata.combining(mark) for mark in marks):
        return character
    lowered = base.lower()
    return lowered if len(lowered) == 1 else character


def _text_of(blocks: Iterable[Block]) -> str:
    return join_blocks(blocks)[0]


def _size_of(sections: list[Section]) -> int:
    return len(_text_of(block for section in sections for block in section.blocks))


def _require_at_least(minimum: int, **values: int) -> None:
    for name, value in values.items():
        if value < minimum:
            raise UsageError(f"{name} must be at least {minimum}, not {value}.")
