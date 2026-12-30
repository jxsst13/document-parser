"""Tables that go on over a page break, and tables inside a cell."""
from __future__ import annotations

from .cells import NUMERIC


def continues(a, b) -> bool:
    """Does table b continue table a from the page before?"""
    if not getattr(a, "xs", None) or not getattr(b, "xs", None):
        return False
    first_a, first_b = _row_texts(a, 1), _row_texts(b, 1)
    same_first_row = first_a == first_b and any(first_a[0])
    if a.n_cols == b.n_cols and (same_first_row or _tail_of_cut_row(a, b) is not None):
        return True
    if (a.method == "ruled") != (b.method == "ruled"):
        return False
    if abs((a.xs[-1] - a.xs[0]) - (b.xs[-1] - b.xs[0])) > 6:
        return False                             # not equally wide
    shift = b.xs[0] - a.xs[0]                    # odd/even page margins may shift the whole table sideways
    if a.method != "ruled":
        starts_a, starts_b = getattr(a, "starts", {}), getattr(b, "starts", {})
        same_start = sum(1 for col in starts_b if col in starts_a and abs(starts_b[col] - shift - starts_a[col]) < 4)
        return a.n_cols == b.n_cols and same_start >= max(2, len(starts_b) - 1)
    # Every column border of the coarser table has to be one in the finer table too.
    fine, coarse, shift = (a, b, shift) if a.n_cols >= b.n_cols else (b, a, -shift)
    return all(min(abs(x - shift - other) for other in fine.xs) < 4 for x in coarse.xs)


def join(a, b):
    """Append b's rows to a, dropping b's repeated header and healing a row cut by the page break."""
    shift = b.xs[0] - a.xs[0]
    b.xs = [x - shift for x in b.xs]
    if a.n_cols > b.n_cols:
        _use_columns(b, a.xs)
    elif a.n_cols < b.n_cols:
        _use_columns(a, b.xs)
    if a.method != "ruled":
        _move_tail_back(a, b)
    skip = _repeated_header_rows(a, b)           # rows of b that are not added
    if skip > a.header_rows:
        a.header_rows = max(1, min(skip, a.n_rows - 1))
    if _heal_cut_row(a, b, skip):
        skip += 1
    moved_down = a.n_rows - skip
    for c in b.cells:
        if c.row >= skip:
            c.row += moved_down
            a.cells.append(c)
    a.n_rows += b.n_rows - skip
    a.pages += b.pages
    a.regions += b.regions


def flatten(table):
    """One-line form of a nested table: cells split by |, rows by ;"""
    rows = {}
    for c in sorted(table.cells, key=lambda c: (c.row, c.col)):
        rows.setdefault(c.row, []).append(c.raw)
    return "; ".join(" | ".join(row) for row in rows.values() if any(row))


def _row_texts(table, n):
    """The first n rows, without differences in case and spacing."""
    return [tuple(" ".join(text.lower().split()) for text in row) for row in table.grid[:n]]


def _use_columns(table, xs):
    """Re-express the table's columns on the finer list of borders xs."""
    new = [min(range(len(xs)), key=lambda k: abs(xs[k] - x)) for x in table.xs]
    for c in table.cells:
        start, end = new[c.col], new[c.col + c.colspan]
        c.col, c.colspan = start, max(1, end - start)
    table.xs, table.n_cols = list(xs), len(xs) - 1


def _tail_of_cut_row(a, b):
    """{column: tail} if b's first row is a's header with the tail of a cut row glued on, else None."""
    header_a = {c.col: c.raw for c in a.cells if c.row == 0 and c.raw}
    header_b = {c.col: c.raw for c in b.cells if c.row == 0 and c.raw}
    if not header_a or set(header_a) != set(header_b):
        return None
    if any(not header_b[col].startswith(text) for col, text in header_a.items()):
        return None
    return {col: header_b[col][len(text):].strip() for col, text in header_a.items()}


def _move_tail_back(a, b):
    """Give the tail of a cut row, glued to b's header, back to the last row of a."""
    tail = _tail_of_cut_row(a, b) or {}
    last_row = {col: c for c in a.cells if c.row + c.rowspan == a.n_rows for col in range(c.col, c.col + c.colspan)}
    for c in b.cells:
        if c.row == 0 and tail.get(c.col) and c.col in last_row:
            c.raw = c.raw[:-len(tail[c.col])].strip()
            last_row[c.col].raw = (last_row[c.col].raw + " " + tail[c.col]).strip()


def _repeated_header_rows(a, b):
    """How many rows at the top of b repeat the header of a."""
    rows_a, rows_b = _row_texts(a, 6), _row_texts(b, 6)

    def is_repeated_header(n):
        if rows_a[n] != rows_b[n] or not any(rows_a[n]):
            return False
        # Two short rows with the same values may be data: "Baseline | 0" at the top of both pages
        return n < a.header_rows or sum(1 for text in rows_a[n] if text) > 2 or not any(NUMERIC.match(text) for text in rows_a[n])
    n = 0
    while n < min(len(rows_a), len(rows_b), b.n_rows - 1) and is_repeated_header(n):
        n += 1
    return max(n, _same_header_words(a, b))


def _same_header_words(a, b):
    """The same, even if the page break changed how the rows of the header were cut."""
    def words(table, n_rows):
        return sorted(word.lower() for c in table.cells if c.row < n_rows for word in c.raw.split())
    for n_header in range(min(a.header_rows, a.n_rows - 1, 6), 0, -1):
        header = words(a, n_header)
        if len(header) < 3:
            continue
        for n in range(1, min(b.n_rows, 8)):
            cuts_a_cell = any(c.row < n < c.row + c.rowspan for c in b.cells)
            if not cuts_a_cell and words(b, n) == header:
                return n
    return 0


def _heal_cut_row(a, b, skip):
    """If row `skip` of b is the rest of a's last row, add its text there.

    Such a row has an empty key cell, and its text runs on mid-sentence.
    """
    first = {c.col: c.raw for c in b.cells if c.row == skip and c.rowspan == 1}
    last = {c.col: c for c in a.cells if c.row + c.rowspan == a.n_rows}
    if 0 not in first or set(first) != set(last) or not last[0].raw:
        return False
    n_blank = sum(1 for text in first.values() if not text)
    if not 0 < n_blank < len(first) or first[0] and 2 * n_blank < len(first):
        return False
    only_a_number = n_blank == len(first) - 1 > 2

    def runs_on(col, text):
        before = last[col].raw
        return before and (text[:1].islower() or before[-1:] in ",;-(" or text.isdigit() and only_a_number)
    if not all(runs_on(col, text) for col, text in first.items() if text):
        return False
    for col, text in first.items():
        if text:
            last[col].raw += " " + text
    return True
