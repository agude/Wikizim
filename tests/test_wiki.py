"""Tests for searching and reading an archive through ZimWiki."""

import re
from pathlib import Path

import pytest
from conftest import SNAPSHOT_DATE, write_archive
from libzim.reader import Archive

from wikizim.archive import keywords
from wikizim.models import NotFoundError, SearchMode, UsageError, WikiError
from wikizim.render import render_find
from wikizim.wiki import AUTO_TITLE_HITS, SNIPPET_CHARS, ZimWiki

ZSTANDARD_MARK = b"\x28\xb5\x2f\xfd"


def test_info_reports_the_snapshot(wiki: ZimWiki) -> None:
    info = wiki.info()
    assert info.snapshot_date == SNAPSHOT_DATE
    assert info.has_fulltext_index


@pytest.mark.parametrize("name", ["Granite_(band)", "Granite (band)", "granite (band)"])
def test_article_resolves_by_path_or_title(wiki: ZimWiki, name: str) -> None:
    entry = wiki.resolve(name)
    assert (entry.path, entry.redirected_from) == ("Granite_(band)", None)


def test_redirect_is_followed_and_reported(wiki: ZimWiki) -> None:
    entry = wiki.resolve("Granitic rock")
    assert (entry.path, entry.redirected_from) == ("Granite", "Granitic rock")


@pytest.mark.parametrize(
    ("name", "section_id"),
    # The first anchor is on a word inside a subsection, not on a heading.
    [("Rock cooling", "1.1"), ("Lost section", None), ('Quoted "stub"', None)],
)
def test_redirect_to_a_section_is_followed(
    wiki: ZimWiki, name: str, section_id: str | None
) -> None:
    header = wiki.outline(name).article
    assert (header.path, header.redirect_section_id) == ("Granite", section_id)


@pytest.mark.parametrize("name", ["Loop A", "Style.css", "Granite style"])
def test_entry_that_leads_to_no_article_is_not_one(wiki: ZimWiki, name: str) -> None:
    with pytest.raises(NotFoundError) as caught:
        wiki.resolve(name)
    assert not {"Loop_A", "Loop_B", "Style.css"} & {
        candidate.id for candidate in caught.value.candidates
    }


def test_title_that_begins_with_a_slash(wiki: ZimWiki) -> None:
    assert wiki.resolve("/dev/null").path == "/dev/null"
    header = wiki.outline("Null device").article
    assert (header.path, header.redirect_section_id) == ("/dev/null", "1")
    assert "[Slate](Slate)" in wiki.read("/dev/null", include_links=True).text


def test_redirect_loop_is_not_an_article(tmp_path: Path) -> None:
    path = write_archive(tmp_path / "loop.zim", fulltext_index=False)
    redirect = Archive(path).get_entry_by_path("Granitic_rock")
    target = redirect.get_redirect_entry()
    # libzim refuses to write a loop, so make the stored redirect lead to
    # itself. The index of its target is the four bytes before its path.
    stored_path = redirect.path.encode() + b"\0"
    to_target = target._index.to_bytes(4, "little") + stored_path
    to_itself = redirect._index.to_bytes(4, "little") + stored_path
    content = path.read_bytes()
    assert content.count(to_target) == 1
    path.write_bytes(content.replace(to_target, to_itself))

    with pytest.raises(NotFoundError):
        ZimWiki(path).resolve(redirect.path)


@pytest.mark.parametrize(
    "source",
    # mwoffliner writes a host name, but the ZIM specification asks for a URL.
    ["de.wikipedia.org", "https://de.wikipedia.org/", "https://de.wikipedia.org"],
)
def test_article_url_comes_from_the_archive_source(tmp_path: Path, source: str) -> None:
    path = write_archive(tmp_path / "source.zim", fulltext_index=False, source=source)
    header = ZimWiki(path).outline("Granite (band)").article
    assert header.url == "https://de.wikipedia.org/wiki/Granite_(band)"


def test_unknown_article_suggests_alternatives(wiki: ZimWiki) -> None:
    with pytest.raises(NotFoundError) as caught:
        wiki.read("Granite ban")
    assert caught.value.exit_code == 3
    assert "Granite_(band)" in [candidate.id for candidate in caught.value.candidates]


def test_redirect_out_of_the_archive_is_not_an_article(wiki: ZimWiki) -> None:
    with pytest.raises(NotFoundError):
        wiki.resolve("Missing target")


def test_search_puts_a_title_match_before_text_matches(wiki: ZimWiki) -> None:
    hits = wiki.search("magma").hits
    assert [hit.path for hit in hits][:1] == ["Magma"]
    assert "Granite" in [hit.path for hit in hits]


def test_search_ignores_question_words(wiki: ZimWiki) -> None:
    (hit,) = wiki.search("What are the crystals of the deep underground?", mode="fulltext").hits
    assert hit.path == "Granite"
    assert "**crystals**" in hit.snippet
    assert "**the**" not in hit.snippet.lower()


@pytest.mark.parametrize("query", ["What's magma?", "WHAT’S MAGMA?", "what is magma"])
def test_question_finds_what_its_keyword_finds(wiki: ZimWiki, query: str) -> None:
    keyword_hits = wiki.search("magma", mode="fulltext").hits
    assert keyword_hits
    assert [hit.path for hit in wiki.search(query, mode="fulltext").hits] == [
        hit.path for hit in keyword_hits
    ]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("S matrix", ["S", "matrix"]),
        ("vitamin A in the diet", ["vitamin", "A", "diet"]),
        ("What is the WHO", ["WHO"]),
        ("the who", ["the", "who"]),
        ("Newton's laws", ["Newton's", "laws"]),
    ],
)
def test_names_that_look_like_question_words_are_kept(query: str, expected: list[str]) -> None:
    assert keywords(query) == expected


def test_snippet_names_its_section_and_marks_the_query(wiki: ZimWiki) -> None:
    hit = wiki.search("curling stones", mode="fulltext").hits[0]
    assert (hit.path, hit.snippet_section_title) == ("Granite", "Uses")
    assert "**Curling** **stones**" in hit.snippet
    assert len(hit.snippet.replace("**", "")) <= SNIPPET_CHARS + len("……")


@pytest.mark.parametrize("word", ["topaz", "garnet"])
def test_snippet_shows_a_match_deep_in_a_paragraph(wiki: ZimWiki, word: str) -> None:
    (hit,) = wiki.search(word, mode="fulltext").hits
    assert f"**{word}**" in hit.snippet.lower()
    assert hit.snippet.startswith("…")
    assert hit.snippet.endswith("…")
    assert len(hit.snippet.replace("**", "")) <= SNIPPET_CHARS + len("……")


def test_snippet_marks_words_and_not_parts_of_them(wiki: ZimWiki) -> None:
    (hit,) = wiki.search("ion", mode="fulltext").hits
    assert hit.snippet == "A question of zirconia is not one of **ion**s."


@pytest.mark.parametrize(
    ("word", "marked"),
    [
        ("einheit", "Maßeinheit, die **Einheit**,"),
        ("μετρία", "αμετρία, το **μετρία**,"),
        # Chinese has no spaces, so a word can begin anywhere.
        ("東京", "大**東京**都"),
    ],
)
def test_snippet_finds_the_beginning_of_words_in_any_alphabet(
    wiki: ZimWiki, word: str, marked: str
) -> None:
    (hit,) = wiki.search(word, mode="fulltext").hits
    assert marked in hit.snippet
    assert hit.snippet.count("**") == 2


def test_snippet_comes_from_the_infobox_when_only_it_matches(wiki: ZimWiki) -> None:
    (hit,) = wiki.search("beryl yield", mode="fulltext").hits
    assert (hit.snippet_section_id, hit.snippet) == ("infobox", "**Beryl** **yield**: 9 kg")


def test_search_reports_the_redirect_that_matched(wiki: ZimWiki) -> None:
    hits = {hit.path: hit for hit in wiki.search("granitic rock", mode="title").hits}
    assert hits["Granite"].via_redirect == "Granitic rock"


@pytest.mark.parametrize("mode", ["auto", "title", "fulltext"])
@pytest.mark.parametrize("limit", [1, 2, AUTO_TITLE_HITS, AUTO_TITLE_HITS + 1])
def test_search_pages_are_full_and_join_into_the_whole_result(
    wiki: ZimWiki, mode: SearchMode, limit: int
) -> None:
    everything = [hit.path for hit in wiki.search("granite", mode=mode, limit=50).hits]
    assert len(everything) > 1
    assert len(everything) == len(set(everything))
    seen: list[str] = []
    offset: int | None = 0
    while offset is not None:
        page = wiki.search("granite", mode=mode, limit=limit, offset=offset)
        seen += [hit.path for hit in page.hits]
        if page.next_offset is not None:
            assert len(page.hits) == limit
        offset = page.next_offset
    assert seen == everything


def test_search_without_a_text_index_warns_and_uses_titles(unindexed_archive_path: Path) -> None:
    result = ZimWiki(unindexed_archive_path).search("granite")
    assert result.mode == "title"
    assert result.warnings
    assert "Granite" in [hit.path for hit in result.hits]


@pytest.mark.parametrize(
    ("article", "section_ids"),
    # The second is a disambiguation page.
    [("Granite", ["0", "1", "1.1", "2"]), ("Basalt", ["0"])],
)
def test_outline_sizes_equal_what_read_returns(
    wiki: ZimWiki, article: str, section_ids: list[str]
) -> None:
    outline = wiki.outline(article)
    assert outline.total_chars == wiki.read(article).total_chars
    assert [section.id for section in outline.sections] == section_ids
    for section in outline.sections:
        assert section.size_chars == wiki.read(article, sections=[section.id]).total_chars


def test_outline_separates_hatnotes_from_the_lead(wiki: ZimWiki) -> None:
    outline = wiki.outline("Granite")
    assert outline.hatnotes == ["For the band, see Granite (band)."]
    assert outline.lead == "Granite is a coarse rock that forms from magma."
    assert wiki.outline("Granite", include_lead=False).lead is None


@pytest.mark.parametrize("name", ["infobox", "[infobox]"])
def test_infobox_is_read_as_fields(wiki: ZimWiki, name: str) -> None:
    result = wiki.read("Granite", sections=[name])
    assert result.text.split("\n") == [
        "Granite",
        "Density: 2.7×10^3 kg/m^3",
        "Minerals: Quartz, Feldspar",
    ]


def test_part_without_text_reads_as_empty(wiki: ZimWiki) -> None:
    result = wiki.read("Slate", sections=["lead"])
    assert (result.text, result.total_chars, result.next_offset) == ("", 0, None)


@pytest.mark.parametrize("name", ["1", "[1]", "formation", "FORM"])
def test_section_is_found_by_id_heading_or_part_of_it(wiki: ZimWiki, name: str) -> None:
    assert wiki.read("Granite", sections=[name]).section_ids == ["1", "1.1"]


def test_subsections_can_be_left_out(wiki: ZimWiki) -> None:
    result = wiki.read("Granite", sections=["1"], include_subsections=False)
    assert result.section_ids == ["1"]
    assert "millions" not in result.text


def test_repeated_sections_are_read_once(wiki: ZimWiki) -> None:
    assert wiki.read("Granite", sections=["1", "1.1"]).section_ids == ["1", "1.1"]


@pytest.mark.parametrize(
    ("name", "candidates"),
    [("ing", ["1.1"]), ("o", ["1", "1.1"]), ("nothing", ["infobox", "0", "1", "1.1", "2"])],
)
def test_section_name_must_match_one_section(
    wiki: ZimWiki, name: str, candidates: list[str]
) -> None:
    if len(candidates) == 1:
        assert wiki.read("Granite", sections=[name]).section_ids == candidates
        return
    with pytest.raises(NotFoundError) as caught:
        wiki.read("Granite", sections=[name])
    assert [candidate.id for candidate in caught.value.candidates] == candidates


@pytest.mark.parametrize("article", ["Granite", "List_of_quarries"])
@pytest.mark.parametrize("max_chars", [1, 7, 60, 300])
def test_pages_join_into_the_whole_text(wiki: ZimWiki, article: str, max_chars: int) -> None:
    whole = wiki.read(article, max_chars=100_000)
    assert not whole.truncated
    header = "| Quarry | Depth |\n| --- | --- |\n"
    offset: int | None = 0
    joined = ""
    while offset is not None:
        page = wiki.read(article, max_chars=max_chars, offset=offset)
        own_header = whole.text[offset:].lstrip("\n").startswith(header)
        text = page.text if own_header else page.text.removeprefix(header)
        assert 0 < len(text) <= max_chars
        joined += text
        offset = page.next_offset
    # Pages drop the space between blocks.
    assert "".join(joined.split()) == "".join(whole.text.split())


def test_page_inside_a_table_repeats_its_header(wiki: ZimWiki) -> None:
    first = wiki.read("List of quarries", max_chars=300)
    assert first.next_offset is not None
    second = wiki.read("List of quarries", max_chars=300, offset=first.next_offset)
    assert first.text.endswith("|")
    assert second.text.startswith("| Quarry | Depth |\n| --- | --- |\n| Quarry ")


@pytest.mark.parametrize("article", ["Granite", "List_of_quarries"])
def test_offset_between_blocks_reads_the_next_block(wiki: ZimWiki, article: str) -> None:
    text = wiki.read(article, max_chars=100_000).text
    breaks = [match.span() for match in re.finditer(r"\n+(?!\|? ?---)", text)]
    assert breaks
    for start, end in breaks:
        assert wiki.read(article, offset=start) == wiki.read(article, offset=end)
        assert wiki.read(article, offset=start).offset == end


def test_offset_past_the_end_is_an_error(wiki: ZimWiki) -> None:
    total = wiki.read("Magma").total_chars
    with pytest.raises(UsageError):
        wiki.read("Magma", offset=total)


def test_references_are_optional_and_bring_their_notes(wiki: ZimWiki) -> None:
    assert "[^" not in wiki.read("Granite").text
    assert wiki.read("Granite").notes == {}
    cited = wiki.read("Granite", include_refs=True)
    assert "coarse rock[^1] that" in cited.text
    assert cited.notes == {"1": "Stone, A. (1999)."}
    assert wiki.read("Granite", sections=["Uses"], include_refs=True).notes == {}


def test_article_without_an_infobox_does_not_offer_one(wiki: ZimWiki) -> None:
    with pytest.raises(NotFoundError) as caught:
        wiki.read("Magma", sections=["infobox"])
    assert [candidate.id for candidate in caught.value.candidates] == ["0"]


def test_infobox_citations_bring_their_notes(wiki: ZimWiki) -> None:
    result = wiki.read("Slate", sections=["infobox"], include_refs=True)
    assert result.text == "Hardness: 3[^1]"
    assert result.notes == {"1": "Hard note"}


def test_each_page_of_a_table_brings_the_notes_it_cites(wiki: ZimWiki) -> None:
    whole = wiki.read("Slate", sections=["Grades"], include_refs=True)
    assert list(whole.notes) == ["2", "3", "nb_1"]

    second_row = whole.text.index("| S2")
    first = wiki.read("Slate", sections=["Grades"], include_refs=True, max_chars=second_row)
    assert first.next_offset == second_row
    assert first.notes == {"2": "Use note", "3": "Roofs note"}
    second = wiki.read("Slate", sections=["Grades"], include_refs=True, offset=second_row)
    # The second page repeats the header, which has a citation of its own.
    assert second.notes == {"2": "Use note", "nb_1": "Floors note"}


def test_disambiguation_page_always_has_links(wiki: ZimWiki) -> None:
    result = wiki.read("Basalt")
    assert result.article.is_disambiguation
    assert "[Basalt (rock)](Magma)" in result.text


def test_find_returns_the_match_with_its_neighbors(wiki: ZimWiki) -> None:
    result = wiki.find("Granite", "schrodinger's kitchen")
    assert (result.matched_by, result.total_matches) == ("phrase", 1)
    (passage,) = result.passages
    assert passage.section_id == "2"
    assert [paragraph.is_match for paragraph in passage.paragraphs] == [False, True, False]
    assert "**Schrödinger's kitchen**" in passage.paragraphs[1].text


def test_find_searches_the_infobox(wiki: ZimWiki) -> None:
    (passage,) = wiki.find("Granite", "density", context=0).passages
    assert (passage.section_id, passage.paragraphs[0].text) == (
        "infobox",
        "**Density**: 2.7×10^3 kg/m^3",
    )


def test_find_ignores_accents_but_does_not_split_a_symbol(wiki: ZimWiki) -> None:
    assert wiki.find("Slate", "angstrom").total_matches == 1
    assert wiki.find("Slate", "½ as strong").total_matches == 1
    assert wiki.find("Slate", "1 as strong").total_matches == 0


def test_find_falls_back_to_all_words(wiki: ZimWiki) -> None:
    result = wiki.find("Granite", "crystals underground", context=0)
    assert (result.matched_by, result.total_matches) == ("all_words", 1)


def test_find_case_sensitive_and_regex(wiki: ZimWiki) -> None:
    assert wiki.find("Granite", "curling", case_sensitive=True).total_matches == 0
    assert wiki.find("Granite", r"\bmill\w+", regex=True).total_matches == 1
    with pytest.raises(UsageError):
        wiki.find("Granite", "(", regex=True)


def test_find_joins_overlapping_context_and_counts_all_matches(wiki: ZimWiki) -> None:
    result = wiki.find("List of quarries", "Quarry", case_sensitive=True, limit=3)
    assert (result.total_matches, result.truncated) == (60, True)
    (passage,) = result.passages
    assert sum(paragraph.is_match for paragraph in passage.paragraphs) == 3


def test_find_shows_the_column_names_of_a_table(wiki: ZimWiki) -> None:
    result = wiki.find("List of quarries", "Quarry 42", context=1)
    (passage,) = result.passages
    assert {row.table_header for row in passage.paragraphs} == {"| Quarry | Depth |\n| --- | --- |"}
    assert render_find(result).endswith(
        "| Quarry | Depth |\n| --- | --- |\n"
        "| Quarry 41 | 41 m |\n| **Quarry 42** | 42 m |\n| Quarry 43 | 43 m |"
    )


def test_find_matches_a_column_name_once(wiki: ZimWiki) -> None:
    result = wiki.find("List of quarries", "depth", context=0)
    assert result.total_matches == 1
    (row,) = result.passages[0].paragraphs
    assert row.text == "| Quarry 0 | 0 m |"
    assert row.table_header == "| Quarry | **Depth** |\n| --- | --- |"


def test_find_prints_each_marked_table_header_once(wiki: ZimWiki) -> None:
    result = wiki.find("Twin tables", "lode", context=5)
    assert result.total_matches == 2
    table = "| **Lode** |\n| --- |\n| 1 |\n| 2 |"
    assert render_find(result).endswith(f"\n\n{table}\n\n{table}")


def test_find_does_not_change_code_or_formulas(wiki: ZimWiki) -> None:
    result = wiki.find("Notation", "ratio", context=0)
    assert result.total_matches == 3
    assert [paragraph.text for passage in result.passages for paragraph in passage.paragraphs] == [
        "The **ratio** $ratio=a/b$ costs $5 per **ratio** or $6.",
        "```\nratio = a / b\n```",
        "$$ratio$$",
    ]


@pytest.mark.parametrize(
    ("query", "texts"),
    [
        ("band", ["- [Basalt (**band**)](<Granite_(band)>)"]),
        # The text continues after a link, although its path comes between.
        ("(rock), a dark", ["- [Basalt (rock)](Magma), a dark rock"]),
        ("magma", []),
    ],
)
def test_find_shows_the_links_of_a_disambiguation_page(
    wiki: ZimWiki, query: str, texts: list[str]
) -> None:
    result = wiki.find("Basalt", query, context=0)
    assert [paragraph.text for passage in result.passages for paragraph in passage.paragraphs] == (
        texts
    )


def test_find_tells_formulas_from_prices(wiki: ZimWiki) -> None:
    result = wiki.find("Prices", "yield", context=0)
    assert [paragraph.text for passage in result.passages for paragraph in passage.paragraphs] == [
        "It cost $5,000 for the **yield** ($yield=1$), $\\$x + yield$2 or $6.",
        "| **yield** $\\vert yield\\vert $ |",
        "```\nyield ``` yield\n```",
    ]
    assert result.passages[0].paragraphs[1].table_header == "| **Yield** $yield$ |\n| --- |"


@pytest.mark.parametrize(
    ("word", "expected"),
    [("gypsum", "+ \\text{gypsum}$ of **gypsum** in all."), ("opal", "n/**opal** is blue.")],
)
def test_snippet_marks_only_whole_words_outside_formulas(
    wiki: ZimWiki, word: str, expected: str
) -> None:
    (hit,) = wiki.search(word, mode="fulltext").hits
    assert hit.snippet.startswith("…")
    assert hit.snippet.endswith(expected)
    assert hit.snippet.count("**") == 2


@pytest.mark.parametrize("query", ["", "  "])
def test_empty_query_is_an_error(wiki: ZimWiki, query: str) -> None:
    with pytest.raises(UsageError):
        wiki.search(query)
    with pytest.raises(UsageError):
        wiki.find("Granite", query)


def test_unreadable_archive_is_reported(tmp_path: Path) -> None:
    broken = tmp_path / "broken.zim"
    broken.write_bytes(b"not an archive")
    for path in (broken, tmp_path / "absent.zim"):
        with pytest.raises(WikiError) as caught:
            ZimWiki(path)
        assert caught.value.exit_code == 1


@pytest.mark.parametrize("mode", ["title", "fulltext", None])
def test_damage_inside_an_archive_is_reported(tmp_path: Path, mode: SearchMode | None) -> None:
    path = write_archive(tmp_path / "damaged.zim", fulltext_index=True)
    # Every compressed cluster begins with this mark. The last has the metadata,
    # which must stay whole for the archive to open.
    before, *articles, metadata = path.read_bytes().split(ZSTANDARD_MARK)
    assert articles
    damaged = [b"\xff" * 64 + cluster[64:] for cluster in articles]
    path.write_bytes(ZSTANDARD_MARK.join([before, *damaged, metadata]))

    wiki = ZimWiki(path)
    with pytest.raises(WikiError) as caught:
        wiki.search("granite", mode=mode) if mode else wiki.read("Granite")
    assert caught.value.exit_code == 1
    assert str(path) in str(caught.value)
