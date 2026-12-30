"""What is printed on every page and is not part of the text: headers, footers and line numbers."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import NamedTuple

from .lines import rows_of
from .tables.cells import split_row

# Document codes such as 2017N327125_01 change from version to version and carry no dose.
DOCUMENT_CODE = re.compile(r"(?=\S*[A-Za-z_])(?=\S*\d\S*\d\S*\d\S*\d)\S{8,}")
MAX_CODE = 100              # characters; a longer "word" is no code, and searching it takes long
# As `_read` writes a row:
PAGE_NUMBER = re.compile(r"(page)?0(of0)?|0")
SAYS_PAGE = re.compile(r"page0|0of0")
# "Visit 2", "Dose level 3": such numbers advance from page to page where each page has its own heading
COUNTED_THING = re.compile(r"\b(visit|part|table|figure|fig|cohort|section|chapter|appendix|annex|arm|group|day|week|month|cycle|step|"
                           r"period|phase|study|question|item|case|example|amendment|level|site|schedule|form|exhibit|session|module|unit|"
                           r"stage|option|scenario|experiment|trial|patient|subject|participant)s?[\s.:#]*(\d+)", re.I)
# What is found beside a number of the text, but not beside a page number: "<5%", "(12)", "150."
OF_TEXT = re.compile(r"[<>≤≥±=%()\[\]$€£+]|[.,;:]$")


# ---- running headers and footers ------------------------------------------------

def strip_furniture(pages, tables) -> int:
    """Remove repeating page headers/footers in place; returns how many words went.

    tables: for each page the boxes of its drawn grids. A line is furniture if the same text sits
    at the same height on many pages and nothing but furniture lies between it and the page edge.
    Numbers in it must be the same everywhere or advance with the page: "Page 7 of 90" is
    furniture, "Cohort 2: 20 mg" and a heading "Visit 2" are not. A table's repeated header row also
    looks like that, so rows inside a drawn grid only count when the whole grid repeats.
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
    text: str
    pattern: str            # the text with all numbers replaced by 0, without spaces and signs
    numbers: tuple

    @property
    def size(self):
        return max(w.style.size for w in self.words)

    @property
    def bold(self):
        return all(w.style.bold for w in self.words)


class _Repeats:
    """Which rows come back at the same height on other pages."""

    def __init__(self, pages):
        n = self.n_pages = len(pages)
        self.margins = (.22, .8) if n > 3 else (.1, .9)           # little evidence in a short file: only the very edge
        self.pages_needed = max(2, min(3, n)) if n < 12 else max(3, min(12, int(.06 * n)))
        self.rows = [[_read(words) for words in rows_of(p.words)] for p in pages]
        styles = Counter()
        for page in pages:
            for w in page.words:
                styles[w.style.size, w.style.bold] += len(w.text)
        (self.body_size, self.body_bold), _ = styles.most_common(1)[0] if styles else ((0, False), 0)
        self.seen = defaultdict(dict)            # (pattern, at top, height) -> {page: the numbers in such rows}
        for page, rows in zip(pages, self.rows):
            for row in rows:
                at_top = self.in_margin(page, row, True)
                if at_top or self.in_margin(page, row, False):
                    pattern, _, height = self._key(page, row, at_top)
                    for nearby in (height - 1, height, height + 1):
                        self.seen[pattern, at_top, nearby].setdefault(page.index, set()).add(row.numbers)
        self.page_number_offset = self._page_number_offset(pages)

    def _page_number_offset(self, pages):
        """Printed page number minus position in the file, or None if the pages do not agree on one."""
        votes = Counter()
        for page, rows in zip(pages, self.rows):
            in_margins = [row for row in rows if self.in_margin(page, row, True) or self.in_margin(page, row, False)]
            votes.update({n - page.index for row in in_margins if row.numbers for n in (row.numbers[0], row.numbers[-1])})
        offset, n_votes = votes.most_common(1)[0] if votes else (None, 0)
        return offset if n_votes >= max(self.pages_needed, .4 * self.n_pages) else None

    def in_margin(self, page, row, at_top):
        top, bottom = self.margins
        return row.base < top * page.height if at_top else row.base > bottom * page.height

    def _key(self, page, row, at_top):
        from_edge = row.base if at_top else page.height - row.base
        return row.pattern, at_top, round(from_edge / 4)

    def repeats(self, page, row, at_top):
        on_pages = self.seen.get(self._key(page, row, at_top), {})
        if len(on_pages) >= self.pages_needed and row.numbers:
            counted = Counter(int(match[2]) for match in COUNTED_THING.finditer(row.text))

            def same_or_advancing(numbers, other_page):
                if len(numbers) != len(row.numbers):
                    return False
                steps = [theirs - mine for theirs, mine in zip(numbers, row.numbers)]
                n_pages_on = other_page - page.index
                if any(step not in (0, n_pages_on) for step in steps):
                    return False
                if SAYS_PAGE.search(row.pattern):
                    return True
                return not any(step and row.numbers.count(number) <= counted[number] for number, step in zip(row.numbers, steps))
            on_pages = [p for p, rows in on_pages.items() if any(same_or_advancing(numbers, p) for numbers in rows)]
        if len(on_pages) < self.pages_needed:
            return False
        # a table running over a few pages repeats densely but locally
        first, last = max(0, page.index - 12), min(self.n_pages, page.index + 13)
        n_near = sum(1 for p in range(first, last) if p in on_pages)
        return n_near >= .3 * (last - first) or len(on_pages) >= .5 * self.n_pages

    def is_title(self, row, neighbour):
        """Few words, larger or bolder than the text, and not because the header is so as a whole."""
        return len(row.words) <= 12 and (row.size > max(self.body_size, neighbour.size) + .4 or row.bold and not (self.body_bold or neighbour.bold))

    def is_page_number(self, page, rows, k):
        """Is row k, counted from the edge of the page, a page number that repeats() need not have seen elsewhere?"""
        row = rows[k]
        if len(row.words) > 5 or not PAGE_NUMBER.fullmatch(row.pattern) or OF_TEXT.search(row.text):
            return False
        if "page" in row.pattern or k + 1 == len(rows):
            return True
        # The last line of a paragraph may be just a number: a page number counts on, or stands apart
        if len(row.numbers) == 1 and row.numbers[0] - page.index == self.page_number_offset:
            return True
        gap = abs(rows[k + 1].base - row.base)
        usual_gap = abs(rows[k + 2].base - rows[k + 1].base) if k + 2 < len(rows) else 0
        return gap > max(1.7 * row.size, 1.4 * usual_gap)


def _read(words):
    text = " ".join(w.text for w in words)
    pattern = re.sub(r"\d+", "#", "".join(w.text for w in words).lower())
    pattern = re.sub(r"\b[ivxl]+\b", "#", pattern)
    pattern = re.sub(r"\W+", "", pattern.replace("#", "0"))
    numbers = re.findall(r"\d{1,9}", " ".join(DOCUMENT_CODE.sub("", w.text) if len(w.text) < MAX_CODE else w.text for w in words))
    return _Row(words, words[0].base, text, pattern, tuple(map(int, numbers)))


def _furniture_at_edge(page, rows, boxes, at_top, repeats):
    """Ids of the words of the header (or footer) of a page. rows: from the edge of the page inwards."""
    remove, repeated_tables = set(), set()
    for k, row in enumerate(rows):
        if not repeats.in_margin(page, row, at_top):
            break
        at_very_edge = row.base < .1 * page.height if at_top else row.base > .9 * page.height
        is_page_number = at_very_edge and repeats.is_page_number(page, rows, k)
        if not is_page_number and not repeats.repeats(page, row, at_top):
            # one odd line (a date, a section name) between furniture lines is still furniture
            before_furniture = k + 1 < len(rows) and repeats.repeats(page, rows[k + 1], at_top)
            if not (at_very_edge and before_furniture):
                break
            if repeats.is_title(row, rows[k + 1]):
                continue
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


def strip_line_numbers(pages, grids) -> int:
    """Remove the 1, 2, 3 ... that some documents print beside every line. grids: the drawn grids of each page."""
    found = {}
    for page, page_grids in zip(pages, grids):
        # numbers inside a table count its rows
        tables = [g.bbox for g in page_grids if len({round(x / 4) for x, _, _ in g.v}) > 2]
        column = _number_column(page, True, tables) or _number_column(page, False, tables)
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


def _number_column(page, on_left, tables):
    """The line numbers on one side of a page, if it has any."""
    by_edge = defaultdict(list)
    for w in page.words:
        in_table = any(x0 <= w.x0 <= x1 and y0 <= w.base <= y1 for x0, y0, x1, y1 in tables)
        if w.text.isdecimal() and len(w.text) <= 5 and not in_table:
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
    first, second = words[:2]
    above = [w for w in text if 0 < first.base - w.base < 2 * (second.base - first.base)]
    for row in rows_of(above):
        cells = split_row(row, 1.5)
        if len(cells) >= 3 and any(c[0].x0 < first.x1 and c[-1].x1 > first.x0 for c in cells):
            return None                          # it has a heading, such as "No."
    top, bottom = first.base - 3, words[-1].base + 3
    rows = rows_of([w for w in text if top < w.base < bottom and not w.sup])
    if sum(1 for row in rows if len(split_row(row, 1.5)) >= 3) > .5 * len(rows):
        return None                              # the rows of a table without lines
    return _NumberColumn(words, on_left, 5 if steps.count(5) > n_rising / 2 else 1, len(rows))


def _continue_count(page, last):
    """The numbers on this page that carry on from the last page, at the same place."""
    at, number = last.edge(last.words[-1]), int(last.words[-1].text)
    numbers = []
    for w in sorted(page.words, key=lambda w: w.base):
        if w.text == str(number + last.step) and abs(last.edge(w) - at) < 6:
            number += last.step
            numbers.append(w)
    return numbers
