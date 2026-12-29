"""A small archive that imitates the markup of a Kiwix Wikipedia archive.

The text is synthetic. Wikipedia's own is CC BY-SA, and this repository is CC0.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from libzim.writer import Creator, Hint, Item, StringProvider

from wikizim.cli import NO_SERVER, SERVER_VARIABLE
from wikizim.wiki import SNIPPET_CHARS, ZimWiki

SNAPSHOT_DATE = "2026-01-15"


@dataclass(frozen=True)
class Page:
    path: str
    title: str
    content: str
    mimetype: str = "text/html"


def article(body: str) -> str:
    return (
        '<html><body><h1 id="firstHeading">Ignored</h1><div id="mw-content-text">'
        f'<div class="mw-content-ltr mw-parser-output">{body}</div></div>'
        "<footer>Site furniture</footer></body></html>"
    )


def section_stub(target: str) -> str:
    return (
        f'<html>\n  <head>\n    <meta http-equiv="refresh" content="0;URL=\'./{target}\'" />\n'
        f"  </head>\n  <body></body>\n</html>"
    )


GRANITE = article(
    """
    <section data-mw-section-id="0">
      <div role="note" class="hatnote navigation-not-searchable">For the band, see
        <a href="Granite_(band)">Granite (band)</a>.</div>
      <table class="infobox"><tbody>
        <tr><th colspan="2" class="infobox-above">Granite</th></tr>
        <tr><td colspan="2"><div class="infobox-caption">A photograph</div></td></tr>
        <tr><th>Density</th><td>2.7×10<sup>3</sup> kg/m<sup>3</sup></td></tr>
        <tr><th>Minerals</th><td><ul><li>Quartz,</li><li>Feldspar</li></ul></td></tr>
      </tbody></table>
      <p>Granite is a coarse rock<sup class="mw-ref reference"><a href="#cite_note-a-1">[1]</a></sup>
        that forms from <a href="Magma">magma</a>.</p>
    </section>
    <section data-mw-section-id="1"><div class="mw-heading mw-heading2"><h2 id="Formation">Formation</h2></div>
      <p>Slow cooling deep underground grows large crystals.</p>
      <section data-mw-section-id="2"><h3 id="Cooling">Cooling</h3>
        <p>Cooling takes millions of years.</p>
        <p>The <span id="rate">rate</span> follows <span class="mwe-math-element">
          <math alttext="{\\displaystyle r={\\frac {k}{d^{2}}}}"></math></span> closely.</p>
      </section>
    </section>
    <section data-mw-section-id="3"><h2 id="Uses">Uses</h2>
      <p>Builders cut it into blocks.</p>
      <p>Schrödinger's kitchen had a polished counter.</p>
      <p>Curling stones are made of it.</p>
    </section>
    <section data-mw-section-id="4"><h2 id="References">References</h2>
      <div class="mw-references-wrap"><ol class="references">
        <li id="cite_note-a-1"><span class="mw-cite-backlink">↑</span> Stone, A. (1999).</li>
      </ol></div>
    </section>
    <div class="navbox" role="navigation"><p>Navigation furniture</p></div>
    """
)


def cite(label: str, note: str) -> str:
    return f'<sup class="mw-ref reference"><a href="#cite_note-{note}">[{label}]</a></sup>'


# It has no lead, and cites notes only from its infobox and its table.
SLATE = article(
    f"""
    <table class="infobox"><tbody>
      <tr><th>Hardness</th><td>3{cite("1", "hard")}</td></tr>
    </tbody></table>
    <h2 id="Grades">Grades</h2>
    <table class="wikitable">
      <tr><th>Grade</th><th>Use{cite("2", "use")}</th></tr>
      <tr><td>S1</td><td>Roofs{cite("3", "roofs")}</td></tr>
      <tr><td>S2</td><td>Floors{cite("nb 1", "floors")}</td></tr>
    </table>
    <h2 id="Strength">Strength</h2>
    <p>It is ½ as strong as granite, by Ångström's method.</p>
    <ol class="references">
      <li id="cite_note-hard">Hard note</li>
      <li id="cite_note-use">Use note</li>
      <li id="cite_note-roofs">Roofs note</li>
      <li id="cite_note-floors">Floors note</li>
    </ol>
    """
)

SUFFIX = article(
    "<p>The suffix ends the names of rocks.</p>"
    '<h2 id="-ite_in_use">-ite in use</h2><p>Granite and andesite both have it.</p>'
)

MINING = article(
    '<table class="infobox"><tr><th>Beryl yield</th><td>9 kg</td></tr></table>'
    "<p>A question of zirconia is not one of ions.</p>"
    f"<p>{'Ore is dug from pits. ' * 20}Topaz is rare. {'Ore is sold by weight. ' * 20}</p>"
    f"<p>{'pit/' * 100}garnet{'/pit' * 100}</p>"
)

# Dollar signs that a pattern cannot tell apart, and a fence inside a code block.
PRICES = article(
    '<p>It cost $5,000 for the yield (<math alttext="yield=1"></math>),'
    ' <math alttext="\\$x + yield"></math>2 or $6.</p>'
    '<table class="wikitable"><tr><th>Yield <math alttext="yield"></math></th></tr>'
    '<tr><td>yield <math alttext="|yield|"></math></td></tr></table>'
    "<pre>yield ``` yield</pre>"
)

# The snippet for "gypsum" begins inside the formula, and the one for "opal"
# begins in the middle of a word, exactly before the letters "opal".
SNIPPET_LEAD = SNIPPET_CHARS // 4
CUTS = article(
    f'<p>It is <math alttext="{"a + " * 60}\\text{{gypsum}}"></math> of gypsum in all.</p>'
    f"<p>{'n' * 200}opal{'n' * (SNIPPET_LEAD - len('opal/'))}/opal is blue.</p>"
)

NOTATION = article(
    '<p>The ratio <math alttext="ratio=a/b"></math> costs $5 per ratio or $6.</p>'
    "<pre>ratio = a / b</pre>"
    '<dl><dd><math display="block" alttext="ratio"></math></dd></dl>'
)

LONG_TABLE = article(
    '<p>Every quarry.</p><table class="wikitable"><tr><th>Quarry</th><th>Depth</th></tr>'
    + "".join(f"<tr><td>Quarry {n}</td><td>{n} m</td></tr>" for n in range(60))
    + "</table>"
)

LANGUAGES = article("<p>Die Maßeinheit, die Einheit, η αμετρία, το μετρία, 大東京都.</p>")

TWIN_TABLES = article(
    '<table class="wikitable"><tr><th>Lode</th></tr><tr><td>1</td></tr><tr><td>2</td></tr></table>'
    * 2
)

PAGES = [
    Page("Granite", "Granite", GRANITE),
    Page("Granite_(band)", "Granite (band)", article("<p>Granite is a band from Oslo.</p>")),
    Page("Magma", "Magma", article("<p>Magma is molten rock below the surface.</p>")),
    Page("List_of_quarries", "List of quarries", LONG_TABLE),
    Page("Slate", "Slate", SLATE),
    Page("-ite", "-ite", SUFFIX),
    Page("Notation", "Notation", NOTATION),
    Page("Mining", "Mining", MINING),
    Page("Prices", "Prices", PRICES),
    Page("Cuts", "Cuts", CUTS),
    Page("Languages", "Languages", LANGUAGES),
    Page("Twin_tables", "Twin tables", TWIN_TABLES),
    Page(
        "Basalt",
        "Basalt",
        article(
            "<p>Basalt may refer to:</p><ul>"
            '<li><a href="Magma">Basalt (rock)</a>, a dark rock</li>'
            '<li><a href="Granite_(band)">Basalt (band)</a></li></ul>'
        ),
    ),
    Page(
        "/dev/null",
        "/dev/null",
        article('<h2 id="Use">Use</h2><p>Not made of <a href="../Slate">Slate</a>.</p>'),
    ),
    Page("Null_device", "Null device", section_stub("/dev/null#Use")),
    Page("Rock_cooling", "Rock cooling", section_stub("Granite#rate")),
    Page("Lost_section", "Lost section", section_stub("Granite#No_such_anchor")),
    Page("Missing_target", "Missing target", section_stub("Not_in_this_archive#Part")),
    # Two section redirects that lead to each other.
    Page("Loop_A", "Loop A", section_stub("Loop_B#Part")),
    Page("Loop_B", "Loop B", section_stub("Loop_A#Part")),
    Page("Style.css", "Granite style", "p { color: gray }", mimetype="text/css"),
    Page('Quoted_"stub"', 'Quoted "stub"', section_stub('Granite#"Mason\'s"_rock')),
]
REDIRECTS = {"Granitic_rock": ("Granitic rock", "Granite")}


class _PageItem(Item):
    def __init__(self, page: Page) -> None:
        super().__init__()
        self.page = page

    def get_path(self) -> str:
        return self.page.path

    def get_title(self) -> str:
        return self.page.title

    def get_mimetype(self) -> str:
        return self.page.mimetype

    def get_contentprovider(self) -> StringProvider:
        return StringProvider(self.page.content)

    def get_hints(self) -> dict[Hint, int]:
        return {Hint.FRONT_ARTICLE: 1}


def write_archive(path: Path, *, fulltext_index: bool, source: str = "en.wikipedia.org") -> Path:
    # Small clusters keep articles apart from the metadata, as in a real archive.
    creator = Creator(path).config_indexing(fulltext_index, "eng").config_clustersize(1024)
    with creator:
        for page in PAGES:
            creator.add_item(_PageItem(page))
        for redirect_path, (title, target) in REDIRECTS.items():
            creator.add_redirection(redirect_path, title, target, {Hint.FRONT_ARTICLE: 1})
        creator.add_metadata("Title", "Test Wikipedia")
        creator.add_metadata("Date", SNAPSHOT_DATE)
        creator.add_metadata("Source", source)
        creator.set_mainpath("Granite")
    return path


@pytest.fixture(autouse=True)
def no_real_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a server that the developer uses from answering the tests."""
    monkeypatch.setenv(SERVER_VARIABLE, NO_SERVER)


@pytest.fixture(scope="session")
def archive_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_archive(tmp_path_factory.mktemp("zim") / "test.zim", fulltext_index=True)


@pytest.fixture(scope="session")
def unindexed_archive_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_archive(tmp_path_factory.mktemp("zim") / "plain.zim", fulltext_index=False)


@pytest.fixture
def wiki(archive_path: Path) -> Iterator[ZimWiki]:
    yield ZimWiki(archive_path)
