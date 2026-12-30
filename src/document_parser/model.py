"""Public document model. Coordinates are points, origin top-left of the upright page."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator, Optional

# Private-use markers wrap superscripts so that renderers can decide how to show them.
SUP_ON, SUP_OFF = "\ue000", "\ue001"


def plain(s: str) -> str:
    """Marked-up internal text -> plain text; superscripts become ^x."""
    return s.replace(SUP_ON, "^").replace(SUP_OFF, "")


@dataclass
class Link:
    raw: str                        # the words that carry it, as they stand in the text around them
    url: str = ""                   # web or mail address
    section: str = ""               # or the id of a section of this document
    source: str = "link"            # link: clickable in the file | text: a printed "see Section 5.1"

    @property
    def text(self) -> str:
        return plain(self.raw)


@dataclass
class Block:
    page: int                       # 1-based page the block starts on
    bbox: tuple                     # (x0, y0, x1, y1) on that page
    kind: str = field(default="block", init=False)


@dataclass
class Paragraph(Block):
    raw: str = ""
    links: list = field(default_factory=list)

    def __post_init__(self):
        self.kind = "paragraph"

    @property
    def text(self) -> str:
        return plain(self.raw)


@dataclass
class ListItem(Block):
    raw: str = ""
    marker: str = "-"
    depth: int = 0
    links: list = field(default_factory=list)

    def __post_init__(self):
        self.kind = "list_item"

    @property
    def text(self) -> str:
        return plain(self.raw)


@dataclass
class Cell:
    row: int
    col: int
    raw: str
    rowspan: int = 1
    colspan: int = 1
    links: list = field(default_factory=list)

    @property
    def text(self) -> str:
        return plain(self.raw)


@dataclass
class Table(Block):
    n_rows: int = 0
    n_cols: int = 0
    cells: list = field(default_factory=list)
    header_rows: int = 1
    caption: Optional[str] = None
    pages: list = field(default_factory=list)   # every page the table covers
    method: str = "ruled"                       # ruled | rules | aligned
    regions: list = field(default_factory=list)  # [(page, bbox)]

    def __post_init__(self):
        self.kind = "table"

    @property
    def grid(self) -> list:
        """Rectangular list of rows; a merged cell's text is repeated in every slot it covers."""
        grid = [[""] * self.n_cols for _ in range(self.n_rows)]
        for cell in self.cells:
            for i, j in self.slots(cell):
                grid[i][j] = cell.text
        return grid

    def slots(self, cell) -> Iterator[tuple]:
        """(row, column) of every place in the grid that a cell covers."""
        for i in range(cell.row, min(cell.row + cell.rowspan, self.n_rows)):
            for j in range(cell.col, min(cell.col + cell.colspan, self.n_cols)):
                yield i, j

    @property
    def has_spans(self) -> bool:
        return any(c.rowspan > 1 or c.colspan > 1 for c in self.cells)


@dataclass
class Figure(Block):
    caption: Optional[str] = None
    text: str = ""                  # labels found inside the figure
    path: Optional[str] = None      # set when images are extracted

    def __post_init__(self):
        self.kind = "figure"


@dataclass
class Section:
    title: str
    level: int                      # 1 = top level; 0 = the document root
    page: int = 1
    bbox: tuple = ()
    source: str = ""                # evidence for the level: bookmark | toc | tag | number | style
    confidence: float = 1.0
    blocks: list = field(default_factory=list)
    children: list = field(default_factory=list)
    parent: Optional["Section"] = field(default=None, repr=False, compare=False)
    id: str = ""                    # anchor of the heading in Markdown; what links point to

    def walk(self) -> Iterator["Section"]:
        yield self
        for c in self.children:
            yield from c.walk()

    @property
    def path(self) -> list:
        """Titles from the top-level section down to this one."""
        titles, section = [], self
        while section is not None and section.level > 0:
            titles.append(section.title)
            section = section.parent
        return titles[::-1]

    def find(self, text: str) -> Optional["Section"]:
        """First section at or below this one whose title contains `text` (case-insensitive)."""
        text = text.lower()
        return next((s for s in self.walk() if s.level and text in s.title.lower()), None)


@dataclass
class Document:
    root: Section
    title: Optional[str]
    n_pages: int
    warnings: list = field(default_factory=list)

    @property
    def sections(self) -> list:
        return self.root.children

    def walk(self) -> Iterator[Section]:
        """Every section in reading order (the root is skipped)."""
        sections = self.root.walk()
        next(sections)
        return sections

    def find(self, text: str) -> Optional[Section]:
        return self.root.find(text)

    def _blocks(self, kind):
        return [b for s in self.root.walk() for b in s.blocks if b.kind == kind]

    @property
    def tables(self) -> list:
        return self._blocks("table")

    @property
    def figures(self) -> list:
        return self._blocks("figure")

    def outline(self) -> str:
        return "\n".join("  " * (s.level - 1) + s.title for s in self.walk())

    def to_markdown(self, **kw) -> str:
        from .output import to_markdown
        return to_markdown(self, **kw)

    def to_dict(self) -> dict:
        from .output import to_dict
        return to_dict(self)
