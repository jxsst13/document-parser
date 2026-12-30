"""Blocks of a Word file to the section tree."""
from __future__ import annotations

import re
from collections import Counter

from ..model import Document, Figure, Link, ListItem, Paragraph, Section, plain
from ..structure.blocks import Block
from ..structure.contents import CONTENTS
from ..structure.headings import find_headings
from ..structure.links import finish_links, set_anchors, text_holders
from ..structure.titles import CAPTION


class WordBlock(Block):
    __slots__ = ("style",                        # name of its Word style
                 "list_level",
                 "bookmarks",                    # names other places use to link to it
                 "links",                        # (words, url, bookmark)
                 "figures")                      # pictures that stood in the cells of a table

    def __init__(self, text="", page=0, item=None):
        super().__init__(text, page, item)
        self.nlines, self.air = 1 + len(text) // 95, True                      # a guess: Word lays out lines on screen
        self.style, self.list_level = "", 0
        self.bookmarks, self.links, self.figures = [], [], []


def build_document(blocks, base_size, n_pages, warnings):
    paragraphs = [b for b in blocks if b.item is None]
    looks = Counter()
    for b in paragraphs:
        if b.style != "footnote":
            looks[b.size, b.bold] += len(b.text)
    body = WordBlock()
    body.size, body.bold = looks.most_common(1)[0][0] if looks else (base_size, False)

    has_headings = any(b.level for b in paragraphs)
    title = next((b for b in paragraphs[:40] if b.style == "title"), None)
    if not has_headings:
        if title is None:
            title = _largest(paragraphs[:12], body)
            if title is not None and sum(1 for b in paragraphs if b.size == title.size) > 1:
                title = None
            if title is not None:
                title.dead = True
        _infer_headings(blocks, body)
    if title is None and not any(b.level for b in paragraphs[:2]):
        title = _largest([b for b in paragraphs[:12] if not b.level], body)
    if title is not None:
        title.dead, title.level = True, 0

    _attach_captions([b for b in blocks if not b.dead])
    root, section_of = _build_tree(blocks)
    document = Document(root, plain(title.text) if title is not None else None, n_pages, warnings)
    set_anchors(document)
    _resolve_bookmarks(document, section_of)
    finish_links(document)
    return document


def _largest(paragraphs, body):
    """The paragraph in the largest type, if that is clearly larger than the running text."""
    largest = max(paragraphs, key=lambda b: b.size, default=None)
    return largest if largest is not None and largest.size >= body.size + 3 else None


def _infer_headings(blocks, body):
    """No heading styles used: fall back to typography, as for PDFs."""
    for b in blocks:
        b.body_size = body.size
        if b.item is not None:
            b.size = body.size
            continue
        in_capitals = b.text.isupper() and len(b.text) > 3
        b.distinct = b.size >= body.size + .8 or b.bold and not body.bold or b.underline or in_capitals
        if b.marker and not re.match(r"[\dA-Z]", b.marker):
            b.distinct = False
        elif b.marker and b.distinct:            # the number of a heading, not of a list item
            b.text, b.marker = f"{b.marker} {b.text}", None
    not_headings = [b for b in blocks if b.style in ("footnote", "caption")]
    were_dead = [b.dead for b in not_headings]
    for b in not_headings:
        b.dead = True
    find_headings(blocks, body, [], [], len({b.page for b in blocks}), True)
    for b, was_dead in zip(not_headings, were_dead):
        b.dead = was_dead
    for b in blocks:
        if b.source:
            b.source = "style"


def _attach_captions(blocks):
    """'Table 3 ...' normally stands above its table, 'Figure 2 ...' below its figure."""
    for i, b in enumerate(blocks):
        is_caption = b.item is None and not b.level and len(b.text) <= 600 and (b.style == "caption" or CAPTION.match(b.text))
        if not is_caption:
            continue
        of_figure = b.text[:3].lower() in ("fig", "sch")
        for j in (i - 1, i + 1) if of_figure else (i + 1, i - 1):
            item = blocks[j].item if 0 <= j < len(blocks) else None
            if item is not None and isinstance(item, Figure) == of_figure and not item.caption:
                item.caption = plain(b.text)
                blocks[j].bookmarks = blocks[j].bookmarks + b.bookmarks        # links to the caption mean its object
                b.dead = True
                break


def _build_tree(blocks):
    """(root section, {bookmark: section it is in})"""
    root = Section("", 0, 1)
    current, section_of = root, {}
    levels = []                                  # as Word gives them, of the current section and those around it
    for b in blocks:
        if b.dead or b.level and CONTENTS.match(b.text):
            continue
        if b.item is not None:
            current.blocks += [b.item, *b.figures]
        elif b.level:
            while levels and levels[-1] >= b.level:
                levels.pop()
                current = current.parent
            levels.append(b.level)               # its length is the depth, so skipped levels leave no gap
            section = Section(plain(b.text), len(levels), b.page, (), b.source or "word", .7 if b.source else .95, parent=current)
            current.children.append(section)
            current = section
        else:
            links = [Link(*link) for link in b.links]                          # .section holds a bookmark for now
            current.blocks.append(ListItem(b.page, (), b.text, b.marker, min(b.list_level, 8), links) if b.marker
                                  else Paragraph(b.page, (), b.text, links))
        section_of.update((name, current) for name in b.bookmarks)
    return root, section_of


def _resolve_bookmarks(document, section_of):
    """Replace the bookmark in Link.section by the id of the section it is in."""
    for section, _, holder in text_holders(document):
        for link in holder.links:
            target = section_of.get(link.section)
            link.section = target.id if target is not None and target is not section else ""
        holder.links = [link for link in holder.links if link.url or link.section]
