"""What is printed on every page and is not part of the text: headers, footers and line numbers."""
from __future__ import annotations

import re
from collections import defaultdict
from typing import NamedTuple

from .lines import rows_of

# Document codes such as 2017N327125_01 change from version to version and carry no dose.
DOCUMENT_CODE = re.compile(r"(?=\S*[A-Za-z_])(?=\S*\d\S*\d\S*\d\S*\d)\S{8,}")
PAGE_NUMBER = re.compile(r"(page)?0(of0)?|0")             # as `_pattern` writes it


# ---- running headers and footers ------------------------------------------------

def strip_furniture(pages, tables) -> int:
    """Remove repeating page headers/footers in place; returns how many words went.

    tables: for each page the boxes of its drawn grids. A line is furniture if the same text sits
    at the same height on many pages and nothing but furniture lies between it and the page edge.
    Numbers in it must be the same everywhere or advance with the page: "Page 7 of 90" is
    furniture, "Cohort 2: 20 mg" is not. A table's repeated header row also looks like that, so
    rows inside a drawn grid only count when the whole grid repeats.
    """
    if len(pages) < 2:
        return 0
    repeats = _Repeats(pages)
    n_removed = 0
    for page, rows, boxes in zip(pages, repeats.rows, tables):
        remove = set()
        for at_top in (True, False):
            remove |= _furniture_at_edge(page, rows if at_top else rows[::-1], boxes, at_top, repeats)
        if remove:
            n_removed += len(remove)
            page.words = [w for w in page.words if id(w) not in remove]
    return n_removed


class _Row(NamedTuple):
    words: list
    base: float
    pattern: str            # its text with all numbers replaced by 0
    numbers: tuple


class _Repeats:
    """Which rows come back at the same height on other pages."""

    def __init__(self, pages):
        n = self.n_pages = len(pages)
        self.margins = (.22, .8) if n > 3 else (.1, .9)           # little evidence in a short file: only the very edge
        self.pages_needed = max(2, min(3, n)) if n < 12 else max(3, min(12, int(.06 * n)))
        self.rows = [[_read(words) for words in rows_of(p.words)] for p in pages]
        self.seen = defaultdict(dict)            # (pattern, at top, height) -> {page: the numbers in such rows}
        for page, rows in zip(pages, self.rows):
            for row in rows:
                at_top = self.in_margin(page, row, True)
                if at_top or self.in_margin(page, row, False):
                    pattern, _, height = self._key(page, row, at_top)
                    for nearby in (height - 1, height, height + 1):
                        self.seen[pattern, at_top, nearby].setdefault(page.index, set()).add(row.numbers)

    def in_margin(self, page, row, at_top):
        top, bottom = self.margins
        return row.base < top * page.height if at_top else row.base > bottom * page.height

    def _key(self, page, row, at_top):
        from_edge = row.base if at_top else page.height - row.base
        return row.pattern, at_top, round(from_edge / 4)

    def repeats(self, page, row, at_top):
        on_pages = self.seen.get(self._key(page, row, at_top), {})
        if len(on_pages) >= self.pages_needed and row.numbers:
            def same_or_advancing(numbers, other_page):
                return len(numbers) == len(row.numbers) and all(
                    theirs in (mine, mine + other_page - page.index) for theirs, mine in zip(numbers, row.numbers))
            on_pages = [p for p, rows in on_pages.items() if any(same_or_advancing(numbers, p) for numbers in rows)]
        if len(on_pages) < self.pages_needed:
            return False
        # a table running over a few pages repeats densely but locally
        first, last = max(0, page.index - 12), min(self.n_pages, page.index + 13)
        n_near = sum(1 for p in range(first, last) if p in on_pages)
        return n_near >= .3 * (last - first) or len(on_pages) >= .5 * self.n_pages


def _read(words):
    pattern = re.sub(r"\d+", "#", "".join(w.text for w in words).lower())
    pattern = re.sub(r"\b[ivxl]+\b", "#", pattern)
    pattern = re.sub(r"\W+", "", pattern.replace("#", "0"))
    numbers = re.findall(r"\d{1,9}", " ".join(DOCUMENT_CODE.sub("", w.text) for w in words))
    return _Row(words, words[0].base, pattern, tuple(map(int, numbers)))


def _furniture_at_edge(page, rows, boxes, at_top, repeats):
    """Ids of the words of the header (or footer) of a page. rows: from the edge of the page inwards."""
    remove, repeated_tables = set(), set()
    for k, row in enumerate(rows):
        if not repeats.in_margin(page, row, at_top):
            break
        at_very_edge = row.base < .1 * page.height if at_top else row.base > .9 * page.height
        is_page_number = at_very_edge and len(row.words) <= 5 and PAGE_NUMBER.fullmatch(row.pattern)
        if not is_page_number and not repeats.repeats(page, row, at_top):
            # one odd line (a date, a section name) between furniture lines is still furniture
            if not (at_very_edge and k + 1 < len(rows) and repeats.repeats(page, rows[k + 1], at_top)):
                break
        x = row.words[0].x0
        table = next((n for n, (x0, y0, x1, y1) in enumerate(boxes) if x0 - 2 < x < x1 + 2 and y0 - 2 < row.base < y1 + 2), None)
        if table is not None and table not in repeated_tables:
            _, y0, _, y1 = boxes[table]

            def is_furniture(other):
                only_a_number = len(other.pattern) < 4 and re.fullmatch(r"\D*0?\D*", other.pattern)
                return only_a_number or repeats.repeats(page, other, at_top)
            if not all(is_furniture(other) for other in rows if y0 - 2 < other.base < y1 + 2):
                break
            repeated_tables.add(table)
        remove.update(map(id, row.words))
    return remove


# ---- line numbers ----------------------------------------------------------------

class _NumberColumn(NamedTuple):
    """Numbers above each other at the edge of a page."""
    words: list
    on_left: bool
    step: int               # 1, or 5 where every fifth line is numbered
    rows_beside: int        # rows of text along the column

    def edge(self, word):
        """The side on which the numbers line up."""
        return word.x1 if self.on_left else word.x0


def strip_line_numbers(pages) -> int:
    """Remove the 1, 2, 3 ... that some documents print beside every line."""
    found = {}
    for page in pages:
        column = _number_column(page, True) or _number_column(page, False)
        if column:
            found[page.index] = column
    if not found or len(found) < 2 and len(pages) > 2:
        return 0
    n_lines = sum(len(c.words) * c.step for c in found.values())
    if n_lines < (25 if len(found) == 1 else 12) * len(found):
        return 0                                 # short numbered lists or table keys
    if n_lines < .6 * sum(c.rows_beside for c in found.values()):
        return 0                                 # a number at the first line of each entry only: a list, such as references

    n_removed, last = 0, None
    for page in pages:
        column = found.get(page.index)
        if column:
            numbers = column.words
        elif last:                               # a page with a few lines only: the count goes on where it stopped
            numbers = _continue_count(page, last)
        else:
            numbers = []
        if numbers:
            last = (column or last)._replace(words=numbers)
            remove = set(map(id, numbers))
            page.words = [w for w in page.words if id(w) not in remove]
            n_removed += len(numbers)
    return n_removed


def _number_column(page, on_left):
    """The line numbers on one side of a page, if it has any."""
    by_edge = defaultdict(list)
    for w in page.words:
        if w.text.isdigit() and len(w.text) <= 5:
            by_edge[round((w.x1 if on_left else w.x0) / 4)].append(w)
    if not by_edge:
        return None
    fullest = max(by_edge, key=lambda k: len(by_edge[k]))
    words = sorted((w for k in (fullest, fullest + 1, fullest - 1) for w in by_edge.get(k, ())), key=lambda w: w.base)
    if len(words) < 8:
        return None
    steps = [int(b.text) - int(a.text) for a, b in zip(words, words[1:])]
    n_rising = sum(1 for s in steps if s in (1, 5))
    if n_rising < .9 * len(steps):
        return None
    ids = set(map(id, words))
    text = [w for w in page.words if id(w) not in ids]
    if on_left:
        n_beyond = sum(1 for w in text if w.x0 > max(n.x1 for n in words))
    else:
        n_beyond = sum(1 for w in text if w.x1 < min(n.x0 for n in words))
    if n_beyond < .97 * len(text):
        return None                              # there is text on both sides of it
    top, bottom = words[0].base - 3, words[-1].base + 3
    rows_beside = len(rows_of([w for w in text if top < w.base < bottom and not w.sup]))
    return _NumberColumn(words, on_left, 5 if steps.count(5) > n_rising / 2 else 1, rows_beside)


def _continue_count(page, last):
    """The numbers on this page that carry on from the last page, at the same place."""
    at, number = last.edge(last.words[-1]), int(last.words[-1].text)
    numbers = []
    for w in sorted(page.words, key=lambda w: w.base):
        if w.text == str(number + last.step) and abs(last.edge(w) - at) < 6:
            number += last.step
            numbers.append(w)
    return numbers
