"""Typed results shared by the library and the command line."""

from dataclasses import dataclass, field
from typing import Literal

BlockKind = Literal[
    "heading", "paragraph", "hatnote", "quote", "list_item", "table_row", "code", "field"
]


@dataclass(frozen=True)
class Block:
    """One unit of article text. Reading and searching never reorder blocks."""

    kind: BlockKind
    text: str
    # Markdown header of the table that a table_row belongs to.
    table_header: str = ""


@dataclass
class Section:
    id: str
    title: str
    depth: int
    blocks: list[Block] = field(default_factory=list)
