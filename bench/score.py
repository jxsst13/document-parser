"""Score parsed output against the generated ground truth of make_corpus.py.

usage: score.py FOLDER
"""
import difflib
import json
import pathlib
import re
import resource
import sys
import time

from document_parser import parse


def norm(text):
    return re.sub(r"\W+", "", text.lower())


def n_in_same_order(a, b):
    return sum(match.size for match in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())


def score_tables(tables, truth):
    """(tables without any error, cells that are right, all cells). A merged cell counts in every place it covers."""
    n_perfect = n_right = n_cells = 0
    for expected in truth:
        grid = expected["grid"]
        size = len(grid) * len(grid[0])
        n_cells += size
        found = next((t for t in tables if t.caption and norm(t.caption) == norm(expected["caption"])), None)
        if found is None or found.n_cols != len(grid[0]):
            continue
        same = sum(1 for row, other in zip(grid, found.grid) for a, b in zip(row, other) if norm(a) == norm(b))
        n_right += same
        n_perfect += same == size and found.n_rows == len(grid)
    return n_perfect, n_right, n_cells


def score(path, truth):
    started = time.perf_counter()
    document = parse(path)
    seconds = time.perf_counter() - started
    ours = [(section.level, norm(section.title)) for section in document.walk()]
    expected = [(level, norm(title)) for level, title in truth["headings"]]
    n_found = n_in_same_order([title for _, title in ours], [title for _, title in expected])
    n_level = n_in_same_order(ours, expected)
    n_perfect, n_right, n_cells = score_tables(document.tables, truth["tables"])
    texts = {norm(block.text) for section in document.root.walk() for block in section.blocks if block.kind in ("paragraph", "list_item")}
    n_paragraphs = sum(1 for text in truth["paras"] if norm(text) in texts)
    return {"pages": document.n_pages, "sec": round(seconds, 2), "found": f"{n_found}/{len(expected)}", "extra": len(ours) - n_found,
            "level_ok": f"{n_level}/{len(expected)}", "tables": f"{n_perfect}/{len(truth['tables'])}", "n_tables": len(document.tables),
            "cells": f"{n_right}/{n_cells}", "paras": f"{n_paragraphs}/{len(truth['paras'])}", "title": document.title == truth.get("title")}


if __name__ == "__main__":
    for file in sorted(pathlib.Path(sys.argv[1]).glob("*.truth.json")):
        path = file.with_name(file.name.replace(".truth.json", ".pdf"))
        print(f"{path.stem:12}", score(path, json.loads(file.read_text())))
    print("peak MB", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
