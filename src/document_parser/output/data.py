"""Document to plain dicts, JSON and YAML, and back."""
from __future__ import annotations

import json
import re

from ..model import Cell, Document, Figure, Link, ListItem, Paragraph, Section, Table
from ..structure.links import clean_url, set_anchors


def to_json(doc, indent=2) -> str:
    return json.dumps(to_dict(doc), ensure_ascii=False, indent=indent)


def to_yaml(doc) -> str:
    return "\n".join(_yaml_lines(to_dict(doc), "")) + "\n"


def to_dict(doc, raw=False) -> dict:
    """JSON-ready tree. raw=True keeps the internal superscript markers instead of writing ^x."""
    root = _section_to_dict(doc.root, "raw" if raw else "text")
    return {"title": doc.title, "n_pages": doc.n_pages, "warnings": doc.warnings,
            "preamble": root["blocks"], "sections": root["children"]}


def _section_to_dict(section, text):
    """text: the attribute that holds the text of a block, "text" or "raw"."""
    return {"id": section.id, "title": section.title, "level": section.level, "page": section.page,
            "bbox": _box(section.bbox), "level_source": section.source, "confidence": section.confidence,
            "blocks": [_block_to_dict(b, text) for b in section.blocks],
            "children": [_section_to_dict(s, text) for s in section.children]}


def _block_to_dict(block, text):
    d = {"type": block.kind, "page": block.page, "bbox": _box(block.bbox)}
    if block.kind == "table":
        cells = [{"row": c.row, "col": c.col, "rowspan": c.rowspan, "colspan": c.colspan, "text": getattr(c, text), **_links(c, text)}
                 for c in sorted(block.cells, key=lambda c: (c.row, c.col))]
        d.update(caption=block.caption, pages=block.pages, regions=[{"page": page, "bbox": _box(box)} for page, box in block.regions],
                 n_rows=block.n_rows, n_cols=block.n_cols, header_rows=block.header_rows, method=block.method, cells=cells)
    elif block.kind == "figure":
        d.update(caption=block.caption, text=block.text, path=block.path)
    else:
        d["text"] = getattr(block, text)
        if block.kind == "list_item":
            d.update(marker=block.marker, depth=block.depth)
        d.update(_links(block, text))
    return d


def _links(holder, text):
    if not holder.links:
        return {}
    return {"links": [{"text": getattr(link, text), **({"section": link.section} if link.section else {"url": link.url}),
                       "source": link.source} for link in holder.links]}


def _box(box):
    return [round(v, 1) for v in box] if box else None


# ---- and back -----------------------------------------------------------------------------

def from_dict(d) -> Document:
    """Rebuild a Document from to_dict()/JSON, so formats can be converted without re-parsing."""
    root = Section("", 0, 1)
    root.blocks = [_block_from_dict(b) for b in d["preamble"]]
    root.children = [_section_from_dict(s, root) for s in d["sections"]]
    doc = Document(root, d["title"], d["n_pages"], d["warnings"])
    if any(not section.id for section in doc.walk()):                          # written by an older version
        set_anchors(doc)
    return doc


def _section_from_dict(d, parent):
    section = Section(d["title"], d["level"], d["page"], tuple(d.get("bbox") or ()), d.get("level_source", ""),
                      d.get("confidence", 1.0), parent=parent, id=d.get("id", ""))
    section.blocks = [_block_from_dict(b) for b in d["blocks"]]
    section.children = [_section_from_dict(s, section) for s in d["children"]]
    return section


def _block_from_dict(d):
    kind, page, box, text = d["type"], d["page"], tuple(d.get("bbox") or ()), d.get("text") or ""
    if kind == "paragraph":
        return Paragraph(page, box, text, _links_from_dict(d))
    if kind == "list_item":
        return ListItem(page, box, text, d["marker"], d["depth"], _links_from_dict(d))
    if kind == "figure":
        return Figure(page, box, d.get("caption"), text, d.get("path"))
    cells = [Cell(c["row"], c["col"], c["text"], c["rowspan"], c["colspan"], _links_from_dict(c)) for c in d["cells"]]
    if any(not (0 <= c.row < d["n_rows"] and 0 <= c.col < d["n_cols"]) for c in cells):
        raise ValueError("a cell lies outside its table")
    regions = [(r["page"], tuple(r["bbox"])) for r in d.get("regions", ())]
    return Table(page, box, d["n_rows"], d["n_cols"], cells, d["header_rows"], d.get("caption"), d["pages"], d.get("method", "ruled"), regions)


def _links_from_dict(d):
    return [Link(link["text"], clean_url(link.get("url", "")), link.get("section", ""), link.get("source", "link")) for link in d.get("links", ())]


# ---- YAML -----------------------------------------------------------------------------------
# Enough of it for the dicts above, so that no YAML package is needed.

def _yaml_lines(value, indent, first_indent=None):
    """Lines of a dict or list. first_indent: what stands before the first key of a dict in a list ("- ")."""
    lines = []
    if isinstance(value, dict):
        lead = indent if first_indent is None else first_indent
        for key, inner in value.items():
            holds_blocks = isinstance(inner, dict) and inner or isinstance(inner, list) and any(isinstance(x, (dict, list)) for x in inner)
            if holds_blocks:
                lines.append(f"{lead}{key}:")
                lines += _yaml_lines(inner, indent + "  ")
            else:
                lines.append(f"{lead}{key}: {_yaml_scalar(inner)}")
            lead = indent
    else:
        for inner in value:
            if isinstance(inner, dict) and inner:
                lines += _yaml_lines(inner, indent + "  ", indent + "- ")
            else:
                lines.append(f"{indent}- {_yaml_scalar(inner)}")
    return lines


def _yaml_scalar(value):
    # JSON scalars and flow lists are valid YAML 1.2 once line separators are escaped
    return re.sub("[\x7f-\x9f\u2028\u2029\ufeff]", lambda m: f"\\u{ord(m[0]):04x}", json.dumps(value, ensure_ascii=False))
