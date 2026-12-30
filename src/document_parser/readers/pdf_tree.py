"""Blocks of a PDF to the section tree: title, captions, and what continues over a page break."""
from __future__ import annotations

import re

from ..model import Figure, ListItem, Paragraph, Section, Table, plain
from ..structure import tables as T
from ..structure.lines import PLAIN
from ..structure.titles import CAPTION, norm

CONTINUED = re.compile(r"\(?\bcont(inued|['’]?d)?\b\.?\)?", re.I)


def find_title(blocks, body, contents, n_pages):
    """The title of the document: the largest text of the first page, unless headings look the same."""
    if not blocks:
        return None
    first_page = [b for b in blocks if b.item is None and b.page == blocks[0].page]

    def has_words(b):
        return sum(c.isalpha() for c in b.text) > 3
    largest = max((b.size for b in first_page if has_words(b)), default=0)
    if largest < body.size + 1.5:
        return None
    title = []                                   # the first blocks of that size in a row
    for b in first_page:
        if b.size == largest and has_words(b):
            title.append(b)
        elif title:
            break
    text = " ".join(b.text for b in title)
    if len(text) > 400 or any(re.match(r"^\d+(\.\d+)*\.?\s", b.text) for b in title):
        return None
    first = title[0]
    n_same_later = sum(1 for b in blocks if b.item is None and b.page != first.page and b.nlines < 4
                       and (b.size, b.bold) == (first.size, first.bold))
    is_heading_style = n_same_later >= 2 and n_pages > 2
    if is_heading_style or norm(first.text) in {norm(e.title) for e in contents}:
        return None
    for b in title:
        b.dead = True
    return plain(text)


def attach_captions(blocks):
    """Attach 'Table 3 ...' / 'Figure 2 ...' lines to their object.

    Whether captions sit above or below is a house style, so it is learnt per document.
    """
    def is_caption(b):
        return b.item is None and not b.level and not b.dead and len(b.text) <= 900 and CAPTION.match(b.text)
    captions = [i for i, b in enumerate(blocks) if is_caption(b)]
    kind_of = {i: Figure if blocks[i].text[:3].lower() in ("fig", "sch") else Table for i in captions}

    def beside(i, direction):
        """The table or figure next to caption i, looking past one short line (a subtitle)."""
        for j in (i + direction, i + 2 * direction):
            if not 0 <= j < len(blocks) or blocks[j].page != blocks[i].page:
                return None
            b = blocks[j]
            if b.item is not None:
                return b.item if isinstance(b.item, kind_of[i]) else None
            if b.level or b.nlines > 2 or CAPTION.match(b.text):
                return None
        return None
    for kind in (Figure, Table):
        mine = [i for i in captions if kind_of[i] is kind]
        n_above = sum(1 for i in mine if beside(i, 1) and not beside(i, -1))            # caption above its object
        n_below = sum(1 for i in mine if beside(i, -1) and not beside(i, 1))
        usual = 1 if n_above > n_below or n_above == n_below and kind is Table else -1
        for direction in (usual, -usual):
            for i in mine:
                item = None if blocks[i].dead else beside(i, direction)
                if item is not None and not item.caption:
                    item.caption = plain(blocks[i].text)
                    blocks[i].dead = True


def build_tree(blocks, body, hyphens):
    """Put the blocks into sections. Returns the root section."""
    blocks = [b for b in blocks if not b.dead]
    attach_captions(blocks)
    builder = _TreeBuilder(body, hyphens)
    for b in blocks:
        if b.dead:
            continue
        if b.item is not None:
            builder.add_item(b)
        elif b.level:
            builder.open_section(b)
        else:
            builder.add_text(b)
    return builder.root


class _TreeBuilder:
    def __init__(self, body, hyphens):
        self.body, self.hyphens = body, hyphens
        self.root = Section("", 0, 1)
        self.open = [self.root]                  # the current section and those around it
        self.table, self.after_table = None, []  # table that may continue, and the blocks that came after it
        self.text = None                         # (item, its last block) of the text that may continue
        self.indents = []                        # left edges of the levels of the current list

    @property
    def section(self):
        return self.open[-1]

    def open_section(self, b):
        while self.section.level >= b.level:
            self.open.pop()
        title = " ".join(b.text.split())
        if b.runin:
            title = title.rstrip(".:")
        section = Section(plain(title), b.level, b.page + 1, b.bbox, b.source, b.conf, parent=self.section)
        self.section.children.append(section)
        self.open.append(section)
        self.table, self.text, self.indents = None, None, []

    # -- tables and figures

    def add_item(self, b):
        item = b.item
        if not isinstance(item, Table):
            if self.table is not None and item.page == self.table.page:
                self.after_table.append(b)
        elif self.table is not None and self._continues_table(item):
            T.join(self.table, item)
            self.after_table = []
            return
        else:
            self.table, self.after_table = item, []
        self.section.blocks.append(item)

    def _continues_table(self, item):
        if item.page != self.table.pages[-1] + 1:
            return False
        other_caption = item.caption and not CONTINUED.search(item.caption) and item.caption != self.table.caption
        if other_caption or not all(self._may_stand_between(b, item) for b in self.after_table):
            return False
        return T.continues(self.table, item)

    def _may_stand_between(self, b, item):
        """Footnotes and a stray short line may come between the parts of a table; text may not."""
        if b.size < self.body.size - .4:
            return True
        return len(self.after_table) <= 2 and b.page == item.page - 1 and b.nlines <= 2 and b.size < self.body.size + .1

    # -- text

    def add_text(self, b):
        self.after_table.append(b)
        if b.marker and len(b.text) > len(b.marker):
            self._add_list_item(b)
            return
        if self.text is not None:
            item, last = self.text
            if self._continues_over_break(b, item, last):
                item.raw = self.hyphens.join_lines([item.raw, b.text])
                self.text = (item, b)
                return
            if self._continues_list_item(b, item, last):
                item.raw = self.hyphens.join_lines([item.raw, b.text])
                return
        after_list = self.text is not None and isinstance(self.text[0], ListItem)
        if not after_list or b.lines[0].x0 < (self.indents[-1] if self.indents else 0) - 3:
            self.indents = []
        self._add(Paragraph(b.page + 1, b.bbox, b.text), b)

    def _add(self, item, b):
        self.section.blocks.append(item)
        self.text = (item, b)

    def _add_list_item(self, b):
        x = b.lines[0].x0
        while self.indents and x < self.indents[-1] - 3:
            self.indents.pop()
        if not self.indents or x > self.indents[-1] + 3:
            self.indents.append(x)
        is_plain_bullet = b.marker in PLAIN or ord(b.marker[0]) > 0xE000
        self._add(ListItem(b.page + 1, b.bbox, b.text[len(b.marker):].strip(), "-" if is_plain_bullet else b.marker,
                           len(self.indents) - 1), b)

    def _continues_over_break(self, b, item, last):
        """Does b go on with a paragraph cut by the end of a page or column?"""
        if b.page == last.page and b.col == last.col or b.page - last.page > 1:
            return False
        if abs(last.size - b.size) >= .6 or last.bold != b.bold:
            return False
        before = item.raw.rstrip()
        if not before or before[-1] in ".:;!?":
            return False
        reads_on = b.text[:1].islower() or before[-1] in ",-" or last.nlines > 1 and b.text[:1].isdigit()
        if not reads_on:
            return False
        placed = self.section.blocks             # only a table or figure may have come in between
        return bool(placed) and (item == placed[-1] or placed[-1].kind in ("figure", "table") and item in placed[-2:-1])

    def _continues_list_item(self, b, item, last):
        """A line that hangs below the first line of a list item."""
        return (isinstance(item, ListItem) and self.section.blocks[-1] is item and b.page == last.page
                and b.text[:1].islower() and item.raw.rstrip()[-1:] not in ".;:" and abs(last.size - b.size) < .6)
