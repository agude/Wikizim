"""Convert inline Wikipedia HTML to single-line Markdown text."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from lxml.html import HtmlElement

from wikizim.models import Spans

SKIPPED_TAGS = frozenset({"style", "script", "noscript", "link", "meta", "img", "audio", "video"})
SKIPPED_CLASSES = frozenset(
    {
        "ambox",
        "catlinks",
        "gallery",
        "infobox-caption",
        "metadata",
        "mw-cite-backlink",
        "mw-editsection",
        "mw-editsection-like",
        "mw-indicators",
        "mw-references-wrap",
        "navbox",
        "navbox-styles",
        "noprint",
        "portalbox",
        "printfooter",
        "references",
        "reflist",
        "side-box",
        "sidebar",
        "sistersitebox",
        "thumb",
        "toc",
        "vertical-navbox",
    }
)
LINE_BREAKING_TAGS = frozenset({"br", "li", "div", "p", "tr", "dd", "dt"})
CELL_TAGS = frozenset({"td", "th"})

# Templates add these to control line wrapping. A joiner inside a word can be
# meaningful, so only one that ends a word is removed.
WRAPPING_CONTROLS = re.compile(r"\u2060|\u200d(?=[\s\[;,.)]|$)")
CITATION = re.compile(r"\[\^([^\]]+)\]")
# Unicode reserves these two for use inside a program, so no article has them.
# They surround text that must stay as it is until split_marks removes them.
VERBATIM_START, VERBATIM_END = "\ufdd0", "\ufdd1"
STYLE_WRAPPER = re.compile(r"\{\\(?:displaystyle|textstyle)\s*(.*)\}")


@dataclass(frozen=True)
class TextOptions:
    include_links: bool = False
    include_refs: bool = False


@dataclass
class InlineRenderer:
    """Render the inline content of one article."""

    article_path: str
    options: TextOptions

    def render(
        self,
        element: HtmlElement,
        *,
        line_break: str = " ",
        in_table: bool = False,
        skip: Callable[[HtmlElement], bool] | None = None,
    ) -> str:
        """Return the marked text of an element, joining its lines with line_break."""
        pieces: list[str] = []
        self._append_children(element, pieces, in_table, skip)
        text = join_lines("".join(pieces), line_break)
        return text.replace("|", "\\|") if in_table else text

    def render_plain(self, element: HtmlElement) -> str:
        """Return the text of an element without marks around verbatim parts."""
        return split_marks(self.render(element))[0]

    def append(
        self,
        element: HtmlElement,
        pieces: list[str],
        in_table: bool = False,
        skip: Callable[[HtmlElement], bool] | None = None,
    ) -> None:
        """Append the raw text of an element, with a newline at each line break."""
        if is_reference(element):
            self._append_reference(element, pieces)
        elif is_math(element):
            pieces.append(mark_verbatim(_render_math(element, in_table)))
        elif not is_skipped(element) and not (skip and skip(element)):
            self._append_visible(element, pieces, in_table, skip)

    def _append_visible(
        self,
        element: HtmlElement,
        pieces: list[str],
        in_table: bool,
        skip: Callable[[HtmlElement], bool] | None,
    ) -> None:
        breaks_line = element.tag in LINE_BREAKING_TAGS
        if breaks_line:
            pieces.append("\n")
        elif element.tag in CELL_TAGS:
            pieces.append(" ")

        inner: list[str] = []
        self._append_children(element, inner, in_table, skip)
        content = "".join(inner)
        if element.tag in ("sup", "sub") and content.strip():
            pieces.append(_render_script(element.tag, content.strip()))
        elif element.tag == "a" and self.options.include_links:
            pieces.append(self._render_link(element, content))
        else:
            pieces.append(content)

        if breaks_line:
            pieces.append("\n")

    def _append_children(
        self,
        element: HtmlElement,
        pieces: list[str],
        in_table: bool,
        skip: Callable[[HtmlElement], bool] | None,
    ) -> None:
        pieces.append(flatten_source_text(element.text))
        for child in element:
            if isinstance(child.tag, str):
                self.append(child, pieces, in_table, skip)
            pieces.append(flatten_source_text(child.tail))

    def _append_reference(self, element: HtmlElement, pieces: list[str]) -> None:
        if not self.options.include_refs:
            return
        if not cited_note_id(element):
            # A page number that follows a citation, such as ": 12".
            self._append_children(element, pieces, in_table=False, skip=None)
            return
        label = reference_label(element)
        if label:
            # A footnote mark, because [1] is how a section ID looks.
            pieces.append(f"[^{label}]")

    def _render_link(self, element: HtmlElement, content: str) -> str:
        target = article_link_target(element.get("href") or "", self.article_path)
        if target is None or not content.strip():
            return content
        # Angle brackets keep parentheses in a path from ending the link.
        destination = f"<{target}>" if re.search(r"[()\s]", target) else target
        return f"[{content.strip()}{mark_verbatim(f']({destination})')}"


def class_names(element: HtmlElement) -> set[str]:
    return set((element.get("class") or "").split())


def is_skipped(element: HtmlElement) -> bool:
    """Tell whether an element is page furniture rather than article text."""
    if element.tag in SKIPPED_TAGS or element.tag == "figure":
        return True
    if element.get("role") == "navigation":
        return True
    if "display:none" in "".join((element.get("style") or "").lower().split()):
        return True
    return not SKIPPED_CLASSES.isdisjoint(class_names(element))


def is_reference(element: HtmlElement) -> bool:
    return element.tag == "sup" and "reference" in class_names(element)


def cited_note_id(mark: HtmlElement) -> str:
    """Return the ID of the note that a reference mark links to, if any."""
    link = mark.find(".//a")
    fragment = (link.get("href") or "").partition("#")[2] if link is not None else ""
    return fragment if fragment.startswith("cite_note") else ""


def reference_label(mark: HtmlElement) -> str:
    """Return the label of a reference mark, such as 1 or nb_1.

    A label has no spaces in Markdown, and so a page never ends inside one.
    """
    return "_".join("".join(mark.itertext()).split()).strip("[]")


def cited_labels(text: str) -> list[str]:
    return CITATION.findall(text)


def mark_verbatim(text: str) -> str:
    return f"{VERBATIM_START}{_without_marks(text)}{VERBATIM_END}" if text else ""


def split_marks(marked: str) -> tuple[str, Spans]:
    """Return a text without its marks, and the spans that they surrounded."""
    spans: list[tuple[int, int]] = []
    text = ""
    for part in marked.split(VERBATIM_END):
        plain, mark, verbatim = part.partition(VERBATIM_START)
        text += plain
        if mark:
            spans.append((len(text), len(text) + len(verbatim)))
            text += verbatim
    return text, tuple(spans)


def _without_marks(text: str) -> str:
    return text.replace(VERBATIM_START, "").replace(VERBATIM_END, "")


def is_math(element: HtmlElement) -> bool:
    return element.tag == "math" or "mwe-math-element" in class_names(element)


def flatten_source_text(text: str | None) -> str:
    """Turn source newlines into spaces, so that a newline always means a break."""
    return re.sub(r"\s", " ", _without_marks(text)) if text else ""


def join_lines(text: str, line_break: str) -> str:
    """Collapse whitespace, and put line_break between lines that need one."""
    joined = ""
    for raw_line in WRAPPING_CONTROLS.sub("", text).split("\n"):
        line = " ".join(raw_line.split())
        if not line:
            continue
        if not joined or line[0] in ",;)" or joined[-1] == "(":
            joined += line
        elif joined[-1] in ",;:":
            joined += f" {line}"
        else:
            joined += f"{line_break}{line}"
    return joined


def article_link_target(href: str, article_path: str) -> str | None:
    """Return the archive path an internal link points at, or None."""
    if not href or href.startswith("#"):
        return None
    try:
        parts = urlsplit(href)
    except ValueError:
        # Editors make mistakes in external links, such as http://[example.
        return None
    if parts.scheme or parts.netloc or not parts.path or parts.path.startswith("/"):
        return None
    # A title can contain slashes, so links use ../ as if it named a folder.
    # urljoin does not fit: it reads a ? in the path as the start of a query,
    # and drops the empty segment that begins a title such as /dev/null.
    segments = article_path.lstrip("/").split("/")[:-1]
    for segment in parts.path.split("/"):
        if segment == "..":
            del segments[-1:]
        elif segment != ".":
            segments.append(unquote(segment))
    path = "/".join(segments)
    return None if path.startswith("_") else path


def _render_script(tag: str, content: str) -> str:
    marker = "^" if tag == "sup" else "_"
    return f"{marker}{content}" if len(content) == 1 else f"{marker}{{{content}}}"


def _render_math(element: HtmlElement, in_table: bool) -> str:
    math = element if element.tag == "math" else element.find(".//math")
    if math is None:
        return ""
    # Wikipedia's annotation element is cut short where TeX has a space before
    # a colon or a similar mark, so prefer the attribute.
    annotation = math.findtext(".//annotation")
    tex = " ".join((math.get("alttext") or annotation or mathml_to_tex(math)).split())
    wrapper = STYLE_WRAPPER.fullmatch(tex)
    if wrapper and _has_balanced_braces(wrapper.group(1)):
        tex = wrapper.group(1).strip()
    if not tex:
        return ""
    if in_table:
        # A pipe would end the table cell, and \| already means a double bar.
        tex = tex.replace("\\|", "\\Vert ").replace("|", "\\vert ")

    is_display = math.get("display") == "block" or "mwe-math-element-block" in class_names(element)
    return f"$${tex}$$" if is_display else f"${tex}$"


def _has_balanced_braces(tex: str) -> bool:
    """Tell a wrapped formula from one like {\\displaystyle a}={b}."""
    depth = 0
    # Match escapes too: the brace in \\} is not escaped, but the one in \} is.
    for token in re.findall(r"\\.|[{}]", tex):
        depth += (token == "{") - (token == "}")
        if depth < 0:
            return False
    return depth == 0


def mathml_to_tex(node: HtmlElement) -> str:
    """Convert presentation MathML that carries no TeX source.

    Covers the constructs whose meaning is lost as plain text: fractions,
    roots, scripts, and accents. Other elements contribute their text.
    """
    children = [mathml_to_tex(child) for child in node if isinstance(child.tag, str)]
    templates = {
        ("mfrac", 2): r"\frac{%s}{%s}",
        ("mroot", 2): r"\sqrt[%2$s]{%1$s}",
        ("msup", 2): "%s^{%s}",
        ("mover", 2): r"\overset{%2$s}{%1$s}",
        ("msub", 2): "%s_{%s}",
        ("munder", 2): "%s_{%s}",
        ("msubsup", 3): "%s_{%s}^{%s}",
        ("munderover", 3): "%s_{%s}^{%s}",
    }
    if node.tag == "msqrt":
        return rf"\sqrt{{{''.join(children)}}}"
    template = templates.get((str(node.tag), len(children)))
    if template is None:
        return (node.text or "").strip() + "".join(children)
    if "$s" in template:
        return template.replace("%1$s", children[0]).replace("%2$s", children[1])
    return template % tuple(children)
