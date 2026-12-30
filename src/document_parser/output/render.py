"""Document -> Markdown / plain dict."""
from __future__ import annotations

import html
import os
import re
from urllib.parse import quote

from ..structure.links import link_spans
from ..model import SUP_OFF, SUP_ON, Table


def _md(s):
    s = re.sub(r"<(?=[A-Za-z/!?])", r"\\<", s)
    s = s.replace("*", "\\*").replace("](", "]\\(")
    s = re.sub(r"(?<![\w_\\])_(?=[^\W_])|(?<=[^\W_])_(?![\w_])", r"\\_", s)
    return s.replace(SUP_ON, "<sup>").replace(SUP_OFF, "</sup>")


def _html(s):
    return html.escape(s, quote=False).replace(SUP_ON, "<sup>").replace(SUP_OFF, "</sup>")


def _linked(x, links, as_html=False):
    """The text of a paragraph, list item or cell, with its links written out."""
    esc = _html if as_html else _md
    out, at = [], 0
    for a, z, l in link_spans(x.raw, x.links) if links and x.links else ():
        to = "#" + quote(l.section, safe="-_") if l.section else l.url.replace("(", "%28").replace(")", "%29").replace("|", "%7C")
        words = esc(x.raw[a:z])
        out += [esc(x.raw[at:a]), f'<a href="{html.escape(to)}">{words}</a>' if as_html else
                "[" + words.replace("[", "\\[").replace("]", "\\]") + f"]({to})"]
        at = z
    return "".join(out) + esc(x.raw[at:])


def table_markdown(t: Table, style="auto", links=True) -> str:
    """'pipe' repeats merged cells' text; 'html' keeps rowspan/colspan; 'auto' picks html only when needed."""
    if style == "html" or style == "auto" and t.has_spans:
        rows = [[] for _ in range(t.n_rows)]
        for c in sorted(t.cells, key=lambda c: (c.row, c.col)):
            tag = "th" if c.row < t.header_rows else "td"
            span = (f' rowspan="{c.rowspan}"' if c.rowspan > 1 else "") + (f' colspan="{c.colspan}"' if c.colspan > 1 else "")
            rows[c.row].append(f"<{tag}{span}>{_linked(c, links, True)}</{tag}>")
        return "<table>\n" + "\n".join("<tr>" + "".join(r) + "</tr>" for r in rows) + "\n</table>"
    g = [[""] * t.n_cols for _ in range(t.n_rows)]
    for c in t.cells:
        for i in range(c.row, min(c.row + c.rowspan, t.n_rows)):
            for j in range(c.col, min(c.col + c.colspan, t.n_cols)):
                g[i][j] = _linked(c, links).replace("|", "\\|").replace("\n", "<br>")
    # Markdown has a single header row: fold deeper headers into it.
    h = max(1, min(t.header_rows, t.n_rows))
    head = []
    for j in range(t.n_cols):
        parts = []
        for i in range(h):
            if g[i][j] and g[i][j] not in parts:
                parts.append(g[i][j])
        head.append(" / ".join(parts))
    line = lambda r: "| " + " | ".join(r) + " |"
    return "\n".join([line(head), "|" + " --- |" * t.n_cols] + [line(r) for r in g[h:]])


def to_markdown(doc, tables="auto", page_markers=False, base_level=1, include_title=True, relative_to=None, links=True) -> str:
    """Markdown with real heading depth; sections deeper than 6 are clamped to ######.

    links: write links and references to other sections as Markdown links (#heading-anchor).
    relative_to: folder the Markdown will be saved in, so that links to extracted images work.
    """
    out, page = [], 0
    if doc.title and include_title:
        out.append(f"**{_md(doc.title)}**")

    def mark(p):
        nonlocal page
        if page_markers and p != page:
            page = p
            out.append(f"<!-- page {p} -->")
    for s in doc.root.walk():
        if s.level:
            mark(s.page)
            out.append("#" * min(6, s.level + base_level - 1) + " " + _md(s.title))
        prev, depth0 = None, 0
        for b in s.blocks:
            mark(b.page)
            if b.kind == "paragraph":
                t = _linked(b, links)
                if re.match(r"^(#|\d+[.)] |[-+>] )", t):
                    t = re.sub(r"^(\d+)([.)])", r"\1\\\2", t) if t[0].isdigit() else "\\" + t
                out.append(t)
            elif b.kind == "list_item":
                num = re.match(r"^(\d+)[.)]$", b.marker)
                mk = b.marker if num else "-"
                lead = "" if num or b.marker == "-" else _md(b.marker) + " "
                if prev is None or prev.kind != "list_item":
                    depth0, last = b.depth, {}
                depth0 = min(depth0, b.depth)
                if num and b.depth in last and int(num[1]) != last[b.depth] + 1:
                    lead, mk = mk + " ", "-"         # Markdown would silently renumber 1, 2, 4 to 1, 2, 3
                last = {k: v for k, v in last.items() if k < b.depth}
                if num:
                    last[b.depth] = int(num[1])
                item = "    " * (b.depth - depth0) + mk + " " + lead + _linked(b, links)
                if prev is not None and prev.kind == "list_item" and out:
                    out[-1] += "\n" + item
                else:
                    out.append(item)
            elif b.kind == "table":
                if b.caption:
                    out.append(f"**{_md(b.caption)}**")
                out.append(table_markdown(b, tables, links))
            elif b.kind == "figure":
                cap = _md(b.caption or "Figure")
                alt = cap.replace("[", "\\[").replace("]", "\\]")
                path = os.path.relpath(b.path, relative_to) if b.path and relative_to else b.path
                out.append(f"![{alt}]({quote(path.replace(os.sep, '/'))})" if path else f"*[{alt}]*")
                if b.text:
                    out.append("Text in figure: " + _md("; ".join(b.text.split("\n"))))
            prev = b
    return "\n\n".join(out) + "\n"


def to_dict(doc, raw=False) -> dict:
    """JSON-ready tree. raw=True keeps the internal superscript markers instead of writing ^x."""
    txt = (lambda x: x.raw) if raw else (lambda x: x.text)

    def refs(x):
        return {"links": [{"text": txt(l), **({"section": l.section} if l.section else {"url": l.url}), "source": l.source} for l in x.links]} if x.links else {}

    def block(b):
        d = {"type": b.kind, "page": b.page, "bbox": [round(v, 1) for v in b.bbox] if b.bbox else None}
        if b.kind in ("paragraph", "list_item"):
            d["text"] = txt(b)
            if b.kind == "list_item":
                d.update(marker=b.marker, depth=b.depth)
            d.update(refs(b))
        elif b.kind == "table":
            d.update(caption=b.caption, pages=b.pages, regions=[{"page": p, "bbox": [round(v, 1) for v in bb]} for p, bb in b.regions], n_rows=b.n_rows, n_cols=b.n_cols, header_rows=b.header_rows, method=b.method,
                     cells=[{"row": c.row, "col": c.col, "rowspan": c.rowspan, "colspan": c.colspan, "text": txt(c), **refs(c)}
                            for c in sorted(b.cells, key=lambda c: (c.row, c.col))])
        else:
            d.update(caption=b.caption, text=b.text, path=b.path)
        return d

    def section(s):
        return {"id": s.id, "title": s.title, "level": s.level, "page": s.page, "bbox": [round(v, 1) for v in s.bbox] if s.bbox else None, "level_source": s.source,
                "confidence": s.confidence, "blocks": [block(b) for b in s.blocks],
                "children": [section(c) for c in s.children]}
    r = section(doc.root)
    return {"title": doc.title, "n_pages": doc.n_pages, "warnings": doc.warnings,
            "preamble": r["blocks"], "sections": r["children"]}
