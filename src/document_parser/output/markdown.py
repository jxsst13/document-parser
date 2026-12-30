"""Document to Markdown, and the outline that says where in the Markdown each section is."""
from __future__ import annotations

import html
import os
import re
from urllib.parse import quote

from ..model import SUP_OFF, SUP_ON, Table
from ..structure.links import link_spans

MAX_HEADING = 6              # Markdown has no deeper headings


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
            parts.append("#" * min(MAX_HEADING, section.level + base_level - 1) + " " + escape(section.title))
        items = None                             # the list being written
        for block in section.blocks:
            mark_page(block.page)
            if block.kind == "list_item":
                goes_on = items is not None
                items = items or _List(block.depth)
                line = items.item(block, _with_links(block, links))
                if goes_on:
                    parts[-1] += "\n" + line
                else:
                    parts.append(line)
                continue
            items = None
            if block.kind == "paragraph":
                parts.append(_paragraph(_with_links(block, links)))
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
    parts = [f"# Outline: {doc.title or 'untitled'}", ""]
    for i, (start, section) in enumerate(zip(starts, sections)):
        following = zip(starts[i + 1:], sections[i + 1:])
        end = next((s - 1 for s, other in following if other.level <= section.level), len(lines))
        n_tables = sum(1 for block in section.blocks if block.kind == "table")
        tables = f", {n_tables} table{'s' if n_tables > 1 else ''}" if n_tables else ""
        indent = "  " * (section.level - 1)
        parts.append(f"{indent}- {escape(section.title)} (lines {start}-{end}, page {section.page}{tables})")
    return "\n".join(parts) + "\n"


# ---- text ------------------------------------------------------------------------------

def escape(text):
    """Text as Markdown: whatever would be read as markup is escaped, superscripts become <sup>."""
    text = re.sub(r"<(?=[A-Za-z/!?])", r"\\<", text)
    text = text.replace("*", "\\*").replace("](", "]\\(")
    text = re.sub(r"(?<![\w_\\])_(?=[^\W_])|(?<=[^\W_])_(?![\w_])", r"\\_", text)          # not in snake_case
    return text.replace(SUP_ON, "<sup>").replace(SUP_OFF, "</sup>")


def _escape_html(text):
    return html.escape(text, quote=False).replace(SUP_ON, "<sup>").replace(SUP_OFF, "</sup>")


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


def _paragraph(text):
    """Keep a paragraph from turning into a heading, list or quotation because of how it begins."""
    if re.match(r"\d+[.)] ", text):
        return re.sub(r"^(\d+)", r"\1\\", text)
    return "\\" + text if re.match(r"#|[-+>] ", text) else text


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
        for i, j in table.slots(cell):
            grid[i][j] = text
    # Markdown has a single header row: fold deeper headers into it.
    n_header = max(1, min(table.header_rows, table.n_rows))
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
        return f"{'  ' * block.depth}{bullet} {escape(block.raw)}"
    return escape(block.raw)
