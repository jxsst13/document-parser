"""Document to pieces for search or RAG."""
from __future__ import annotations

import json
import re

from ..model import Cell, Table, plain
from .markdown import block_markdown, escape, shorten


def to_jsonl(doc, max_chars=4000) -> str:
    return "".join(json.dumps(chunk, ensure_ascii=False) + "\n" for chunk in to_chunks(doc, max_chars))


def to_chunks(doc, max_chars=4000) -> list:
    """Section-aligned pieces for search or RAG. Each knows its breadcrumb path and pages.

    refs lists what the piece links to: {"text", "section_id", "path"} for a section of this
    document (section_id is that of the pieces it consists of) or {"text", "url"}.
    """
    if max_chars < 1:
        raise ValueError("max_chars must be at least 1")
    chunks = []
    sections = {s.id: s for s in doc.walk() if s.id}
    for section in doc.root.walk():
        n_before = len(chunks)
        piece = _Piece()

        def finish():
            if piece.texts:
                chunk = {"id": len(chunks), "section_id": section.id, "path": section.path, "title": section.title or doc.title or "",
                         "level": section.level, "page_start": min(piece.pages), "page_end": max(piece.pages),
                         "types": sorted(piece.kinds), "part": len(chunks) - n_before + 1, "text": "\n\n".join(piece.texts)}
                chunk["refs"] = _refs(piece.links, chunk["text"], sections)
                chunks.append(chunk)
        for block in section.blocks:
            if block.kind == "table":
                parts, pages = split_table(block, max_chars), block.pages or [block.page]
            else:
                links = [] if block.kind == "figure" else block.links
                parts, pages = [(text, links) for text in split_text(block_markdown(block), max_chars)], [block.page]
            for text, links in parts:
                if piece.size and piece.size + len(text) > max_chars:
                    finish()
                    piece = _Piece()
                piece.add(text, block.kind, pages, links)
        if section.level and not section.blocks and not section.children:      # the heading is all there is: "5.1 Age over 18"
            piece.add(escape(section.title), "heading", [section.page], [])
        finish()
    return chunks


class _Piece:
    """What goes into the next chunk."""

    def __init__(self):
        self.texts, self.size, self.pages, self.kinds, self.links = [], 0, set(), set(), []

    def add(self, text, kind, pages, links):
        self.texts.append(text)
        self.size += len(text)
        self.kinds.add(kind)
        self.pages.update(pages)
        self.links += links


def _refs(links, text, sections):
    """The links whose words are in this text; a long paragraph or table is spread over several chunks."""
    text = plain(re.sub(r"</?sup>|\\", "", text))
    refs = {}
    for link in links:
        if re.sub(r"[\^\\]", "", link.text) not in text:
            continue
        if link.section in sections:
            refs.setdefault((link.text, link.section),
                            {"text": link.text, "section_id": link.section, "path": sections[link.section].path})
        elif link.url:
            refs.setdefault((link.text, link.url), {"text": link.text, "url": link.url})
    return list(refs.values())


def split_table(table, max_chars):
    """[(Markdown, links in it)] of a table; a long one as several smaller ones, each with the header rows."""
    text = block_markdown(table)
    n_header, n_body = table.header_rows, table.n_rows - table.header_rows
    if len(text) <= max_chars or n_body <= 1:
        return [(text, [link for c in table.cells for link in c.links])]
    rows_per_part = max(1, int(n_body * max_chars / len(text)))
    starts = range(n_header, table.n_rows, rows_per_part)
    cells_of_part = [[] for _ in starts]
    for c in table.cells:                        # header cells, and merged ones, are repeated in each part they reach
        is_header = c.row < n_header
        first_part = 0 if is_header else (c.row - n_header) // rows_per_part
        last_part = len(starts) - 1 if is_header else (min(c.row + c.rowspan, table.n_rows) - 1 - n_header) // rows_per_part
        repeated = shorten(c.raw, last_part - first_part + 1)
        for n in range(first_part, last_part + 1):
            text = c.raw if n == first_part else repeated
            if is_header:
                cell = Cell(c.row, c.col, text, min(c.rowspan, n_header - c.row), c.colspan, c.links)
            else:
                first, last = max(c.row, starts[n]), min(c.row + c.rowspan, starts[n] + rows_per_part)
                cell = Cell(first - starts[n] + n_header, c.col, text, last - first, c.colspan, c.links)
            cells_of_part[n].append(cell)
    parts = []
    for start, cells in zip(starts, cells_of_part):
        end = min(table.n_rows, start + rows_per_part)
        caption = f"{table.caption or 'Table'} (rows {start - n_header + 1}-{end - n_header} of {n_body})"
        part = Table(table.page, (), n_header + end - start, table.n_cols, cells, n_header, caption)
        parts.append((block_markdown(part), [link for c in cells for link in c.links]))
    return parts


def split_text(text, max_chars):
    """Cut a long text at the ends of sentences, and a long sentence between words."""
    if len(text) <= max_chars:
        return [text]
    parts, current = [], ""
    for sentence in re.split(r"(?<=[.!?;])\s+", text):
        while len(sentence) > max_chars:
            if current:
                parts.append(current)
                current = ""
            space = sentence.rfind(" ", 0, max_chars)
            cut = space if space > max_chars // 2 else max_chars
            parts.append(sentence[:cut])
            sentence = sentence[cut:].lstrip()
        if current and len(current) + len(sentence) + 1 > max_chars:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return parts
