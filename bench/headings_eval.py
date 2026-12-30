"""Heading accuracy with and without number prefixes, on the same real documents.

usage: headings_eval.py FILE.pdf ...

Reference: the bookmarks of each PDF (entries whose text exists on a page, captions excluded).
Bookmarks, contents pages and accessibility tags are hidden from the parser in both runs.
"with":    pages as published.
"without": every section number in front of a heading is erased before parsing, so only
           typography and nesting are left to infer the hierarchy.
"without+contents": the same, but the printed contents page stays, minus its numbers. This is
           what a real unnumbered document with a contents page looks like.
Scores: found = reference headings recovered; extra = headings we report that are not in the
reference (many are real sub-headings the bookmarks omit); level = found headings with the
right depth after aligning top levels; parent = filed under the right parent section.
"""
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pypdfium2

import document_parser.readers.pdf as pdf_reader
from document_parser import parse
from document_parser.readers.pdf_extract import Extractor
from document_parser.structure import contents
from document_parser.structure.lines import rows_of
from document_parser.structure.titles import norm, number_depth, strip_number
from reference import compare, headings_in_bookmarks, hide_bookmarks_and_tags, without_number, without_single_root

MODES = {"with": "section numbers", "without": "section numbers",
         "without+contents": "section numbers, contents page kept, its numbers erased too"}
LABEL = re.compile(r"^\s*(?:(?:section|appendix|annex|chapter|attachment)\s+)?"
                   r"(?:[IVXL]+|[A-Z]|\d+)(?:[-.](?:[A-Z]|\d+))*[.:)]?(?:\s+|$)", re.I)


def key(title):
    """Bookmarks may leave out "II." or write "II-A" for "A."."""
    unlabelled = norm(LABEL.sub("", title, count=1))
    return unlabelled if len(unlabelled) > 2 else norm(title)


def printed_marks(path, marks):
    """Entries of the bookmarks that are printed on their page; "protocol-v2.pdf" is not a heading."""
    pdf = pypdfium2.PdfDocument(path)
    extractor, text_of_page = Extractor(pdf), {}

    def is_printed(title, page):
        if page is None:
            return False
        for index in (page, page + 1):
            if index < len(pdf) and index not in text_of_page:
                text_of_page[index] = norm("".join(word.text for word in extractor.page(index).words))
            if without_number(title)[:60] in text_of_page.get(index, ""):
                return True
        return False
    printed = [mark for mark in marks if len(without_number(mark[1])) > 2 and is_printed(mark[1], mark[2])]
    pdf.close()
    return printed


def change_contents_page(keep, erase_numbers):
    read_toc = pdf_reader.read_toc

    def changed(pages):
        entries = read_toc(pages)
        if not keep:
            return []
        if erase_numbers:
            for entry in entries:
                entry.title = strip_number(entry.title)
            contents._set_levels(entries)
        return entries
    pdf_reader.read_toc = changed


def erase_numbers_of_headings(titles):
    """Take the number in front of each of these headings off the page before it is parsed."""
    read_page = Extractor.page

    def is_heading(row):
        rest = norm(" ".join(word.text for word in row[1:]))[:25]
        return re.fullmatch(r"(\d+|[A-Z])(\.\d+)*\.?", row[0].text) and any(title.startswith(rest) for title in titles)

    def changed(self, index):
        page = read_page(self, index)
        erased = set()
        for row in rows_of(page.words):
            if len(row) > 1 and is_heading(row):
                erased.add(id(row[0]))
                row[1].x0 = row[0].x0            # the title moves to where its number stood
        page.words = [word for word in page.words if id(word) not in erased]
        return page
    Extractor.page = changed


def evaluate(path, mode):
    marks = printed_marks(path, headings_in_bookmarks(path))
    if len(marks) < 8:
        return None
    marks = without_single_root(marks)
    erase_numbers = mode.startswith("without")
    hide_bookmarks_and_tags()
    change_contents_page(keep=mode.endswith("contents"), erase_numbers=erase_numbers)
    if erase_numbers:
        erase_numbers_of_headings({key(title) for _, title, _ in marks})
    document = parse(path)
    n_found, n_level, n_parent = compare(marks, document, key)
    return {"file": os.path.basename(path), "ref": len(marks),
            "numbered": round(sum(1 for mark in marks if number_depth(mark[1])) / len(marks), 2),
            "found": round(n_found / len(marks), 3), "extra": sum(1 for _ in document.walk()) - n_found,
            "level": round(n_level / max(1, n_found), 3), "parent": round(n_parent / max(1, n_found), 3),
            "counts": [n_found, n_level, n_parent]}


def evaluate_in_new_process(path, mode):
    """The parser is changed for each mode, so every run gets a fresh one."""
    done = subprocess.run([sys.executable, __file__, "one", path, mode], capture_output=True, text=True)
    return json.loads(done.stdout) if done.returncode == 0 else {"file": path, "error": done.stderr[-300:]}


def main(files):
    for mode, explanation in MODES.items():
        with ThreadPoolExecutor(4) as pool:
            results = [r for r in pool.map(lambda path: evaluate_in_new_process(path, mode), files) if r]
        print("==", mode.split("+")[0], explanation)
        for result in results:
            print({name: value for name, value in result.items() if name != "counts"})
        results = [r for r in results if "counts" in r]
        if not results:
            continue
        n_marks = sum(r["ref"] for r in results)
        n_found, n_level, n_parent = map(sum, zip(*(r["counts"] for r in results)))
        print(f"TOTAL {len(results)} files, {n_marks} headings: found {n_found / n_marks:.1%}, "
              f"level {n_level / max(1, n_found):.1%}, parent {n_parent / max(1, n_found):.1%}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["one"]:
        print(json.dumps(evaluate(*sys.argv[2:4])))
    elif sys.argv[1:]:
        main(sys.argv[1:])
    else:
        sys.exit("usage: headings_eval.py FILE.pdf ...")
