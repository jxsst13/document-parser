"""Check real PDFs: speed, memory, text kept, and headings against an independent reference.

usage: audit.py [--blind] FILE.pdf ...

Text: words from poppler's pdftotext versus words in our output (page furniture excluded).
Headings: the PDF's own bookmarks are the reference; `--blind` hides bookmarks, tags and the
printed contents page from the parser so that only layout inference is measured.
"""
import json
import os
import re
import resource
import subprocess
import sys
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from reference import compare, headings_in_bookmarks, hide_bookmarks_and_tags, without_single_root

import document_parser.readers.pdf as pdf_reader
from document_parser import parse


def words_of(text):
    text = re.sub(r"<sup>|</sup>|\\(?=[*<])", "", text)
    return Counter(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).lower().replace("\u00ad", "")))


def hide_contents_page():
    """The page is still taken out of the text, but nothing is learnt from it."""
    read_toc = pdf_reader.read_toc

    def read_and_forget(pages):
        read_toc(pages)
        return []
    pdf_reader.read_toc = read_and_forget


def audit(path, blind):
    marks = headings_in_bookmarks(path)
    if blind:
        hide_bookmarks_and_tags()
        hide_contents_page()
    started = time.perf_counter()
    document = parse(path)
    seconds = time.perf_counter() - started
    result = {
        "file": os.path.basename(path), "pages": document.n_pages, "sec": round(seconds, 1),
        "mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
        "heads": sum(1 for _ in document.walk()), "tables": len(document.tables), "figs": len(document.figures),
    }
    if marks:
        marks = without_single_root(marks) if len(marks) > 3 else marks
        n_found, _, n_parent = compare(marks, document)
        result.update(marks=len(marks), found=round(n_found / len(marks), 2), parent=round(n_parent / max(1, n_found), 2))
    if not blind:
        printed = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True).stdout
        reference = words_of(printed)
        ours = words_of(document.to_markdown() + " " + " ".join(figure.text for figure in document.figures))
        missing = reference - ours
        result["kept"] = round(1 - sum(missing.values()) / max(1, sum(reference.values())), 3)
        # words lost beyond what repeats on every page or in the contents list
        result["lost_unique"] = sum(1 for word in missing if len(word) > 3 and word.isalpha() and not ours[word])
    result["warn"] = len(document.warnings)
    return json.dumps(result)


def audit_in_new_process(path, blind):
    """Memory can only be measured for a whole process."""
    done = subprocess.run([sys.executable, __file__, path] + ["--blind"] * blind, capture_output=True, text=True)
    return done.stdout.strip() or f"{path} {done.stderr[-600:]}"


if __name__ == "__main__":
    blind = "--blind" in sys.argv
    files = [argument for argument in sys.argv[1:] if argument != "--blind"]
    if not files or not all(name.lower().endswith(".pdf") for name in files):
        sys.exit("usage: audit.py [--blind] file.pdf ...")
    if len(files) == 1:
        print(audit(files[0], blind))
    else:
        with ThreadPoolExecutor(4) as pool:
            for line in pool.map(lambda name: audit_in_new_process(name, blind), files):
                print(line, flush=True)
