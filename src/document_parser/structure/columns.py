"""Text columns of a page, and the order in which its lines are read."""
from __future__ import annotations

from .lines import Line, rows_of, split_at_gaps

MIN_GAP = 7.0          # narrower gaps are spaces between words
MAX_WIDTH = 15_000     # points; wider than any real page


def lines_in_order(page, words) -> tuple:
    """(lines of the page's free text in reading order, gutters). Each line knows its column."""
    rows = rows_of(words)
    if not rows:
        return [], []
    gutters, region = find_columns(rows, min(w.x0 for w in words), max(w.x1 for w in words))

    def in_region(base):
        return region is None or region[0] <= base <= region[1]
    lines = [Line(part, page.index) for row in rows for part in split_at_gaps(row, gutters if in_region(row[0].base) else [])]
    if not gutters:
        return sorted(lines, key=lambda l: (round(l.base), l.x0)), gutters
    # Lines that cross a gutter split the page into bands; inside a band, read column by column.
    ordered, band = [], []

    def end_band():
        ordered.extend(sorted(band, key=lambda l: (l.col, l.base, l.x0)))
        band.clear()
    for line in sorted(lines, key=lambda l: (l.base, l.x0)):
        crosses = any(line.x0 < x - 3 and line.x1 > x + 3 for x in gutters)
        if crosses or not in_region(line.base):
            end_band()
            line.col = -1
            ordered.append(line)
        else:
            line.col = sum(1 for x in gutters if line.x0 >= x - 3)
            band.append(line)
    end_band()
    return ordered, gutters


def find_columns(rows, x0, x1) -> tuple:
    """(gutters, region): region is None for the whole page, or the (top, bottom) baselines between
    which the page has columns, as on a first page where title and abstract run across both."""
    gutters = _find_gutters(rows, x0, x1)
    if gutters or x1 - x0 < 200 or len(rows) < 12:
        return gutters, None
    start, end = _longest_run_beside_a_gap(rows, x0, x1)
    if end - start < 12:
        return [], None
    part = rows[start:end]
    gutters = _find_gutters(part, x0, x1, min_prose=.55)          # stricter: a small region may be a table
    if not gutters:
        return [], None
    return gutters, (part[0][0].base - 1, part[-1][0].base + 1)


def _stretches(row):
    """[start, end] of each stretch of the row without a wide gap."""
    stretches = []
    for w in row:
        if stretches and w.x0 - stretches[-1][1] < MIN_GAP:
            stretches[-1][1] = max(stretches[-1][1], w.x1)
        else:
            stretches.append([w.x0, w.x1])
    return stretches


def _longest_run_beside_a_gap(rows, x0, x1):
    """(start, end) of the run of rows that best keeps free one position near the middle of the page.

    Rows with text on both sides count for it and rows across it against it; the run with the highest sum wins.
    """
    all_stretches = [_stretches(row) for row in rows]
    best_score, best = 6.0, (0, 0)
    for step in range(9):
        x = x0 + (x1 - x0) * (.34 + .04 * step)
        score, start = 0.0, 0
        for i, stretches in enumerate(all_stretches):
            if any(a < x - 1 and b > x + 1 for a, b in stretches):
                score -= 1.5
            else:
                on_both_sides = stretches[0][0] < x < stretches[-1][1]
                score += 1 if on_both_sides else .5
            if score <= 0:
                score, start = 0.0, i + 1
            elif score > best_score:
                best_score, best = score, (start, i + 1)
    return best


def _find_gutters(rows, x0, x1, min_prose=.35) -> list:
    """x positions of the gaps between text columns.

    min_prose: share of the rows of a column that have to be nearly as wide as the column.
    """
    width = x1 - x0
    if not 200 <= width <= MAX_WIDTH or len(rows) < 6:
        return []
    beside, crossing = _count_rows(rows, x0, int(width) + 2)

    def is_free(x):
        """Many rows have text on both sides of x and few cross it."""
        return crossing[x] <= .45 * beside[x] and beside[x] >= 5

    def surplus(x):
        return beside[x] - crossing[x]
    candidates = []
    x, end = int(.18 * width), int(.82 * width)
    while x < end:
        if is_free(x):
            start = x
            while x < end and is_free(x):
                x += 1
            if x - start >= MIN_GAP - 3:
                most = max(surplus(k) for k in range(start, x))
                clearest = [k for k in range(start, x) if surplus(k) == most]
                candidates.append(x0 + clearest[len(clearest) // 2] + .5)
        x += 1

    def reads_like_prose(left, right, x):
        """Running text fills its column; a column of labels or values does not. x: the gutter on one side of it."""
        start, end = (left - 1, x) if x == right else (x, right + 1)
        filled = [sum(w.x1 - w.x0 for w in row if w.x0 >= start and w.x1 <= end) for row in rows]
        n_full = sum(1 for f in filled if f > .62 * (right - left))
        return n_full >= 4 and n_full >= min_prose * sum(1 for f in filled if f > 0)
    edges = [x0] + candidates + [x1]
    return [x for left, x, right in zip(edges, edges[1:], edges[2:])
            if reads_like_prose(left, x, x) and reads_like_prose(x, right, x)]


def _count_rows(rows, x0, width):
    """For each point across the page: how many rows have text on both sides of it, and how many cross it.

    Columns need not share baselines, so the rows on each side are counted separately and the smaller number is taken.
    """
    left, right, crossing = [0] * width, [0] * width, [0] * width
    for row in rows:
        stretches = _stretches(row)
        for a, b in stretches:
            for x in range(max(0, int(a - x0)), min(width, int(b - x0) + 1)):
                crossing[x] += 1
        for x in range(min(width, int(stretches[0][1] - x0) + 1), width):
            left[x] += 1
        for x in range(0, max(0, min(width, int(stretches[-1][0] - x0)))):
            right[x] += 1
    return [min(a, b) for a, b in zip(left, right)], crossing
