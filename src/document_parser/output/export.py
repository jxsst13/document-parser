"""Machine-readable outputs: JSON, YAML, retrieval chunks and a line-numbered outline."""
from __future__ import annotations

import json
import re

from ..structure.links import set_anchors
from ..model import Cell, Document, Figure, Link, ListItem, Paragraph, Section, Table, plain
from .render import _md, table_markdown, to_dict, to_markdown


def to_json(doc, indent=2) -> str:
    return json.dumps(to_dict(doc), ensure_ascii=False, indent=indent)


def _yaml(v, ind, out, lead):
    pad = "  " * ind
    if isinstance(v, dict) and v:
        for n, (k, x) in enumerate(v.items()):
            head = (lead if n == 0 else pad) + f"{k}:"
            _yaml_value(x, ind, out, head)
    elif isinstance(v, list) and v:
        for x in v:
            if isinstance(x, dict) and x:
                _yaml(x, ind + 1, out, pad + "- ")
            else:
                out.append(f"{pad}- {_scalar(x)}")


def _yaml_value(x, ind, out, head):
    if isinstance(x, dict) and x:
        out.append(head)
        _yaml(x, ind + 1, out, "  " * (ind + 1))
    elif isinstance(x, list) and any(isinstance(q, (dict, list)) for q in x):
        out.append(head)
        _yaml(x, ind + 1, out, "")
    else:
        out.append(f"{head} {_scalar(x)}")


def _scalar(x):
    # JSON scalars and flow lists are valid YAML 1.2 once line separators are escaped
    return re.sub("[\x7f-\x9f\u2028\u2029\ufeff]", lambda m: f"\\u{ord(m.group()):04x}", json.dumps(x, ensure_ascii=False))


def to_yaml(doc) -> str:
    out = []
    _yaml(to_dict(doc), 0, out, "")
    return "\n".join(out) + "\n"


def from_dict(d) -> Document:
    """Rebuild a Document from to_dict()/JSON, so formats can be converted without re-parsing."""
    def refs(x):
        return [Link(l["text"], l.get("url", ""), l.get("section", ""), l.get("source", "link")) for l in x.get("links", ())]

    def block(b):
        bb, k = tuple(b.get("bbox") or ()), b["type"]
        raw = b.get("text") or ""
        if k == "paragraph":
            return Paragraph(b["page"], bb, raw, refs(b))
        if k == "list_item":
            return ListItem(b["page"], bb, raw, b["marker"], b["depth"], refs(b))
        if k == "figure":
            return Figure(b["page"], bb, b.get("caption"), b.get("text") or "", b.get("path"))
        t = Table(b["page"], bb, b["n_rows"], b["n_cols"],
                  [Cell(c["row"], c["col"], c["text"], c["rowspan"], c["colspan"], refs(c)) for c in b["cells"]],
                  b["header_rows"], b.get("caption"), b["pages"], b.get("method", "ruled"),
                  [(r["page"], tuple(r["bbox"])) for r in b.get("regions", ())])
        return t

    def section(s, parent):
        n = Section(s["title"], s["level"], s["page"], tuple(s.get("bbox") or ()), s.get("level_source", ""), s.get("confidence", 1.0), parent=parent, id=s.get("id", ""))
        n.blocks = [block(b) for b in s["blocks"]]
        n.children = [section(c, n) for c in s["children"]]
        return n
    root = Section("", 0, 1)
    root.blocks = [block(b) for b in d["preamble"]]
    root.children = [section(s, root) for s in d["sections"]]
    doc = Document(root, d["title"], d["n_pages"], d["warnings"])
    if any(not s.id for s in doc.walk()):            # written by an older version
        set_anchors(doc)
    return doc


def _block_md(b):
    if b.kind == "table":
        return (f"**{_md(b.caption)}**\n\n" if b.caption else "") + table_markdown(b, links=False)
    if b.kind == "list_item":
        return "  " * b.depth + (b.marker if re.match(r"^\d+[.)]$", b.marker) else "- " + (b.marker if b.marker != "-" else "")).rstrip() + " " + _md(b.raw)
    if b.kind == "figure":
        return f"[Figure: {_md(b.caption or 'no caption')}]" + (f" Text in figure: {_md('; '.join(b.text.split(chr(10))))}" if b.text else "")
    return _md(b.raw)


def _table_parts(t, limit):
    """A long table as several smaller ones, each with the header rows."""
    text = _block_md(t)
    if len(text) <= limit or t.n_rows <= t.header_rows + 1:
        return [text]
    per = max(1, int((t.n_rows - t.header_rows) * limit / len(text)))
    out, at = [], t.header_rows
    while at < t.n_rows:
        end = min(t.n_rows, at + per)
        cells = [c for c in t.cells if c.row < t.header_rows]
        for c in t.cells:
            a, b = max(c.row, at), min(c.row + c.rowspan, end)
            if c.row >= t.header_rows and a < b:           # a merged cell is repeated in each part it reaches
                cells.append(Cell(a - at + t.header_rows, c.col, c.raw, b - a, c.colspan))
        part = Table(t.page, (), t.header_rows + end - at, t.n_cols, cells, t.header_rows,
                     f"{t.caption or 'Table'} (rows {at - t.header_rows + 1}-{end - t.header_rows} of {t.n_rows - t.header_rows})")
        out.append(_block_md(part))
        at = end
    return out


def to_chunks(doc, max_chars=4000) -> list:
    """Section-aligned pieces for search or RAG. Each knows its breadcrumb path and pages.

    refs lists what the piece links to: {"text", "section_id", "path"} for a section of this
    document (section_id is that of the pieces it consists of) or {"text", "url"}.
    """
    out = []
    byid = {s.id: s for s in doc.walk() if s.id}

    def refs(held):
        got = {}
        for l in held:
            if l.section in byid:
                got.setdefault((l.text, l.section), {"text": l.text, "section_id": l.section, "path": byid[l.section].path})
            elif l.url:
                got.setdefault((l.text, l.url), {"text": l.text, "url": l.url})
        return list(got.values())
    for sec in doc.root.walk():
        buf, size, pages, kinds, held = [], 0, set(), set(), []
        first = [len(out)]

        def flush():
            nonlocal size
            if buf:
                path, text = sec.path, "\n\n".join(buf)
                bare = plain(re.sub(r"</?sup>|\\", "", text))
                out.append({"id": len(out), "section_id": sec.id, "path": path, "title": sec.title or doc.title or "", "level": sec.level,
                            "page_start": min(pages), "page_end": max(pages), "types": sorted(kinds),
                            "part": len(out) - first[0] + 1, "text": text,
                            "refs": refs(l for l in held if re.sub(r"[\^\\]", "", l.text) in bare)})
                buf.clear(); pages.clear(); kinds.clear(); held.clear()
                size = 0
        for b in sec.blocks:
            parts = _table_parts(b, max_chars) if b.kind == "table" else _split(_block_md(b), max_chars)
            for p in parts:
                if size and size + len(p) > max_chars:
                    flush()
                buf.append(p)
                size += len(p)
                pages.update(b.pages if b.kind == "table" and b.pages else [b.page])
                kinds.add(b.kind)
                held += [l for x in (b.cells if b.kind == "table" else [b] if b.kind != "figure" else ()) for l in x.links]
        flush()
        if sec.level and not sec.blocks and not sec.children:      # the heading is all there is: "5.1 Age over 18"
            buf.append(_md(sec.title))
            pages.add(sec.page)
            kinds.add("heading")
            flush()
    return out


def _split(s, limit):
    if len(s) <= limit:
        return [s]
    out, cur = [], ""
    for sent in re.split(r"(?<=[.!?;])\s+", s):
        while len(sent) > limit:
            if cur:
                out.append(cur)
                cur = ""
            cut = sent.rfind(" ", 0, limit)
            cut = cut if cut > limit // 2 else limit
            out.append(sent[:cut])
            sent = sent[cut:].lstrip()
        if cur and len(cur) + len(sent) + 1 > limit:
            out.append(cur)
            cur = sent
        else:
            cur = f"{cur} {sent}".strip()
    if cur:
        out.append(cur)
    return out


def to_jsonl(doc, max_chars=4000) -> str:
    return "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in to_chunks(doc, max_chars))


def to_outline(doc, markdown=None) -> str:
    """Contents list with Markdown line ranges and pages, so an agent can open just the part it needs."""
    lines = (markdown if markdown is not None else to_markdown(doc)).split("\n")
    heads = [i for i, l in enumerate(lines, 1) if re.match(r"^#{1,6} ", l)]
    secs = list(doc.walk())
    if len(heads) != len(secs):
        raise ValueError("this Markdown was not produced from this document")
    out = [f"# Outline: {doc.title or 'untitled'}", ""]
    for n, (i, s) in enumerate(zip(heads, secs)):
        end = next((heads[m] - 1 for m in range(n + 1, len(secs)) if secs[m].level <= s.level), len(lines))
        t = sum(1 for q in s.blocks if q.kind == "table")
        out.append("  " * (s.level - 1) + f"- {_md(s.title)} (lines {i}-{end}, page {s.page}" + (f", {t} table{'s' * (t > 1)}" if t else "") + ")")
    return "\n".join(out) + "\n"
