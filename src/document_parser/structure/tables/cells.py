"""Cell text, and the clean-up of a finished grid."""
from __future__ import annotations

import re

from ...model import Cell, Table
from ..layout import join_words, rows_of

# "12.5%", "<0.001", "(3.4)", "-", "n/a"
NUMERIC = re.compile(r"^[-+−–±(<>≤≥~$€£]*\d[\d.,:%)*†‡]*$|^[-–—]$|^n/?a$|^x$", re.I)


def split_row(row, min_gap=.85):
    """Cells of a text row: words closer than about one em stay together, numbers split sooner."""
    parts, current = [], [row[0]]
    for word in row[1:]:
        gap = word.x0 - max(w.x1 for w in current)
        size = word.style.size
        two_numbers = NUMERIC.match(word.text) and NUMERIC.match(current[-1].text)
        if gap > max(min_gap * size, 4.5) or gap > .4 * size and two_numbers:
            parts.append(current)
            current = [word]
        else:
            current.append(word)
    parts.append(current)
    return parts


def is_multi_part(row):
    return len(split_row(row)) > 1


def rules_separate_single_rows(bands, n_cols):
    """Do rules separate single rows (whose cells may wrap), or blocks of several rows?

    bands: for each stretch between two rules, how many cells each of its text lines fills.
    """
    bands = [b for b in bands if b]
    if not bands:
        return False
    full_lines = [sum(1 for n in band if n >= max(2, n_cols - 1)) for band in bands]
    return max(full_lines) < 4 and sum(1 for n in full_lines if n > 1) <= .4 * len(bands)


# ---- text of a cell -----------------------------------------------------------

def cell_text(words, vocabulary=None, side=(), turn=0):
    """Text of a cell as one line. `side` holds its words that run up or down the page."""
    lines = (sideways_lines(side, turn) if side else []) + [join_words(row) for row in rows_of(words)]
    text = ""
    for line in lines:
        hyphenated = len(text) > 1 and text[-1] == "-" and text[-2].isalpha() and line[:1].islower()
        if not text or hyphenated or _is_cut_word(text, line, vocabulary):
            text += line                         # the hyphen is kept: tables are full of real ones
        else:
            text += " " + line
    return text


def _is_cut_word(before, after, vocabulary):
    """Did a narrow column cut one word in two ('Pharmacokin|etic')? vocabulary: how often each word is used."""
    if not vocabulary or not before[-1:].isalpha() or not after[:1].islower():
        return False
    head = re.search(r"[^\W\d_]+$", before).group().lower()
    tail = re.match(r"[^\W\d_]+", after).group().lower()
    whole = vocabulary[head + tail]
    return whole > 0 and (vocabulary[head] == 0 or vocabulary[tail] == 0) and whole >= min(vocabulary[head], vocabulary[tail])


def sideways_lines(words, turn):
    """Lines of text that runs up or down the page."""
    upwards = (words[0].style.angle - turn) % 4 == 1
    lines = []
    for word in sorted(words, key=lambda w: w.x0 if upwards else -w.x1):
        if lines:
            first = lines[-1][0]
            overlap = min(word.x1, first.x1) - max(word.x0, first.x0)
            if overlap > .5 * (word.x1 - word.x0):
                lines[-1].append(word)
                continue
        lines.append([word])
    return [" ".join(w.text for w in sorted(line, key=lambda w: -w.y1 if upwards else w.y0)) for line in lines]


# ---- clean-up -----------------------------------------------------------------

def tidy(cells, n_rows, n_cols, xs, ys, bold):
    """Make the Table, without the grid lines that separate nothing (double borders, frame gaps, drawing noise).

    xs, ys: borders of columns and rows (ys may be None). bold: for each cell whether it is bold, None if empty.
    """
    # a row or column is needed if some filled cell starts there
    needed_rows = {c.row for c in cells if c.raw}
    needed_cols = {c.col for c in cells if c.raw}
    if ys is not None:                           # an empty row someone meant to be filled in
        needed_rows |= {c.row for c in cells if c.rowspan == 1 and ys[c.row + 1] - ys[c.row] > 7}
    needed_cols |= {c.col for c in cells if c.colspan == 1 and xs[c.col + 1] - xs[c.col] > 9}
    new_row = _renumber(n_rows, needed_rows)
    new_col = _renumber(n_cols, needed_cols)

    kept, bold_in_row = [], {}
    for cell, is_bold in zip(cells, bold or [None] * len(cells)):
        top, bottom = new_row[cell.row], new_row[cell.row + cell.rowspan]
        left, right = new_col[cell.col], new_col[cell.col + cell.colspan]
        if bottom <= top or right <= left:
            if not cell.raw:
                continue
            bottom, right = max(bottom, top + 1), max(right, left + 1)
        kept.append(Cell(top, left, cell.raw, bottom - top, right - left))
        if is_bold is not None:
            bold_in_row.setdefault(top, []).append(is_bold)
    if not kept:
        return None
    table = Table(0, (), new_row[-1], new_col[-1], kept)
    table.header_rows = _count_header_rows(kept, table.n_rows, bold_in_row)
    table.xs = [xs[j] for j in sorted(needed_cols)] + [xs[-1]]
    return table


def _renumber(n, needed):
    """New number for each of the old rows (or columns) 0..n, when only the needed ones stay."""
    numbers, count = [], 0
    for old in range(n):
        numbers.append(count)
        count += old in needed
    return numbers + [count]


def _count_header_rows(cells, n_rows, bold_in_row):
    """Header rows: rows covered by a spanning first cell, or leading all-bold rows."""
    n = 1
    corner = next((c for c in cells if c.row == 0 and c.col == 0), None)
    has_wide_cell = any(c.colspan > 1 and c.row == 0 for c in cells)
    if corner and 1 < corner.rowspan < n_rows and has_wide_cell:
        n = corner.rowspan
    while n < min(n_rows - 1, 5) and any(c.row < n < c.row + c.rowspan for c in cells):
        n += 1                                   # do not cut through a cell
    n_bold = 0
    while n_bold < min(n_rows - 1, 5) and bold_in_row.get(n_bold) and all(bold_in_row[n_bold]):
        n_bold += 1
    return n_bold if n < n_bold < n_rows / 2 else n
