"""Typed results and errors shared by the library and the command line."""

from dataclasses import dataclass, field
from typing import Literal

SearchMode = Literal["auto", "title", "fulltext"]
BlockKind = Literal[
    "heading",
    "paragraph",
    "hatnote",
    "quote",
    "list_item",
    "definition",
    "table_row",
    "code",
    "field",
]

# The start and the end of some parts of a text.
Spans = tuple[tuple[int, int], ...]


class WikiError(Exception):
    """A failure to report to the caller, with the exit status it maps to."""

    exit_code = 1


class UsageError(WikiError):
    """The request itself is invalid."""

    exit_code = 2


@dataclass(frozen=True)
class Candidate:
    """An article or a section to use in place of a name that did not resolve."""

    id: str
    title: str


class NotFoundError(WikiError):
    """An article or section name matched nothing, or matched several things."""

    exit_code = 3

    def __init__(self, message: str, candidates: list[Candidate]) -> None:
        super().__init__(message)
        self.candidates = candidates


@dataclass(frozen=True)
class ArchiveInfo:
    title: str
    description: str
    language: str
    snapshot_date: str
    article_count: int
    has_title_index: bool
    has_fulltext_index: bool
    archive_path: str


@dataclass(frozen=True)
class ResolvedEntry:
    path: str
    title: str
    redirected_from: str | None = None
    # The heading anchor, when the redirect points at part of an article.
    redirect_anchor: str | None = None


@dataclass(frozen=True)
class Block:
    """One unit of article text. Reading and searching never reorder blocks."""

    kind: BlockKind
    text: str
    # Markdown header of the table that a table_row belongs to.
    table_header: str = ""
    # The spans of formulas, code, and link targets. Marks would break them.
    verbatim: Spans = ()
    header_verbatim: Spans = ()


@dataclass
class Section:
    id: str
    title: str
    depth: int
    blocks: list[Block] = field(default_factory=list)


@dataclass(frozen=True)
class SearchHit:
    path: str
    title: str
    via_redirect: str | None
    is_disambiguation: bool
    size_chars: int
    section_count: int
    snippet: str
    snippet_section_id: str
    snippet_section_title: str


@dataclass(frozen=True)
class SearchResult:
    query: str
    mode: SearchMode
    offset: int
    hits: list[SearchHit]
    # Counts full-text matches only. Xapian estimates it.
    estimated_total: int | None
    next_offset: int | None
    snapshot_date: str
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ArticleHeader:
    path: str
    title: str
    url: str
    snapshot_date: str
    redirected_from: str | None
    # The section that a redirect points at, when it names one.
    redirect_section_id: str | None
    is_disambiguation: bool


@dataclass(frozen=True)
class SectionSummary:
    id: str
    title: str
    depth: int
    # Characters that reading the section returns, subsections included.
    size_chars: int


@dataclass(frozen=True)
class ArticleOutline:
    article: ArticleHeader
    total_chars: int
    infobox_field_count: int
    hatnotes: list[str]
    lead: str | None
    sections: list[SectionSummary]


@dataclass(frozen=True)
class PassageParagraph:
    index: int
    kind: BlockKind
    text: str
    is_match: bool
    # Markdown header of the table that a table_row belongs to.
    table_header: str = ""


@dataclass(frozen=True)
class Passage:
    section_id: str
    section_title: str
    paragraphs: list[PassageParagraph]


@dataclass(frozen=True)
class FindResult:
    article: ArticleHeader
    query: str
    # "all_words" means that no paragraph had the exact phrase.
    matched_by: Literal["phrase", "all_words", "regex"]
    total_matches: int
    passages: list[Passage]
    truncated: bool


@dataclass(frozen=True)
class ReadResult:
    article: ArticleHeader
    section_ids: list[str]
    text: str
    offset: int
    total_chars: int
    truncated: bool
    next_offset: int | None
    infobox_field_count: int
    notes: dict[str, str]
