"""Tests for turning article HTML into sections of Markdown."""

import pytest

from wikizim.article import Article, join_blocks, parse_article
from wikizim.inline import TextOptions, article_link_target


def parse(body: str, anchor: str | None = None, **options: bool) -> Article:
    html = f'<html><body id="top"><div class="mw-parser-output">{body}</div></body></html>'
    return parse_article(html, "Folder/Page", "Page", TextOptions(**options), anchor)


def text_of(body: str, **options: bool) -> str:
    sections = parse(body, None, **options).sections
    return join_blocks(block for section in sections for block in section.blocks)[0]


FLAT_HEADINGS = "<p>a</p><h2>One</h2><p>b</p><h3>Two</h3><p>c</p><h2>Three</h2><p>d</p>"
NESTED_SECTIONS = (
    "<section><p>a</p></section><section><div class='mw-heading'><h2>One</h2></div><p>b</p>"
    "<section><h3>Two</h3><p>c</p></section></section>"
    "<details><summary><h2>Three</h2></summary><p>d</p></details>"
)


@pytest.mark.parametrize("body", [FLAT_HEADINGS, NESTED_SECTIONS])
def test_sections_get_hierarchical_ids_from_any_markup(body: str) -> None:
    sections = parse(body).sections
    assert [(section.id, section.title) for section in sections] == [
        ("0", "Lead"),
        ("1", "One"),
        ("1.1", "Two"),
        ("2", "Three"),
    ]


def test_skipped_heading_level_does_not_skip_a_number() -> None:
    sections = parse("<h2>A</h2><h4>B</h4><p>b</p><h3>C</h3><p>c</p>").sections
    assert [(section.id, section.title) for section in sections[1:]] == [
        ("1", "A"),
        ("1.1", "B"),
        ("1.2", "C"),
    ]


def test_empty_section_is_dropped_but_a_parent_of_text_is_kept() -> None:
    sections = parse("<h2>Empty</h2><h2>Parent</h2><h3>Child</h3><p>x</p>").sections
    assert [section.title for section in sections[1:]] == ["Parent", "Child"]


def test_exponents_and_indices_stay_distinct_from_digits() -> None:
    body = "<p>9×10<sup>−31</sup> kg, c<sup>2</sup>, m<sub>e</sub></p>"
    assert text_of(body) == "9×10^{−31} kg, c^2, m_e"


@pytest.mark.parametrize(
    ("math", "expected"),
    [
        ('<math alttext="{\\displaystyle x^{2}}"></math>', "$x^{2}$"),
        ('<math display="block" alttext="{\\textstyle y}"></math>', "$$y$$"),
        # The braces that surround this formula do not match each other.
        ('<math alttext="{\\displaystyle a}={b}"></math>', "${\\displaystyle a}={b}$"),
        # A line break before a brace does not escape it, but a backslash does.
        ('<math alttext="{\\displaystyle {a\\\\}={b}}"></math>', r"${a\\}={b}$"),
        ('<math alttext="{\\displaystyle \\{a}"></math>', r"$\{a$"),
        # Real archives cut the annotation short, but not the attribute.
        (
            '<math alttext="f(x) :y"><annotation>f(x)</annotation></math>',
            "$f(x) :y$",
        ),
        ("<math><annotation>z</annotation></math>", "$z$"),
        (
            "<math><mfrac><mn>1</mn><msup><mi>x</mi><mn>2</mn></msup></mfrac></math>",
            r"$\frac{1}{x^{2}}$",
        ),
        ("<math><mroot><mi>x</mi><mn>3</mn></mroot></math>", r"$\sqrt[3]{x}$"),
        ("<math><msqrt><mi>x</mi></msqrt></math>", r"$\sqrt{x}$"),
    ],
)
def test_formula_becomes_tex(math: str, expected: str) -> None:
    assert text_of(f"<p>{math}</p>") == expected


def test_blocks_know_which_parts_are_verbatim() -> None:
    body = (
        '<ul><li>Pay $5 (<math alttext="x"></math>)2 to <a href="Bank_(river)">a '
        '<math alttext="y"></math> bank</a></li></ul><pre>$z$</pre>'
    )
    item, code = parse(body, include_links=True).sections[0].blocks
    assert [item.text[start:end] for start, end in item.verbatim] == [
        "$x$",
        "$y$",
        "](<Folder/Bank_(river)>)",
    ]
    assert [code.text[start:end] for start, end in code.verbatim] == [code.text]


def test_internal_marks_never_reach_the_text() -> None:
    math = '<math alttext="x"></math>'
    body = (
        f'<table class="infobox"><tr><th>{math}</th><td>1</td></tr></table><p>a\ufdd0b\ufdd1</p>'
        f'<h2>{math}</h2><p>x<sup class="reference"><a href="#cite_note-1">[1]</a></sup></p>'
        f'<table class="wikitable"><caption>{math}</caption><tr><th>{math}</th></tr>'
        f"<tr><td>{math}</td></tr></table><pre>\ufdd0c</pre>"
        f'<ol class="references"><li id="cite_note-1">{math}</li></ol>'
    )
    parsed = parse(body, include_refs=True)
    assert parsed.sections[1].title == "$x$"
    assert parsed.notes == {"1": "$x$"}
    # repr writes these as escapes, because they are not characters.
    assert "\\ufdd" not in repr(parsed)
    assert "ab" in text_of(body)


@pytest.mark.parametrize("math", ["<math></math>", '<math alttext="{\\displaystyle }"></math>'])
def test_empty_formula_is_left_out(math: str) -> None:
    assert text_of(f"<p>before {math} after</p>") == "before after"


@pytest.mark.parametrize(
    ("anchor", "section_id"),
    [
        ("lead", "0"),
        ("named", "1"),
        ("empty", None),
        ("unnamed", "2"),
        ("inner", "2"),
        ("top", None),
        ("absent", None),
    ],
)
def test_anchor_is_located_in_its_section(anchor: str, section_id: str | None) -> None:
    body = (
        '<div class="toc"><h2 id="toc-title">Contents</h2></div><p id="lead">a</p>'
        '<h2 id="One">One</h2><table><tr><th><h3>Cell</h3></th></tr><tr><td>1</td></tr></table>'
        '<p id="named">b</p><h2 id="empty">Empty</h2>'
        '<h2><span id="inner">Two</span></h2><p id="unnamed">c</p>'
    )
    assert parse(body, anchor).anchor_section_id == section_id


def test_table_expands_merged_cells_and_escapes_pipes() -> None:
    body = """<table class="wikitable"><caption>Sizes</caption>
      <tr><th rowspan="2">Name</th><th colspan="2">Size</th></tr>
      <tr><th>cm</th><th>in</th></tr>
      <tr><td rowspan="2">A|B</td><td>1</td><td>2</td></tr>
      <tr><td colspan="2"><math alttext="|x|"></math></td></tr></table>"""
    assert text_of(body) == (
        "Table: Sizes\n\n"
        "| Name | Size / cm | Size / in |\n"
        "| --- | --- | --- |\n"
        "| A\\|B | 1 | 2 |\n"
        "| A\\|B | $\\vert x\\vert $ |  |"
    )


def test_empty_row_does_not_turn_a_header_into_data() -> None:
    body = (
        '<table class="wikitable"><tr></tr><tr><th>N</th></tr>'
        "<tr><td rowspan='2'>1</td></tr><tr></tr><tr><td>2</td></tr></table>"
    )
    assert text_of(body) == "| N |\n| --- |\n| 1 |\n| 2 |"


@pytest.mark.parametrize("style", ["display:none", "display: none;", "DISPLAY:\tNone"])
def test_hidden_rows_and_cells_are_left_out(style: str) -> None:
    hidden = f'style="{style}"'
    data_table = (
        f'<table class="wikitable"><caption {hidden}>x</caption><tr><th>A</th><th>B</th></tr>'
        f"<tr {hidden}><td>x</td><td>x</td></tr><tr><td {hidden}>x</td><td>1</td><td>2</td></tr>"
        "</table>"
    )
    assert text_of(data_table) == "| A | B |\n| --- | --- |\n| 1 | 2 |"

    layout_table = (
        f"<table><tr {hidden}><td>x</td></tr><tr><td {hidden}>x</td><td>One</td></tr></table>"
    )
    assert text_of(layout_table) == "One"

    infobox = (
        f'<table class="infobox"><tr {hidden}><th>x</th><td>x</td></tr>'
        f"<tr><th>Mass</th><td {hidden}>x</td><td>3</td></tr></table>"
    )
    assert [block.text for block in parse(infobox).infobox.blocks] == ["Mass: 3"]


def test_layout_table_is_read_as_text() -> None:
    assert text_of("<table><tr><td><p>One</p></td><td>Two</td></tr></table>") == "One\n\nTwo"


NESTED_TABLE = (
    "<table><tr><th>Mass</th><td>5</td><td>kg</td></tr><tr><th>Charge</th><td>−1</td></tr></table>"
)


def test_cells_of_a_table_inside_a_cell_stay_apart() -> None:
    outer = f"<tr><th>Values</th><td>{NESTED_TABLE}</td></tr></table>"
    (field,) = parse(f'<table class="infobox">{outer}').infobox.blocks
    assert field.text == "Values: Mass 5 kg; Charge −1"
    assert "Mass 5 kg; Charge −1" in text_of(f"<table>{outer}")


def test_data_table_inside_a_layout_table_is_a_table() -> None:
    body = f"<table><caption>All</caption><tr><td>{NESTED_TABLE}</td><td>Two</td></tr></table>"
    assert text_of(body) == f"Table: All\n\n{text_of(NESTED_TABLE)}\n\nTwo"


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ("<tr><th>A</th><th>B</th></tr>", "|  |  |\n| --- | --- |\n| A | B |"),
        (
            "<tr><th>A</th><th>B</th></tr><tr><th>1</th><th>2</th></tr>"
            "<tr><th>3</th><th>4</th></tr>",
            "| A | B |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |",
        ),
        # Only a real header repeats over the columns that it spans.
        ('<tr><th colspan="2">A</th></tr>', "|  |  |\n| --- | --- |\n| A |  |"),
        (
            '<tr><th colspan="2">A</th></tr><tr></tr><tr><th colspan="2">1</th></tr>',
            "| A | A |\n| --- | --- |\n| 1 |  |",
        ),
        ("<tr><th></th></tr>", ""),
        ("", ""),
    ],
)
def test_table_of_only_header_cells_is_kept(rows: str, expected: str) -> None:
    assert text_of(f'<table class="wikitable">{rows}</table>') == expected


def test_adjacent_tables_with_equal_columns_stay_separate() -> None:
    table = '<table class="wikitable"><tr><th>N</th></tr><tr><td>1</td></tr></table>'
    assert text_of(table * 2).count("| N |") == 2


def test_nested_and_numbered_lists_keep_their_structure() -> None:
    body = "<ul><li>a<ol><li>b</li><li>c</li></ol></li><li>d</li></ul>"
    assert text_of(body) == "- a\n  1. b\n  2. c\n- d"


def test_preformatted_formula_is_not_code() -> None:
    assert text_of('<pre>x = <math alttext="y"></math></pre>') == "x = $y$"


def test_nested_list_is_found_inside_a_wrapper() -> None:
    body = (
        "<ul><li>a<div><p><span><!-- x --></span></p><ul><li>b<ul><li>c</li></ul></li></ul></div>"
        '<div class="navbox"><ul><li>x</li></ul></div><ul style="display:none"><li>x</li></ul>'
        "</li></ul>"
    )
    assert text_of(body) == "- a\n  - b\n    - c"


@pytest.mark.parametrize(
    ("attributes", "items", "expected"),
    [
        ("", '<li style="display:none">x</li><li>a</li>', "1. a"),
        ('start="3"', "<li>a</li><li>b</li>", "3. a\n4. b"),
        ("", '<li>a</li><li value="5">b</li><li>c</li>', "1. a\n5. b\n6. c"),
        ('start="x"', "<li>a</li>", "1. a"),
    ],
)
def test_list_numbers_are_those_that_a_reader_sees(
    attributes: str, items: str, expected: str
) -> None:
    assert text_of(f"<ol {attributes}>{items}</ol>") == expected


def test_line_break_beside_punctuation_adds_no_second_mark() -> None:
    rows = "<tr><th>Born</th><td>Oslo,<br>Norway<br>(<br>1999<br>)<br>Died: <br>2020</td></tr>"
    (field,) = parse(f'<table class="infobox">{rows}</table>').infobox.blocks
    assert field.text == "Born: Oslo, Norway; (1999); Died: 2020"


def test_quotes_and_code_are_kept() -> None:
    body = "<blockquote><p>Q</p></blockquote><pre>x  =\n 1</pre>"
    assert text_of(body) == "> Q\n\n```\nx  =\n 1\n```"


def test_each_definition_stays_with_its_term() -> None:
    body = (
        "<dl><dt>Alpha</dt><dd>First</dd><dd>Second<ul><li>x</li></ul></dd>"
        "<dt>Beta</dt><dd><p>Third</p></dd></dl>"
    )
    assert text_of(body) == "Alpha\n: First\n: Second\n\n- x\n\nBeta\n: Third"


def test_indented_lines_are_separate_paragraphs() -> None:
    body = '<p>So:</p><dl><dd><math alttext="a"></math></dd><dd>or <i>b</i></dd></dl>'
    assert text_of(body) == "So:\n\n$a$\n\nor b"


@pytest.mark.parametrize(
    "furniture",
    [
        '<div class="navbox">x</div>',
        '<table class="sidebar"><tr><th>x</th></tr></table>',
        '<div role="navigation">x</div>',
        "<style>x</style>",
        "<script>x</script>",
        "<figure><figcaption>x</figcaption></figure>",
        '<span class="mw-editsection">x</span>',
        '<span style="display: none">x</span>',
        "<!-- x -->",
    ],
)
def test_page_furniture_is_removed(furniture: str) -> None:
    assert text_of(f"<p>before</p>{furniture}<p>after</p>") == "before\n\nafter"


def test_links_are_archive_paths_when_requested() -> None:
    body = (
        '<p><a href="../Mercury_%28planet%29#Orbit">Mercury</a> <a href="Sub">Sub</a> '
        '<a href="https://example.org/">site</a> <a href="#top">top</a></p>'
    )
    assert text_of(body) == "Mercury Sub site top"
    assert text_of(body, include_links=True) == (
        "[Mercury](<Mercury_(planet)>) [Sub](Folder/Sub) site top"
    )


@pytest.mark.parametrize(
    ("article_path", "href", "target"),
    [
        ("Page", "Chaos%3A_A_History", "Chaos:_A_History"),
        ("Page", "./What%3F", "What?"),
        ("What?/Sub", "../Other", "Other"),
        ("What?/Sub", "Other", "What?/Other"),
        ("100%25/Sub", "Other", "100%25/Other"),
        # Kiwix writes these for titles that begin with a slash.
        ("Page", ".//dev/null", "/dev/null"),
        ("A/B", ".././/dev/null", "/dev/null"),
        ("/dev/null", "../Unix", "Unix"),
        ("Page", "../../Other", "Other"),
        ("Page", "_assets_/style.css", None),
        ("Page", "/wiki/Other", None),
        ("Page", "//example.org/", None),
        ("Page", "mailto:a@example.org", None),
        ("Page", "http://[example.org", None),
    ],
)
def test_link_leads_to_an_archive_path(article_path: str, href: str, target: str | None) -> None:
    assert article_link_target(href, article_path) == target


def test_word_wrapping_controls_are_removed() -> None:
    assert text_of("<p>5\u00a0kg\u200d<sup class='reference'>[1]</sup>, \u20601/2\u2060</p>") == (
        "5 kg, 1/2"
    )


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("<p>Mercury may refer to:</p><ul><li>x</li></ul>", True),
        ("<p>Mercury commonly refers to:</p><ul><li>x</li></ul>", True),
        ('<div id="disambigbox"></div><p>x</p>', True),
        ("<p>The term may refer to a metal. It has uses:</p>", False),
        ("<p>Text.</p><h2>Name</h2><p>It may refer to:</p>", False),
        ("<p>The law refers to three forms:</p><p>x<sup class='reference'>[1]</sup></p>", False),
    ],
)
def test_disambiguation_page_is_recognized_without_categories(body: str, expected: bool) -> None:
    assert parse(body).is_disambiguation is expected


@pytest.mark.parametrize(
    ("categories", "body", "expected"),
    [
        ('"Birds","All disambiguation pages"', "<p>Mercury can mean:</p>", True),
        ('"Electronics"', "<p>The law refers to any of three forms:</p>", False),
        ('"Disambiguation pages to be converted to broad concept articles"', "<p>x</p>", False),
        ("", "<p>Mercury may refer to:</p>", False),
        ('"Begriffsklärung"', '<div id="disambigbox"></div><p>x</p>', True),
    ],
)
def test_categories_tell_what_is_a_disambiguation_page(
    categories: str, body: str, expected: bool
) -> None:
    script = f'<script>RLCONF={{"wgCategories":[{categories}],"wgPageName":"Page"}};</script>'
    assert parse(script + body).is_disambiguation is expected


@pytest.mark.parametrize(
    ("href", "note_id"),
    [
        ("#cite_note-1", "cite_note-1"),
        ("Page%3F#cite_note-1", "cite_note-1"),
        ("#cite_note-M%C3%BCller-1", "cite_note-Müller-1"),
        # An ID can itself look percent-encoded.
        ("#cite_note-5%20-1", "cite_note-5%20-1"),
    ],
)
def test_citation_finds_its_note(href: str, note_id: str) -> None:
    body = (
        f'<p>x<sup class="reference"><a href="{href}">[a\u00a01]</a></sup></p>'
        f'<ol class="references"><li id="{note_id}">Note</li></ol>'
    )
    assert text_of(body, include_refs=True) == "x[^a_1]"
    assert parse(body, include_refs=True).notes == {"a_1": "Note"}


@pytest.mark.parametrize("page", ["12", '<a href="https://example.org/12">12</a>'])
def test_cited_page_number_is_not_a_citation(page: str) -> None:
    body = f'<p>x<sup class="reference">:\u200a{page}\u200a</sup></p>'
    assert text_of(body, include_refs=True) == "x: 12"


@pytest.mark.parametrize("html", ["", " \n", "<!-- x -->"])
def test_page_without_elements_is_empty(html: str) -> None:
    parsed = parse_article(html, "P", "P", TextOptions(), "anchor")
    assert [section.blocks for section in parsed.sections] == [[]]
    assert parsed.anchor_section_id is None


def test_page_without_the_usual_container_is_still_read() -> None:
    parsed = parse_article("<html><body><p>Hi</p></body></html>", "P", "P", TextOptions())
    assert [block.text for block in parsed.sections[0].blocks] == ["Hi"]
