"""Document to Markdown, and the outline that says where in the Markdown each section is."""
from __future__ import annotations

import html
import os
import re
from urllib.parse import quote

from ..model import SUP_OFF, SUP_ON, Table
from ..structure.links import link_spans

MAX_HEADING = 6              # Markdown has no deeper headings
MAX_REPEATED = 100_000       # characters that a merged cell may take when its text is repeated


def to_markdown(doc, tables="auto", page_markers=False, base_level=1, include_title=True, relative_to=None, links=True) -> str:
    """Markdown with real heading depth; sections deeper than 6 are clamped to ######.

    links: write links and references to other sections as Markdown links (#heading-anchor).
    relative_to: folder the Markdown will be saved in, so that links to extracted images work.
    """
    parts, page = [], 0
    if doc.title and include_title:
        parts.append(f"**{escape(doc.title)}**")

    def mark_page(number):
        nonlocal page
        if page_markers and number != page:
            page = number
            parts.append(f"<!-- page {page} -->")
    for section in doc.root.walk():
        if section.level:
            mark_page(section.page)
            parts.append("#" * min(MAX_HEADING, section.level + base_level - 1) + " " + _heading(section.title))
        items = None                             # the list being written
        for block in section.blocks:
            mark_page(block.page)
            if block.kind == "list_item":
                goes_on = items is not None
                items = items or _List(block.depth)
                line = items.item(block, _plain_start(_with_links(block, links)))
                if goes_on:
                    parts[-1] += "\n" + line
                else:
                    parts.append(line)
                continue
            items = None
            if block.kind == "paragraph":
                parts.append(_plain_start(_with_links(block, links)))
            elif block.kind == "table":
                if block.caption:
                    parts.append(f"**{escape(block.caption)}**")
                parts.append(table_markdown(block, tables, links))
            elif block.kind == "figure":
                parts.append(_figure(block, relative_to))
                if block.text:
                    parts.append(_figure_text(block))
    return "\n\n".join(parts) + "\n"


def to_outline(doc, markdown=None) -> str:
    """Contents list with Markdown line ranges and pages, so an agent can open just the part it needs."""
    lines = (to_markdown(doc) if markdown is None else markdown).split("\n")
    starts = [n for n, line in enumerate(lines, 1) if re.match(r"^#{1,6} ", line)]
    sections = list(doc.walk())
    if len(starts) != len(sections):
        raise ValueError("this Markdown was not produced from this document")
    ends, after = [len(lines)] * len(starts), []                               # after: later sections, the nearest last
    for i in reversed(range(len(starts))):
        while after and sections[after[-1]].level > sections[i].level:
            after.pop()                          # a part of this section
        if after:
            ends[i] = starts[after[-1]] - 1
        after.append(i)
    parts = [f"# Outline: {doc.title or 'untitled'}", ""]
    for start, end, section in zip(starts, ends, sections):
        n_tables = sum(1 for block in section.blocks if block.kind == "table")
        tables = f", {n_tables} table{'s' if n_tables > 1 else ''}" if n_tables else ""
        indent = "  " * (section.level - 1)
        parts.append(f"{indent}- {escape(section.title)} (lines {start}-{end}, page {section.page}{tables})")
    return "\n".join(parts) + "\n"


# ---- text ------------------------------------------------------------------------------

def escape(text):
    """Text as Markdown: whatever would be read as markup is escaped, superscripts become <sup>."""
    text = re.sub(r"\\(?=[!-/:-@\[-`{-~])", r"\\\\", text)                      # a backslash of the text must not undo ours
    text = re.sub(r"<(?=[A-Za-z/!?])", r"\\<", text)
    text = re.sub(r"&(?=#?\w+;)", r"\\&", text)                               # "&lt;" is not "<"
    text = text.replace("*", "\\*").replace("`", "\\`").replace("](", "]\\(")
    text = re.sub(r"(?<![\w_\\])_(?=[^\W_])|(?<=[^\W_])_(?![\w_])", r"\\_", text)          # not in snake_case
    return text.replace(SUP_ON, "<sup>").replace(SUP_OFF, "</sup>")


def _escape_html(text):
    return html.escape(text, quote=False).replace(SUP_ON, "<sup>").replace(SUP_OFF, "</sup>").replace("\n", "<br>")


def _with_links(holder, links, as_html=False):
    """The text of a paragraph, list item or cell, with its links written out."""
    write = _escape_html if as_html else escape
    raw, parts, position = holder.raw, [], 0
    for start, end, link in link_spans(raw, holder.links) if links and holder.links else ():
        address = "#" + quote(link.section, safe="-_") if link.section else _url(link.url)
        words = write(raw[start:end])
        parts.append(write(raw[position:start]))
        if as_html:
            parts.append(f'<a href="{html.escape(address)}">{words}</a>')
        else:
            parts.append(f"[{_escape_brackets(words)}]({address})")
        position = end
    return "".join(parts) + write(raw[position:])


def _url(url):
    """Without characters that end a Markdown link or a table cell."""
    return url.replace("(", "%28").replace(")", "%29").replace("|", "%7C")


def _escape_brackets(text):
    return text.replace("[", "\\[").replace("]", "\\]")


def _plain_start(text):
    """Keep a paragraph from turning into something else because of how it begins.

    ">18 years" is no quotation, "# of doses" no heading, "- 5" no list, "[1]: http..." no link definition.
    """
    if re.match(r"\d+[.)]( |$)", text):
        return re.sub(r"^(\d+)", r"\1\\", text)
    return "\\" + text if re.match(r"#|>|[-+]( |$)|~~~|[-=_ ]{3,}$|\[[^\]]*\]:", text) else text


def _heading(title):
    return re.sub(r"(#+)$", r"\\\1", escape(title))                          # Markdown drops a "#" at the end of a heading


class _List:
    """Writes the items of one list."""

    def __init__(self, depth):
        self.base_depth = depth
        self.last = {}                           # depth -> number of the last item there

    def item(self, block, text):
        self.base_depth = min(self.base_depth, block.depth)
        number = re.match(r"^(\d+)[.)]$", block.marker)
        bullet, label = "-", ""
        if number:
            bullet = block.marker
            if block.depth in self.last and int(number[1]) != self.last[block.depth] + 1:
                bullet, label = "-", block.marker + " "                       # Markdown would silently renumber 1, 2, 4 to 1, 2, 3
        elif block.marker != "-":
            label = escape(block.marker) + " "                                 # "a)" has no Markdown of its own
        self.last = {depth: n for depth, n in self.last.items() if depth < block.depth}
        if number:
            self.last[block.depth] = int(number[1])
        return "    " * (block.depth - self.base_depth) + f"{bullet} {label}{text}"


# ---- figures and tables --------------------------------------------------------------------

def _figure(figure, relative_to):
    alt = _escape_brackets(escape(figure.caption or "Figure"))
    if not figure.path:
        return f"*[{alt}]*"
    path = os.path.relpath(figure.path, relative_to) if relative_to else figure.path
    return f"![{alt}]({quote(path.replace(os.sep, '/'))})"


def _figure_text(figure):
    return "Text in figure: " + escape("; ".join(figure.text.split("\n")))


def table_markdown(table: Table, style="auto", links=True) -> str:
    """'pipe' repeats merged cells' text; 'html' keeps rowspan/colspan; 'auto' picks html only when needed."""
    if style == "html" or style == "auto" and table.has_spans:
        return _html_table(table, links)
    return _pipe_table(table, links)


def shorten(text, n_times):
    """Text of a cell that is written many times. Cut only where a small file could make gigabytes of it."""
    return text if len(text) * n_times <= MAX_REPEATED or len(text) <= 200 else text[:200] + " ..."


def _html_table(table, links):
    rows = [""] * table.n_rows
    for cell in sorted(table.cells, key=lambda c: (c.row, c.col)):
        tag = "th" if cell.row < table.header_rows else "td"
        spans = f' rowspan="{cell.rowspan}"' if cell.rowspan > 1 else ""
        spans += f' colspan="{cell.colspan}"' if cell.colspan > 1 else ""
        rows[cell.row] += f"<{tag}{spans}>{_with_links(cell, links, as_html=True)}</{tag}>"
    return "\n".join(["<table>", *(f"<tr>{row}</tr>" for row in rows), "</table>"])


def _pipe_table(table, links):
    grid = [[""] * table.n_cols for _ in range(table.n_rows)]
    for cell in table.cells:
        text = _with_links(cell, links).replace("|", "\\|").replace("\n", "<br>")
        repeated = shorten(text, cell.rowspan * cell.colspan)
        for i, j in table.slots(cell):
            grid[i][j] = repeated
        grid[cell.row][cell.col] = text
    # Markdown has a single header row: fold deeper headers into it.
    n_header = table.header_rows if 0 < table.header_rows < table.n_rows else 1
    header = [" / ".join(dict.fromkeys(row[j] for row in grid[:n_header] if row[j])) for j in range(table.n_cols)]

    def line(cells):
        return "| " + " | ".join(cells) + " |"
    return "\n".join([line(header), "|" + " --- |" * table.n_cols, *map(line, grid[n_header:])])


# ---- blocks by themselves, for search chunks --------------------------------------------------

def block_markdown(block):
    """One block, without links."""
    if block.kind == "table":
        caption = f"**{escape(block.caption)}**\n\n" if block.caption else ""
        return caption + table_markdown(block, links=False)
    if block.kind == "figure":
        text = " " + _figure_text(block) if block.text else ""
        return f"[Figure: {escape(block.caption or 'no caption')}]{text}"
    if block.kind == "list_item":
        is_number = re.match(r"^\d+[.)]$", block.marker)
        bullet = block.marker if is_number else "-" if block.marker == "-" else f"- {block.marker}"
        return f"{'  ' * block.depth}{bullet} {_plain_start(escape(block.raw))}"
    return _plain_start(escape(block.raw))
