"""Structure-aware PDF and Word parsing without ML models."""
from __future__ import annotations

import os

from .output.export import from_dict, to_chunks, to_json, to_jsonl, to_outline, to_yaml
from .model import Cell, Document, Figure, Link, ListItem, Paragraph, Section, Table
from .pool import ParseError, parse_many

__version__ = "0.1.0"
__all__ = ["parse", "parse_many", "ParseError", "Document", "Section", "Paragraph", "ListItem", "Link", "Table", "Cell", "Figure",
           "to_json", "to_yaml", "to_jsonl", "to_chunks", "to_outline", "from_dict"]


def parse(source, **options) -> Document:
    """Parse a .pdf or .docx given as a path or bytes.

    PDF options: password, images ("ignore" | "reference" | "extract"), image_dir,
    image_dpi, keep_headers, pages (iterable of 1-based page numbers).
    Word options: images, image_dir.

    Safe to call from several threads, but PDFs are then parsed one after the other because PDFium
    is not thread-safe, and nothing limits how long a hostile file may take. Use parse_many() to parse in parallel and to contain broken files.
    """
    if isinstance(source, (bytes, bytearray)):
        head = bytes(source[:1024])
    else:
        with open(source, "rb") as f:
            head = f.read(1024)
    if head[:4] == b"PK\x03\x04":
        from .readers.word import parse_docx
        return parse_docx(source, **options)
    if b"%PDF-" in head:
        from .readers.pdf import parse_pdf
        return parse_pdf(source, **options)
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ValueError("Old binary .doc files (and password-protected Office files) are not supported; "
                         "save as .docx first, e.g. `soffice --headless --convert-to docx file.doc`.")
    name = os.fspath(source) if not isinstance(source, (bytes, bytearray)) else "input"
    raise ValueError(f"{name}: not a PDF or .docx file")
