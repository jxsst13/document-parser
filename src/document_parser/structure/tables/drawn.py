"""Turn a drawn grid into a Table."""
from __future__ import annotations

from bisect import bisect_left
from typing import NamedTuple

from ...model import Cell
from ..lines import join_words, rows_of
from .aligned import table_from_text
from .cells import cell_text, is_multi_part, tidy


class _Slot(NamedTuple):
    """A cell as drawn: where it starts, and how many grid rows and columns it covers."""
    row: int
    col: int
    rowspan: int
    colspan: int


def table_from_grid(grid, words, vocabulary=None, side=(), turn=0, damaged=False, insets=()):
    """(Table, words it uses), with None for the table when the drawing is not one.

    side: words that run up or down the page. damaged: redaction bars wiped out some of the lines.
    insets: (box, text) of tables drawn inside a cell of this one.
    """
    x0, y0, x1, y1 = grid.bbox

    def is_inside(w):
        return x0 - 2 <= (w.x0 + w.x1) / 2 <= x1 + 2 and y0 - 2 <= (w.y0 + w.y1) / 2 <= y1 + 2
    inside = [w for w in words if is_inside(w)]
    side = [w for w in side if is_inside(w)]
    if not inside and not insets:
        return None, []
    xs = _edges(grid.v, (x0, x1), 3, 11, [(w.x0, w.x1) for w in inside])
    ys = _edges(grid.h, (y0, y1), 2.5, 4.5, ())
    n_rows, n_cols = len(ys) - 1, len(xs) - 1
    if n_rows < 1 or n_cols < 1 or n_rows * n_cols < 2 or n_rows * n_cols > 60000 or n_cols > 80:
        return None, inside
    slots = _merged_slots(*_borders(grid, xs, ys), n_rows, n_cols)
    if len(slots) < 2:
        return None, inside
    texts, side_texts = _words_in_slots(slots, inside, side, xs, ys)
    if damaged:
        slots, texts, side_texts = _split_damaged(slots, texts, side_texts, xs)

    # Journal tables often have one vertical rule or none that reaches across: the drawn grid is
    # then much coarser than the text it holds, and the text alignment is the better witness.
    lines_in_tallest = max(len(rows_of(ws)) for ws in texts)
    open_sides = all(min(abs(x - x0), abs(x - x1)) > 3 for x, _, _ in grid.v)
    is_coarse = not insets and lines_in_tallest >= (2 if open_sides else 3) and n_rows <= 6 and len(slots) <= 24
    if is_coarse and len(inside) >= 6:
        rows = rows_of(inside)
        if sum(1 for row in rows if is_multi_part(row)) >= .7 * len(rows):
            rules = sorted(y for y, start, end in grid.h if end - start > .6 * (x1 - x0))
            table = table_from_text(inside, x0 - 1, x1 + 1, rules, "rules", 2, side, turn)
            if table is not None and table.n_rows > n_rows and (table.n_cols > n_cols or open_sides and table.n_cols == n_cols):
                table.bbox = tuple(grid.bbox)
                return table, inside

    cells = [Cell(s.row, s.col, cell_text(ws, vocabulary, sw, turn), s.rowspan, s.colspan)
             for s, ws, sw in zip(slots, texts, side_texts)]
    has_inset = _place_insets(cells, insets, xs, ys)
    n_filled = sum(1 for c in cells if c.raw)
    is_blank_form = n_cols > 1 and all(c.raw for c in cells if c.row == 0)
    if n_filled < 2 or n_filled < .12 * len(cells) and len(cells) > 12 and not is_blank_form:
        return None, inside
    bold = [all(w.style.bold for w in ws) if ws else None for ws in texts]
    table = tidy(cells, n_rows, n_cols, xs, ys, bold)
    if table is None or table.n_rows * table.n_cols < 2:
        return None, inside
    if table.n_cols < 2 and not has_inset:
        return None, inside                      # a boxed paragraph
    table.bbox = tuple(grid.bbox)
    table.method = "ruled"
    if table.n_rows <= 2:                        # rows the author separated only by spacing (lines between columns only)
        table = _split_open_rows(table, cells, slots, texts, xs, n_rows, n_cols) or table
    return table, inside


# ---- the borders ---------------------------------------------------------------

def _edges(lines, outer, tolerance, min_width, spans):
    """Positions of the grid lines in one direction; lines that nearly coincide count as one."""
    positions = sorted([at for at, _, _ in lines] + list(outer))
    groups = [[positions[0]]]
    for at in positions[1:]:
        if at - groups[-1][-1] <= tolerance:
            groups[-1].append(at)
        else:
            groups.append([at])
    return _drop_slivers([sum(g) / len(g) for g in groups], lines, min_width, spans)


def _drop_slivers(edges, lines, min_width, spans):
    """Merge edge pairs too close to hold text (double borders, shading inset by cell padding).

    spans: (start, end) of each word, to see whether one does stand between the two.
    """
    drawn_length = [0.0] * len(edges)
    for at, start, end in lines:
        drawn_length[_nearest(edges, at)] += end - start
    kept = [0]
    for k in range(1, len(edges)):
        last = kept[-1]
        too_close = edges[k] - edges[last] < min_width
        if not too_close or any(start > edges[last] - 2 and end < edges[k] + 2 for start, end in spans):
            kept.append(k)
        elif last != 0 and (drawn_length[k] > drawn_length[last] or k == len(edges) - 1):
            kept[-1] = k
    return [edges[k] for k in kept]


def _nearest(edges, at):
    return min(range(len(edges)), key=lambda k: abs(edges[k] - at))


def _borders(grid, xs, ys):
    """(right, below): does cell [row][col] have a line on its right side, and below it?"""
    n_rows, n_cols = len(ys) - 1, len(xs) - 1

    def covers(start, end, a, b):
        return min(end, b) - max(start, a) > .5 * (b - a)
    right = [[False] * n_cols for _ in range(n_rows)]
    below = [[False] * n_cols for _ in range(n_rows)]
    for x, start, end in grid.v:
        col = _nearest(xs, x) - 1
        if 0 <= col < n_cols:
            for row in range(n_rows):
                right[row][col] |= covers(start, end, ys[row], ys[row + 1])
    for y, start, end in grid.h:
        row = _nearest(ys, y) - 1
        if 0 <= row < n_rows:
            for col in range(n_cols):
                below[row][col] |= covers(start, end, xs[col], xs[col + 1])
    return right, below


def _merged_slots(right, below, n_rows, n_cols):
    """Join neighbouring grid cells that no line separates."""
    taken = [[False] * n_cols for _ in range(n_rows)]
    slots = []
    for row in range(n_rows):
        for col in range(n_cols):
            if taken[row][col]:
                continue
            end = col + 1                        # first column to the right of the merged cell
            while end < n_cols and not right[row][end - 1] and not taken[row][end]:
                end += 1

            def can_grow_to(r):
                return not any(below[r - 1][c] or taken[r][c] for c in range(col, end)) and \
                    not any(right[r][c] for c in range(col, end - 1))
            bottom = row + 1
            while bottom < n_rows and can_grow_to(bottom):
                bottom += 1
            for r in range(row, bottom):
                taken[r][col:end] = [True] * (end - col)
            slots.append(_Slot(row, col, bottom - row, end - col))
    return slots


# ---- the words -----------------------------------------------------------------

def _index(edges, at):
    """Which gap between the edges holds the position; the first or last one if it lies outside."""
    return min(max(bisect_left(edges, at) - 1, 0), len(edges) - 2)


def _words_in_slots(slots, words, side, xs, ys):
    """For each slot its words, and its words that run up or down."""
    number = {}
    for n, s in enumerate(slots):
        for row in range(s.row, s.row + s.rowspan):
            for col in range(s.col, s.col + s.colspan):
                number[row, col] = n
    texts, side_texts = [[] for _ in slots], [[] for _ in slots]
    for w in words:
        row = _index(ys, w.base - .3 * w.style.size)
        col = _index(xs, (w.x0 + w.x1) / 2)
        start_col = _index(xs, w.x0 + 1)
        if start_col < col and w.x1 - w.x0 > xs[col] - xs[start_col]:
            col = start_col                      # a word that starts in a cell belongs there even if it overflows
        texts[number[row, col]].append(w)
    for w in side:
        side_texts[number[_index(ys, (w.y0 + w.y1) / 2), _index(xs, (w.x0 + w.x1) / 2)]].append(w)
    return texts, side_texts


def _split_damaged(slots, texts, side_texts, xs):
    """Redaction deletes cell borders with the text; use the column grid to separate what is left."""
    def column(x):
        return bisect_left(xs, x)

    def can_split(slot, words):
        if slot.colspan < 4 or len({column((w.x0 + w.x1) / 2) for w in words}) < 3:
            return False
        inner_edges = xs[slot.col + 1:slot.col + slot.colspan]
        if any(w.x0 + 1 < x < w.x1 - 1 for w in words for x in inner_edges):
            return False
        # words of one phrase must not end up in two columns
        return not any(a.glue is False and b.x0 - a.x1 < .5 * a.style.size and column(a.x0 + 1) != column(b.x0 + 1)
                       for row in rows_of(words) for a, b in zip(row, row[1:]))
    new_slots, new_texts, new_side_texts = [], [], []
    for slot, words, side_words in zip(slots, texts, side_texts):
        if not can_split(slot, words):
            new_slots.append(slot)
            new_texts.append(words)
            new_side_texts.append(side_words)
            continue
        for col in range(slot.col, slot.col + slot.colspan):
            new_slots.append(_Slot(slot.row, col, slot.rowspan, 1))
            new_texts.append([w for w in words if xs[col] < (w.x0 + w.x1) / 2 <= xs[col + 1]])
            new_side_texts.append([])
    return new_slots, new_texts, new_side_texts


def _place_insets(cells, insets, xs, ys):
    """Add the text of tables drawn inside a cell to that cell. Returns whether there was one."""
    placed = False
    for (left, top, right, bottom), text in insets:
        x, y = (left + right) / 2, (top + bottom) / 2
        for c in cells:
            if xs[c.col] <= x <= xs[c.col + c.colspan] and ys[c.row] <= y <= ys[c.row + c.rowspan]:
                c.raw = (c.raw + " " + text).strip()
                placed = True
                break
    return placed


def _split_open_rows(table, cells, slots, texts, xs, n_rows, n_cols):
    """A grid whose body is one tall row: split it by the text baselines of its columns."""
    body = [k for k, s in enumerate(slots) if s.row + s.rowspan == n_rows]
    if len(body) < 3 or any(slots[k].colspan != 1 for k in body):
        return None
    lines = {k: rows_of(texts[k]) for k in body}
    baselines = [[line[0].base for line in lines[k]] for k in body if lines[k]]
    if len(baselines) < 3 or len({len(b) for b in baselines}) != 1 or len(baselines[0]) < 3:
        return None
    if any(abs(a - b) > 3 for other in baselines for a, b in zip(other, baselines[0])):
        return None
    top, n_lines = min(slots[k].row for k in body), len(baselines[0])
    new_cells = [c for k, c in enumerate(cells) if k not in body]
    for k in body:
        line_texts = [join_words(line) for line in lines[k]] or [""] * n_lines
        new_cells += [Cell(top + n, slots[k].col, text) for n, text in enumerate(line_texts)]
    split = tidy(new_cells, top + n_lines, n_cols, xs, None, None)
    split.bbox, split.method = table.bbox, table.method
    return split
