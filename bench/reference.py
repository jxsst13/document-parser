"""Shared by the scripts here: the bookmarks of a PDF as a reference for its headings."""
import pypdfium2

import document_parser.readers.pdf as pdf_reader
from document_parser.readers.pdf_extract import Extractor, bookmarks
from document_parser.structure.titles import CAPTION, norm, strip_number


def headings_in_bookmarks(path):
    """[(level from 1, title, page index or None)], without captions of tables and figures."""
    pdf = pypdfium2.PdfDocument(path)
    marks = [mark for mark in bookmarks(pdf) if not CAPTION.match(mark[1])]
    pdf.close()
    return marks


def without_single_root(marks):
    """A lone top entry is the title of the document: drop it and move the others up."""
    if sum(1 for level, _, _ in marks if level == 1) == 1:
        return [(level - 1, title, page) for level, title, page in marks if level > 1]
    return marks


def hide_bookmarks_and_tags():
    """Keep the parser from seeing what we compare it with."""
    pdf_reader.bookmarks = lambda pdf: []
    Extractor._roles = lambda self, raw_page, page: None


def without_number(title):
    return norm(strip_number(title))


def compare(marks, document, key=without_number):
    """Look for every bookmark among the sections; key: what makes two titles the same.

    Returns how many were found, and how many of those at the right level and in the right parent section.
    """
    sections = {}
    for section in document.walk():
        sections.setdefault(key(section.title), []).append(section)
    n_found = n_level = n_parent = 0
    around = []                                  # bookmarks that enclose the current one
    for level, title, _ in marks:
        while around and around[-1][0] >= level:
            around.pop()
        parent = key(around[-1][1]) if around else ""
        around.append((level, title))
        same_title = sections.get(key(title), [])
        n_found += bool(same_title)
        n_level += any(s.level == len(around) for s in same_title)
        n_parent += any((key(s.parent.title) if s.parent.level else "") == parent for s in same_title)
    return n_found, n_level, n_parent
