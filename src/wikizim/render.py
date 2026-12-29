"""Render results as Markdown for the command line."""

import re
import sys
from urllib.parse import quote

from wikizim.article import join_blocks
from wikizim.models import (
    ArchiveInfo,
    ArticleHeader,
    ArticleOutline,
    Block,
    FindResult,
    ReadResult,
    SearchHit,
    SearchResult,
)

# Shells disagree about most other characters. PowerShell, for example, gives
# a meaning to "@" and splits "-a.b" in two.
BARE_ARGUMENT = re.compile(r"--|(--)?[A-Za-z0-9_][A-Za-z0-9_/.:=+-]*")
# What sh, PowerShell, or cmd changes inside double quotes, or takes for their
# end. No escape works in all of them.
UNSAFE = r"""["$`!%\u201c\u201d\u201e]|\\\\|\\$"""
# Git Bash turns a name that starts with a slash into a file path.
UNSAFE_ON_WINDOWS = rf"{UNSAFE}|^/"
if sys.platform == "win32":
    UNSAFE = UNSAFE_ON_WINDOWS


def render_info(info: ArchiveInfo) -> str:
    return "\n".join(
        [
            f"{info.title}: {info.description}",
            f"Snapshot date: {info.snapshot_date}",
            f"Language: {info.language}",
            f"Articles and redirects: {info.article_count:,}",
            f"Title index: {_yes_no(info.has_title_index)}",
            f"Full-text index: {_yes_no(info.has_fulltext_index)}",
            f"Archive: {info.archive_path}",
        ]
    )


def render_search(result: SearchResult, next_command: str) -> str:
    if not result.hits and result.offset:
        return f"No matches for {result.query!r} at offset {result.offset} or later."
    if not result.hits:
        return f"No matches for {result.query!r}. Try fewer or different keywords."
    lines = [_render_hit(number, hit) for number, hit in enumerate(result.hits, start=1)]
    footer = f"Snapshot {result.snapshot_date}."
    if result.estimated_total is not None:
        footer += f" About {result.estimated_total:,} full-text matches."
    if result.next_offset is not None:
        footer += f" More: {next_command}"
    return "\n\n".join([*lines, f"[{footer}]"])


def render_outline(outline: ArticleOutline) -> str:
    parts = [_render_header(outline.article), *(f"_{note}_" for note in outline.hatnotes)]
    if outline.lead:
        parts.append(outline.lead)

    contents = [f"Contents ({outline.total_chars:,} chars):"]
    if outline.infobox_field_count:
        contents.append(f"[infobox] Infobox ({outline.infobox_field_count} fields)")
    for section in outline.sections:
        indent = "  " * max(section.depth - 1, 0)
        contents.append(f"{indent}[{section.id}] {section.title} ({section.size_chars:,} chars)")
    return "\n\n".join([*parts, "\n".join(contents)])


def render_find(result: FindResult) -> str:
    header = _render_header(result.article)
    if not result.passages:
        return f"{header}\n\nNo matches for {result.query!r} in this article."

    noun = "paragraph" if result.total_matches == 1 else "paragraphs"
    summary = f"{result.total_matches} matching {noun}"
    if result.matched_by == "all_words":
        summary += "; none has the exact phrase, so these contain all of its words"
    if result.truncated:
        summary += "; raise --limit to see the rest"
    parts = [header, f"[{summary}]"]
    for passage in result.passages:
        first, last = passage.paragraphs[0].index, passage.paragraphs[-1].index
        span = f"paragraph {first}" if first == last else f"paragraphs {first}-{last}"
        parts.append(f"## [{passage.section_id}] {passage.section_title}, {span}")
        text, _ = join_blocks(
            Block(paragraph.kind, paragraph.text, paragraph.table_header)
            for paragraph in passage.paragraphs
        )
        parts.append(text)
    return "\n\n".join(parts)


def render_read(result: ReadResult, next_command: str) -> str:
    parts = [_render_header(result.article)]
    if result.infobox_field_count and "infobox" not in result.section_ids and not result.offset:
        parts.append(f"[Infobox: {result.infobox_field_count} fields. Read --section infobox]")
    parts.append(result.text if result.total_chars else "[This part has no text.]")
    if result.notes:
        notes = "\n".join(f"[^{label}]: {text}" for label, text in result.notes.items())
        parts.append(f"Cited notes:\n{notes}")
    if result.truncated:
        parts.append(
            f"[Truncated: chars {result.offset:,}-{result.next_offset:,} of "
            f"{result.total_chars:,}. Continue: {next_command}]"
        )
    return "\n\n".join(parts)


def render_command(arguments: list[str]) -> str:
    """Return a command that sh, PowerShell, and cmd read as the same arguments."""
    if any(re.search(UNSAFE, argument) for argument in arguments):
        command, *rest = (
            re.sub(UNSAFE, lambda match: quote(match[0], safe=""), argument)
            for argument in arguments
        )
        arguments = [command, "--encoded", *rest]
    quoted = (
        argument if BARE_ARGUMENT.fullmatch(argument) else f'"{argument}"' for argument in arguments
    )
    return " ".join(["wiki", *quoted])


def _render_header(article: ArticleHeader) -> str:
    lines = [f"# {article.title}", f"{article.url} (snapshot {article.snapshot_date})"]
    if article.redirected_from:
        target = f", section [{article.redirect_section_id}]" if article.redirect_section_id else ""
        lines.append(f"Redirected from {article.redirected_from!r}{target}")
    if article.is_disambiguation:
        lines.append("This is a disambiguation page. Read one of the articles it lists.")
    return "\n".join(lines)


def _render_hit(number: int, hit: SearchHit) -> str:
    facts = [f"{hit.size_chars:,} chars", f"{hit.section_count} sections"]
    if hit.via_redirect:
        facts.append(f"via {hit.via_redirect!r}")
    if hit.is_disambiguation:
        facts.append("disambiguation page")
    lines = [f"{number}. {hit.title} ({', '.join(facts)})", f"   path: {hit.path}"]
    if hit.snippet:
        lines.append(f"   [{hit.snippet_section_id}] {hit.snippet_section_title}: {hit.snippet}")
    return "\n".join(lines)


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"
