"""Parse Kiwix article HTML into numbered sections of Markdown blocks."""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import takewhile
from urllib.parse import unquote

import lxml.html
from lxml import etree
from lxml.html import HtmlElement

from wikizim.inline import (
    InlineRenderer,
    TextOptions,
    cited_note_id,
    class_names,
    flatten_source_text,
    is_math,
    is_reference,
    is_skipped,
    join_lines,
    mark_verbatim,
    reference_label,
    split_marks,
)
from wikizim.models import Block, BlockKind, Section

LEAD_ID = "0"
INFOBOX_ID = "infobox"

HEADING_TAGS = frozenset({"h2", "h3", "h4", "h5", "h6"})
LIST_TAGS = frozenset({"ul", "ol"})
BLOCK_TAGS = HEADING_TAGS | LIST_TAGS | {"p", "dl", "dt", "dd", "table", "blockquote", "pre"}
CONTAINER_TAGS = frozenset(
    {"section", "div", "details", "summary", "center", "article", "main", "header"}
)
HATNOTE_CLASSES = frozenset({"hatnote", "dablink", "rellink"})
# Blocks of these kinds follow each other without a blank line.
TIGHT_KINDS = frozenset({"list_item", "definition", "table_row", "field"})
TEXT_MARKERS: dict[BlockKind, str] = {"quote": "> ", "definition": ": "}
# Real tables stay far below this. It bounds the work for a corrupt attribute.
MAX_SPAN = 200

# Kiwix keeps the page's categories in a script, but not the disambiguation box.
PAGE_CATEGORIES = re.compile(r'"wgCategories":\[(.*?)\]')
DISAMBIGUATION_CATEGORY = '"All disambiguation pages"'
DISAMBIGUATION_LEAD = re.compile(r"\brefers? to\b[^.]*:$")


@dataclass(frozen=True)
class Article:
    path: str
    title: str
    sections: list[Section]
    infobox: Section
    notes: dict[str, str]
    is_disambiguation: bool
    # The section that contains the requested anchor, if it has text.
    anchor_section_id: str | None

    def section_tree(self, section_id: str) -> list[Section]:
        """Return a section followed by all of its subsections."""
        return [
            section
            for section in self.sections
            if section.id == section_id or section.id.startswith(f"{section_id}.")
        ]


def parse_article(
    html: str, path: str, title: str, options: TextOptions, anchor: str | None = None
) -> Article:
    """Parse an article, and locate the section that contains an anchor."""
    try:
        document = lxml.html.document_fromstring(html)
    except etree.ParserError:
        # lxml refuses a page with no elements. It is an article without text.
        document = lxml.html.document_fromstring("<html></html>")
    builder = _ArticleBuilder(InlineRenderer(path, options))
    root = _content_root(document)
    builder.walk(root)
    sections = _number_sections(builder.sections)
    return Article(
        path=path,
        title=title,
        sections=sections,
        infobox=Section(INFOBOX_ID, "Infobox", 0, blocks=builder.infobox_blocks),
        notes=_parse_notes(document, path) if options.include_refs else {},
        is_disambiguation=_is_disambiguation(html, document, title, sections),
        anchor_section_id=_anchor_section_id(root, builder, anchor) if anchor else None,
    )


def join_blocks(blocks: Iterable[Block]) -> tuple[str, list[int]]:
    """Join blocks into one text, and return the offset where each starts."""
    pieces: list[str] = []
    starts: list[int] = []
    length = 0
    previous: Block | None = None
    for block in blocks:
        separator = _separator(previous, block)
        text = block.text
        if starts_table(previous, block):
            text = f"{block.table_header}\n{text}"
        pieces += [separator, text]
        length += len(separator)
        starts.append(length)
        length += len(text)
        previous = block
    return "".join(pieces), starts


def _separator(previous: Block | None, block: Block) -> str:
    if previous is None:
        return ""
    is_tight = (
        block.kind in TIGHT_KINDS
        and previous.kind == block.kind
        and not starts_table(previous, block)
    )
    return "\n" if is_tight else "\n\n"


def starts_table(previous: Block | None, block: Block) -> bool:
    """Tell whether a block is a table row that needs its header before it."""
    # Identity, not equality: two adjacent tables can have the same columns.
    return block.kind == "table_row" and (
        previous is None or previous.table_header is not block.table_header
    )


class _ArticleBuilder:
    """Collect blocks while walking the article in document order."""

    def __init__(self, renderer: InlineRenderer) -> None:
        self.renderer = renderer
        self.sections = [Section(LEAD_ID, "Lead", 0)]
        # The heading of each section after the lead.
        self.headings: list[HtmlElement] = []
        self.infobox_blocks: list[Block] = []

    def walk(self, container: HtmlElement, kind: BlockKind = "paragraph") -> None:
        """Add the blocks in a container, with loose text as its own block."""
        loose_text = [flatten_source_text(container.text)]
        for child in container:
            if isinstance(child.tag, str):
                if _is_block(child):
                    self._add_text(loose_text, kind)
                    loose_text = []
                    self._add_element(child, kind)
                else:
                    self.renderer.append(child, loose_text)
            loose_text.append(flatten_source_text(child.tail))
        self._add_text(loose_text, kind)

    def _add_element(self, element: HtmlElement, kind: BlockKind) -> None:
        tag = element.tag
        if "infobox" in class_names(element) and tag == "table":
            self._add_infobox(element)
        elif is_skipped(element):
            return
        elif tag in HEADING_TAGS:
            self._start_section(element)
        elif not HATNOTE_CLASSES.isdisjoint(class_names(element)):
            self._add("hatnote", self.renderer.render(element))
        elif tag in LIST_TAGS:
            self._add_list(element, depth=0)
        elif tag == "table":
            self._add_table(element)
        elif tag == "pre":
            self._add_code(element)
        elif tag == "dt":
            self._add("definition", self.renderer.render(element))
        elif tag == "dd" and _has_term(element):
            self.walk(element, "definition")
        else:
            self.walk(element, "quote" if tag == "blockquote" else kind)

    def _add(self, kind: BlockKind, text: str) -> None:
        if text:
            self.sections[-1].blocks.append(_block(kind, text))

    def _add_text(self, pieces: list[str], kind: BlockKind) -> None:
        text = join_lines("".join(pieces), " ")
        self._add(kind, f"{TEXT_MARKERS.get(kind, '')}{text}" if text else "")

    def _start_section(self, heading: HtmlElement) -> None:
        title = self.renderer.render_plain(heading)
        level = int(str(heading.tag)[1])
        self.sections.append(Section("", title, level))
        self.headings.append(heading)

    def _add_list(self, list_element: HtmlElement, depth: int) -> None:
        number = _list_number(list_element.get("start"), 1)
        for item in list_element.iterchildren("li"):
            if is_skipped(item):
                continue
            number = _list_number(item.get("value"), number)
            text = self.renderer.render(item, skip=lambda child: child.tag in LIST_TAGS)
            marker = f"{number}." if list_element.tag == "ol" else "-"
            self._add("list_item", f"{'  ' * depth}{marker} {text}" if text else "")
            for nested in _outermost_lists(item):
                self._add_list(nested, depth + 1)
            number += 1

    def _add_code(self, element: HtmlElement) -> None:
        if element.find(".//math") is not None:
            self._add("paragraph", self.renderer.render(element))
            return
        code = "".join(element.itertext()).strip("\n")
        self._add("code", mark_verbatim(f"```\n{code}\n```") if code.strip() else "")

    def _add_infobox(self, table: HtmlElement) -> None:
        for row in _table_rows(table):
            label = "; ".join(self._cell_texts(row, "th"))
            value = "; ".join(self._cell_texts(row, "td"))
            text = f"{label}: {value}" if label and value else label or value
            if text:
                self.infobox_blocks.append(_block("field", text))

    def _cell_texts(self, row: HtmlElement, tag: str) -> list[str]:
        texts = [self.renderer.render(cell, line_break="; ") for cell in _row_cells(row, tag)]
        return [text for text in texts if text]

    def _add_table(self, table: HtmlElement) -> None:
        caption = table.find("caption")
        if caption is not None and not is_skipped(caption):
            text = self.renderer.render(caption)
            self._add("paragraph", f"Table: {text}" if text else "")
        # A header inside a nested table says nothing about this one.
        has_header = any(_row_cells(row, "th") for row in _table_rows(table))
        if not has_header and "wikitable" not in class_names(table):
            self._add_layout_table(table)
            return

        header_rows, body_rows = self._table_grid(table)
        width = max((len(row) for row in header_rows + body_rows), default=0)
        header, header_verbatim = split_marks(_markdown_header(header_rows, width))
        for row in body_rows:
            if any(row):
                text, verbatim = split_marks(_markdown_row(row, width))
                self.sections[-1].blocks.append(
                    Block("table_row", text, header, verbatim, header_verbatim)
                )

    def _add_layout_table(self, table: HtmlElement) -> None:
        for row in _table_rows(table):
            for cell in _row_cells(row, "td"):
                self.walk(cell)

    def _table_grid(self, table: HtmlElement) -> tuple[list[list[str]], list[list[str]]]:
        """Return the header rows and the body rows, with merged cells expanded."""
        rows = [_row_cells(row, "th", "td") for row in _table_rows(table)]
        header_count = _header_row_count([cells for cells in rows if cells])
        grid: list[list[str]] = []
        # Column number to the text and the row count of a cell from above.
        carried: dict[int, tuple[str, int]] = {}
        for cells in rows:
            grid_row = self._expand_row(cells, carried, is_header=len(grid) < header_count)
            # A row with no cells of its own still uses up a rowspan.
            if cells:
                grid.append(grid_row)
        return grid[:header_count], grid[header_count:]

    def _expand_row(
        self, cells: list[HtmlElement], carried: dict[int, tuple[str, int]], is_header: bool
    ) -> list[str]:
        expanded: list[str] = []

        def take_carried() -> None:
            while len(expanded) in carried:
                column = len(expanded)
                text, remaining = carried.pop(column)
                if remaining > 1:
                    carried[column] = (text, remaining - 1)
                expanded.append(text)

        for cell in cells:
            take_carried()
            text = self.renderer.render(cell, line_break="; ", in_table=True)
            row_span = _span(cell, "rowspan")
            for position in range(_span(cell, "colspan")):
                # Repeat a header over its columns. Repeating a value would
                # read as separate data.
                column_text = text if position == 0 or is_header else ""
                if row_span > 1:
                    carried[len(expanded)] = (column_text, row_span - 1)
                expanded.append(column_text)
        take_carried()
        return expanded


def _block(kind: BlockKind, marked_text: str) -> Block:
    text, verbatim = split_marks(marked_text)
    return Block(kind, text, verbatim=verbatim)


def _is_block(element: HtmlElement) -> bool:
    if is_math(element) or is_reference(element):
        return False
    return element.tag in BLOCK_TAGS or element.tag in CONTAINER_TAGS


def _has_term(definition: HtmlElement) -> bool:
    """Tell a definition from text that uses the same markup for its indent."""
    parent = definition.getparent()
    return parent is not None and parent.find("dt") is not None


def _outermost_lists(element: HtmlElement) -> Iterator[HtmlElement]:
    """Yield the visible lists in an element, but not those nested in them."""
    for child in element.iterchildren("*"):
        if is_skipped(child):
            continue
        if child.tag in LIST_TAGS:
            yield child
        else:
            yield from _outermost_lists(child)


def _list_number(attribute: str | None, default: int) -> int:
    value = (attribute or "").strip()
    return int(value) if re.fullmatch(r"-?[0-9]{1,9}", value) else default


def _content_root(document: HtmlElement) -> HtmlElement:
    for expression in (
        "//*[contains(concat(' ', normalize-space(@class), ' '), ' mw-parser-output ')]",
        "//*[@id='mw-content-text']",
        "//body",
    ):
        matches = document.xpath(expression)
        if isinstance(matches, list) and matches:
            root = matches[0]
            assert isinstance(root, HtmlElement)
            return root
    return document


def _number_sections(sections: list[Section]) -> list[Section]:
    """Number the sections that have text hierarchically, and return only those.

    Sections arrive with their heading level in depth, and leave with their
    nesting depth. A skipped heading level does not skip a number. A section
    with no text keeps an empty ID.
    """
    lead, *rest = sections
    numbered = [lead]
    open_levels: list[int] = []
    counters: list[int] = []
    for section in _without_empty(rest):
        while open_levels and open_levels[-1] >= section.depth:
            open_levels.pop()
        open_levels.append(section.depth)
        depth = len(open_levels)
        del counters[depth:]
        if len(counters) < depth:
            counters.append(0)
        counters[-1] += 1
        section.id = ".".join(str(counter) for counter in counters)
        section.depth = depth
        heading = Block("heading", f"{'#' * (depth + 1)} [{section.id}] {section.title}")
        section.blocks.insert(0, heading)
        numbered.append(section)
    return numbered


def _without_empty(sections: list[Section]) -> list[Section]:
    kept: list[Section] = []
    # The heading level of the section kept most recently, reading backwards.
    following_level = 0
    for section in reversed(sections):
        has_kept_subsection = following_level > section.depth
        if section.blocks or has_kept_subsection:
            kept.append(section)
            following_level = section.depth
    return kept[::-1]


def _table_rows(table: HtmlElement) -> Iterator[HtmlElement]:
    """Yield the visible rows of a table, but not those of tables nested in it."""
    for child in table.iterchildren("tr", "thead", "tbody", "tfoot"):
        rows = [child] if child.tag == "tr" else child.iterchildren("tr")
        yield from (row for row in rows if not is_skipped(row))


def _row_cells(row: HtmlElement, *tags: str) -> list[HtmlElement]:
    return [cell for cell in row.iterchildren(*tags) if not is_skipped(cell)]


def _header_row_count(rows: list[list[HtmlElement]]) -> int:
    leading = takewhile(lambda cells: all(cell.tag == "th" for cell in cells), rows)
    count = sum(1 for _ in leading)
    if count == len(rows):
        # Every cell is marked as a header. Only the first of several rows can
        # be one, and a single row is content.
        return 1 if count > 1 else 0
    return count


def _span(cell: HtmlElement, attribute: str) -> int:
    value = (cell.get(attribute) or "").strip()
    return min(max(int(value), 1), MAX_SPAN) if value.isdecimal() else 1


def _markdown_header(header_rows: list[list[str]], width: int) -> str:
    columns = []
    for column in range(width):
        texts = [row[column] for row in header_rows if column < len(row) and row[column]]
        columns.append(" / ".join(dict.fromkeys(texts)))
    return f"{_markdown_row(columns, width)}\n|{' --- |' * width}"


def _markdown_row(cells: list[str], width: int) -> str:
    padded = cells + [""] * (width - len(cells))
    return f"| {' | '.join(padded)} |"


def _parse_notes(document: HtmlElement, path: str) -> dict[str, str]:
    """Map the label of each reference mark to the text of its note."""
    renderer = InlineRenderer(path, TextOptions())
    texts: dict[str, str] = {}
    for item in document.iter("li"):
        note_id = item.get("id") or ""
        if note_id.startswith("cite_note"):
            texts[note_id] = renderer.render_plain(item)

    notes: dict[str, str] = {}
    for mark in document.iter("sup"):
        note_id = cited_note_id(mark) if is_reference(mark) else ""
        note = texts.get(note_id) or texts.get(unquote(note_id))
        if note:
            notes[reference_label(mark)] = note
    return notes


def _anchor_section_id(root: HtmlElement, builder: _ArticleBuilder, anchor: str) -> str | None:
    """Find the section of any element, because an anchor need not be a heading.

    Only the headings that began a section count. A table of contents or a
    table cell can contain others.
    """
    position = 0
    for element in root.iter(etree.Element):
        if position < len(builder.headings) and element is builder.headings[position]:
            position += 1
        if anchor in (element.get("id"), element.get("name")):
            return builder.sections[position].id or None
    return None


def _is_disambiguation(
    html: str, document: HtmlElement, title: str, sections: list[Section]
) -> bool:
    categories = PAGE_CATEGORIES.search(html)
    if categories and DISAMBIGUATION_CATEGORY in categories.group(1):
        return True
    # Other languages have other names for the category.
    if title.endswith("(disambiguation)") or document.xpath("//*[@id='disambigbox']"):
        return True
    if categories:
        return False
    # An article can also say that a term refers to several things, but only
    # an article cites sources.
    if any(is_reference(mark) for mark in document.iter("sup")):
        return False
    return any(
        block.kind == "paragraph" and DISAMBIGUATION_LEAD.search(block.text)
        for block in sections[0].blocks
    )
