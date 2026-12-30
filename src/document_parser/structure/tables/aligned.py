"""Tables without a full grid: between horizontal lines, or with no lines at all."""
from __future__ import annotations

import re
from bisect import bisect_left
from collections import defaultdict

from ...model import Cell
from ..lines import BULLET, join_words, rows_of
from ..titles import CAPTION
from .cells import NUMERIC, cell_text, is_multi_part, rules_separate_single_rows, split_row, tidy
from .grids import merge_rules

MAX_WIDTH = 15_000           # points; 5 metres
DOT_LEADER = re.compile(r"\.{4,}|(\. ){3,}|…")          # as on a contents page


# ---- text in columns to a Table -------------------------------------------------

class _Part:
    """Words that stand in one cell, or in several if `last` is beyond `first`."""
    __slots__ = ("first", "last", "words")

    def __init__(self, first, last, words):
        self.first, self.last, self.words = first, last, words


class _TextRow:
    def __init__(self, base, size, parts):
        self.base, self.size, self.parts = base, size, parts

    def has_key(self):
        """Is there anything in the first column?"""
        return any(p.first == 0 for p in self.parts)


def table_from_text(words, x0, x1, rules=(), method="rules", min_cols=2, side=(), turn=0, rules_complete=True):
    """Make a Table of the words between x0 and x1, or None if they do not stand in columns.

    rules: y of the horizontal lines in it. side: column heads that run up the page.
    rules_complete: False if redaction bars wiped out some of the lines.
    """
    lines = rows_of(words)
    split_lines = [split_row(line) for line in lines]
    separators = _separators(split_lines, x0, x1)
    n_cols = len(separators) + 1
    if n_cols < min_cols:
        return None
    xs = [x0] + separators + [x1]
    text_rows = [_TextRow(line[0].base, max(w.style.size for w in line), _place_in_columns(parts, xs))
                 for line, parts in zip(lines, split_lines)]
    rows = _join_wrapped_rows(text_rows, n_cols, sorted(rules), rules_complete)

    cells, bold = [], []                         # bold: whether the cell is; None if it is empty

    def add(row, col, text, is_bold=None, colspan=1):
        cells.append(Cell(row, col, text, 1, colspan))
        bold.append(is_bold)
    first_body_row, turned = 0, []
    if side:
        n_beside = _rows_beside(rows, side)      # flat column heads next to the turned ones
        turned = [[] for _ in range(n_cols)]
        for w in side:
            turned[_column(xs, (w.x0 + w.x1) / 2)].append(w)
        if n_beside <= 1:
            flat = {p.first: cell_text(p.words) for row in rows[:n_beside] for p in row.parts}
            for col in range(n_cols):
                text = cell_text([], None, turned[col], turn) if turned[col] else flat.get(col, "")
                add(0, col, text, True if text else None)
            rows = rows[n_beside:]
            first_body_row = 1
        if n_beside <= 1 or sum(map(bool, turned)) < 2:
            turned = []                          # placed already, or in one column: the running header of a turned page
    n_rows = first_body_row + len(rows)
    for number, row in enumerate(rows, first_body_row):
        col = 0
        for part in sorted(row.parts, key=lambda p: p.first):
            if part.first < col:                 # two parts in one cell
                previous = next(c for c in reversed(cells) if c.raw)
                previous.raw += " " + cell_text(part.words)
                continue
            for empty in range(col, part.first):
                add(number, empty, "")
            add(number, part.first, cell_text(part.words), all(w.style.bold for w in part.words), part.last - part.first + 1)
            col = part.last + 1
        for empty in range(col, n_cols):
            add(number, empty, "")
    if n_rows < 2:
        return None
    for col, turned_words in enumerate(turned):  # several flat rows beside the turned heads
        if turned_words:
            head = next(c for c in cells if c.row == 0 and c.col <= col < c.col + c.colspan)
            head.raw = f"{head.raw} {cell_text([], None, turned_words, turn)}".strip()
    table = tidy(cells, n_rows, n_cols, xs, None, bold)
    if table is None or table.n_cols < min_cols:
        return None
    if table.n_cols == 2 and all(c.col or not c.text or BULLET.match(c.text) for c in table.cells):
        return None                              # a bulleted list
    inner_rules = sorted(rules)[1:-1]
    if inner_rules:                              # everything above the second rule is header
        n_header = first_body_row + sum(1 for row in rows if row.base < inner_rules[0] + 1)
        if 0 < n_header < min(n_rows, n_rows / 2 + 1):
            table.header_rows = n_header
    table.method = method
    table.starts = {}                            # where the text of each column begins, to compare with the next page
    for row in rows:
        for part in row.parts:
            table.starts[part.first] = min(table.starts.get(part.first, 1e9), part.words[0].x0)
    table.bbox = (min(w.x0 for w in words), min(w.y0 for w in words), max(w.x1 for w in words), max(w.y1 for w in words))
    return table


def _separators(split_lines, x0, x1):
    """Middle of each stretch of white space that (nearly) all lines leave free."""
    width = int(x1 - x0) + 3
    lines = [parts for parts in split_lines if len(parts) > 1]
    if len(lines) < 2 or width > MAX_WIDTH:
        return []
    covered = [0] * width                        # for each point across the table, how many lines have text there
    for parts in lines:
        for part in parts:
            start = max(0, int(part[0].x0 - x0))
            end = min(width, int(max(w.x1 for w in part) - x0) + 1)
            for x in range(start, end):
                covered[x] += 1
    limit = .12 * len(lines)
    separators, x = [], 0
    while x < width:
        if covered[x] > limit:
            x += 1
            continue
        start = x
        while x < width and covered[x] <= limit:
            x += 1
        if start > 0 and x < width and x - start >= 3:
            least = min(covered[start:x])
            emptiest = [k for k in range(start, x) if covered[k] == least]
            separators.append(x0 + (emptiest[0] + emptiest[-1]) / 2)
    return separators


def _column(xs, at):
    return min(max(bisect_left(xs, at) - 1, 0), len(xs) - 2)


def _place_in_columns(parts, xs):
    """Say in which columns each part of a line stands; cut a part that runs over a separator, if it has a gap there."""
    def place(words):
        first = _column(xs, words[0].x0 + 1.5)
        return _Part(first, max(first, _column(xs, max(w.x1 for w in words) - 1.5)), words)
    placed = []
    for words in parts:
        whole = place(words)
        if whole.last == whole.first or len(words) == 1:
            placed.append(whole)
            continue
        pieces = [[words[0]]]
        for word in words[1:]:
            before = pieces[-1][-1]
            at_separator = any(before.x1 <= x + 1 <= word.x0 + 2 for x in xs[1:-1])
            if at_separator and word.x0 - before.x1 > .45 * word.style.size:
                pieces.append([word])
            else:
                pieces[-1].append(word)
        if len(pieces) == 1:
            placed.append(whole)                 # really one cell across columns
        else:
            placed += [_Part(p.first, max(p.first, _column(xs, p.words[-1].x1 - 1.5)), p.words) for p in map(place, pieces)]
    return placed


def _join_wrapped_rows(text_rows, n_cols, rules, rules_complete):
    """Join each line of text that continues the cells above it to the row it belongs to."""
    def band(y):                                 # number of the stretch between two rules
        return bisect_left(rules, y)
    one_row_per_band = False
    if len(rules) >= 5 and rules_complete:
        # Are the rules row borders? Then each band is one row, however its cells wrap.
        bands = defaultdict(list)
        for row in text_rows:
            bands[band(row.base - 1)].append(len(row.parts))
        one_row_per_band = rules_separate_single_rows(bands.values(), n_cols)
    gaps = sorted(b.base - a.base for a, b in zip(text_rows, text_rows[1:]))

    def is_continuation(row, above):
        if one_row_per_band:
            return band(row.base - 1) == band(above.base - 1)
        gap = row.base - above.base
        ruled_off = any(above.base < y < row.base - .3 * row.size for y in rules)
        if gap >= 1.45 * row.size or ruled_off:
            return False
        under_text = {p.first for p in row.parts} <= {p.first for p in above.parts}
        if not row.has_key():
            # A row that leaves the key column empty and sits tight below continues the row above. Without extra
            # row spacing only a sparse or mid-sentence row does: a full one is a new row of the same group.
            tightest = gaps[-1] > 1.12 * gaps[0] and gap < 1.08 * gaps[0]
            sparse = len(row.parts) < max(2, n_cols - 1)
            mid_sentence = all(p.words[0].text[:1].islower() for p in row.parts)
            return under_text and (tightest or sparse or mid_sentence)
        shorter = len(row.parts) < max(2, len(above.parts))
        key_above = above.parts[0]
        if key_above.first == 0 and shorter and key_above.words[-1].text.endswith("-") and row.parts[0].words[0].text[:1].islower():
            return True                          # "Life-" / "threatening"
        # wrapped key column: more than one line gap size exists and this one is the tight kind
        return gaps[-1] > 1.3 * gaps[0] and gap < 1.1 * gaps[0] and under_text and shorter

    rows = []
    for row in text_rows:
        if not rows or not is_continuation(row, rows[-1]):
            rows.append(_TextRow(row.base, row.size, list(row.parts)))
            continue
        above = rows[-1]
        above.base = row.base
        for part in row.parts:
            same_column = next((p for p in above.parts if p.first == part.first), None)
            if same_column is None:
                above.parts.append(part)
            else:
                same_column.last = max(same_column.last, part.last)
                same_column.words = same_column.words + part.words
    return rows


def _rows_beside(rows, side):
    """How many rows at the top stand no lower than the turned text, which is above its columns."""
    lowest = max(w.y1 for w in side)
    n = 0
    while n < len(rows) and rows[n].base <= lowest + 2:
        n += 1
    return n


# ---- tables between horizontal lines --------------------------------------------

def highlighted_row(page, box):
    """Is this shaded strip one row of a table that has only horizontal lines?"""
    x0, y0, x1, y1 = box
    if any(y0 - 2 < top and bottom < y1 + 2 and x0 - 2 < x < x1 + 2 for x, top, bottom in page.vrules):
        return False
    as_wide = [y for y, start, end in merge_rules(page.hrules) if abs(start - x0) < 8 and abs(end - x1) < 8]
    return len(as_wide) > 2 and any(y < y0 - 6 for y in as_wide)


def tables_between_rules(page, words, taken):
    """Tables that stand between horizontal lines of equal length, as in journals: [(Table, its words)].

    taken: boxes of the tables found before.
    """
    def is_taken(y, start, end):
        return any(t[1] - 3 < y < t[3] + 3 and t[0] - 3 < (start + end) / 2 < t[2] + 3 for t in taken)
    rules = [r for r in merge_rules(page.hrules) if r[2] - r[1] > 60 and not is_taken(*r)]
    used, found = set(), []
    for i, (_, left, right) in enumerate(rules):
        if i in used:
            continue
        group, foot = _rules_of_table(page, words, rules, i, used)
        if len(group) < 2:
            continue
        ys = [rules[k][0] for k in group] + foot
        inside = [w for w in words if ys[0] < w.base < ys[-1] + 2 and left - 6 < (w.x0 + w.x1) / 2 < right + 6]
        if len(inside) < 4:
            continue
        side = [w for w in page.side if ys[0] - 2 < w.y0 and w.y1 < ys[-1] and left - 6 < w.x0 < right + 6]
        x0, x1 = min(left, min(w.x0 for w in inside)) - 1, max(right, max(w.x1 for w in inside)) + 1
        table = table_from_text(inside, x0, x1, ys, "rules", 2, side, page.turn, not page.black)
        if table is None or len(group) < 3 and table.n_cols < 3 or _is_numbered_headings(table):
            continue
        table.bbox = (left, ys[0], right, ys[-1])
        inside += add_heads_above(table, words, page.hrules)
        used.update(group)
        used.update(k for k, (y, start, end) in enumerate(rules) if ys[0] <= y <= ys[-1] and start > left - 4 and end < right + 4)
        used_words = set(map(id, inside))
        words = [w for w in words if id(w) not in used_words]
        found.append((table, inside))
    return found


def add_heads_above(table, words, rules):
    """Take in column heads that stand on top of a table, below a longer line; returns their words.

    rules: horizontal lines as (y, x0, x1).
    """
    left, top, right, _ = table.bbox
    above = max((y for y, start, end in merge_rules(rules) if y < top - 3 and start < left + 4 and end > right - 4), default=None)
    if above is None or table.n_cols < 3:
        return []
    heads = [w for w in words if above < w.base < top + 2 and left - 12 < (w.x0 + w.x1) / 2 < right + 12]
    rows = rows_of(heads)
    are_heads = all(w.style.bold for w in heads) and all(len(split_row(row)) >= 3 for row in rows)             # no title or data
    if not 1 <= len(rows) <= 4 or not are_heads or CAPTION.match(join_words(rows[0])):
        return []
    for cell in table.cells:
        cell.row += len(rows)
    for number, row in enumerate(rows):
        parts = {}                               # column -> [last column, words]
        for part in _place_in_columns(split_row(row), table.xs):
            last, words_there = parts.setdefault(part.first, [part.last, []])
            parts[part.first][0] = max(last, part.last)
            words_there.extend(part.words)
        col = 0
        while col < table.n_cols:
            last, words_there = parts.get(col, (col, []))
            last = min([last] + [other - 1 for other in parts if other > col])
            table.cells.append(Cell(number, col, cell_text(words_there) if words_there else "", 1, last - col + 1))
            col = last + 1
    table.cells.sort(key=lambda c: (c.row, c.col))
    table.n_rows += len(rows)
    table.header_rows = len(rows)
    table.bbox = (left, above, right, table.bbox[3])
    return heads


def _rules_of_table(page, words, rules, first, used):
    """(positions of the rules, [y of the foot]) of the table that begins at rule `first`. The foot is given if no line marks it."""
    _, left, right = rules[first]
    group = [first]
    for k in range(first + 1, len(rules)):
        y, start, end = rules[k]
        if k in used or abs(start - left) > 4 or abs(end - right) > 4:
            continue
        above = rules[group[-1]][0]
        rows = rows_of([w for w in words if above < w.base < y + 2 and left - 4 < (w.x0 + w.x1) / 2 < right + 4])
        if rows:
            caption = next((n for n, row in enumerate(rows) if CAPTION.match(join_words(row))), None)
            if caption is not None and len(group) > 1:            # the next table begins here; this one has no line at its foot
                rows = rows[:caption]
                if len(rows) > 1 and sum(map(is_multi_part, rows)) >= .7 * len(rows):
                    return group, [max(w.y1 for w in rows[-1]) + 1]
                break
            if sum(map(is_multi_part, rows)) < .5 * len(rows) or y - above > .85 * page.height:
                break                                             # running text
        group.append(k)
    return group, []


def _is_numbered_headings(table):
    if table.n_cols != 2:
        return False
    return sum(1 for c in table.cells if c.col == 0 and re.match(r"^\d+(\.\d+)+\.?$", c.raw)) >= .5 * table.n_rows


# ---- tables without any lines ---------------------------------------------------

def aligned_tables(words, gutters=()):
    """Runs of rows whose text lines up in columns, with no lines at all: [(Table, its words)].

    gutters: the gaps between the text columns of the page. Text beside text looks the same, so nothing is tried there.
    """
    if gutters:
        return []
    found = _tables_by_white_space(rows_of(words))
    used = {id(w) for _, table_words in found for w in table_words}
    return found + _tables_by_left_edges(rows_of([w for w in words if id(w) not in used]))


def _tables_by_white_space(rows):
    """Tables whose cells are centred or set to the right: found by the white space all rows share."""
    split_rows = [split_row(row, 1.25) for row in rows]
    found, first = [], 0
    while first < len(rows):
        if not _may_be_table_row(split_rows[first]):
            first += 1
            continue
        last, k = first, first + 1
        while k < len(rows) and k - last < 4:    # up to three rows in between may be labels or wrapped cells
            gap = rows[k][0].base - rows[k - 1][0].base
            if gap > 2.6 * rows[k][0].style.size or CAPTION.match(join_words(rows[k])):
                break
            if _may_be_table_row(split_rows[k]):
                last = k
            k += 1
        table_words = [w for row in rows[first:last + 1] for w in row]
        x0, x1 = min(w.x0 for w in table_words) - 1, max(w.x1 for w in table_words) + 1
        if _is_number_table(split_rows[first:last + 1], x0, x1):
            table = table_from_text(table_words, x0, x1, (), "aligned", 3)
            if table is not None:
                found.append((table, table_words))
        first = last + 1
    return found


def _is_number_table(split_rows, x0, x1):
    """Enough rows of three or more cells, each cell in a column of its own, and many of them numbers?"""
    full = [parts for parts in split_rows if len(parts) >= 3]
    if len(full) < 5 or len(full) < .5 * len(split_rows):
        return False
    xs = [x0, *_separators(split_rows, x0, x1), x1]
    typical = sorted(map(len, full))[len(full) // 2]
    if not 4 <= len(xs) <= typical + 3:          # formulas and plots scatter over far more columns
        return False

    def one_per_column(parts):
        columns = {bisect_left(xs, (part[0].x0 + max(w.x1 for w in part)) / 2) for part in parts}
        return len(columns) == len(parts)
    n_numbers = sum(1 for parts in full for part in parts if NUMERIC.match(part[0].text))
    return sum(map(one_per_column, full)) >= .85 * len(full) and n_numbers >= .4 * sum(map(len, full))


def _tables_by_left_edges(rows):
    """Tables whose cells all begin at the left edge of their column."""
    if len(rows) < 3:
        return []
    split_rows = [split_row(row, 1.25) for row in rows]
    found, first = [], 0
    while first < len(rows):
        if _may_be_table_row(split_rows[first]):
            top, last, starts, n_full = _aligned_run(rows, split_rows, first)
            block = rows[top:last + 1]
            if n_full >= (3 if len(starts) >= 3 else 5) and n_full >= .3 * len(block):
                table_words = [w for row in block for w in row]
                x0, x1 = min(w.x0 for w in table_words) - 1, max(w.x1 for w in table_words) + 1
                table = table_from_text(table_words, x0, x1, (), "aligned", 2)
                if table is not None and (table.n_cols >= 3 or _is_glossary(table)):
                    found.append((table, table_words))
                    first = last + 1
                    continue
        first += 1
    return found


def _aligned_run(rows, split_rows, first):
    """(top row, last row, column starts, number of full rows) of the rows that line up with row `first`."""
    def starts_of(parts):
        return [part[0].x0 for part in parts]

    def size(k):
        return rows[k][0].style.size

    def gap_above(k):
        return rows[k][0].base - rows[k - 1][0].base
    columns = starts_of(split_rows[first])
    last, n_full = first, 1
    for k in range(first + 1, len(rows)):
        if gap_above(k) > 3.2 * size(k):
            break
        starts = starts_of(split_rows[k])
        n_aligned = sum(1 for x in starts if any(abs(x - column) < 4 for column in columns))
        if len(starts) > 1 and n_aligned >= max(2, len(starts) - 1) and _may_be_table_row(split_rows[k]):
            n_full += 1
            if len(starts) > len(columns):
                columns = starts
        elif n_aligned < len(starts) or starts[0] <= columns[0] + 8:
            break                                # neither a row nor a wrapped cell
        last = k
    # the page may open in the middle of a wrapped row
    top = first
    while top > 0 and len(split_rows[top - 1]) < len(columns) and gap_above(top) < 1.6 * size(top) \
            and all(any(abs(x - column) < 4 for column in columns[1:]) for x in starts_of(split_rows[top - 1])):
        top -= 1
    return top, last, columns, n_full


def _may_be_table_row(parts):
    if len(parts) < 2:
        return False
    label = parts[0][0].text
    is_label = len(parts[0]) == 1 and (BULLET.match(label) or re.match(r"^\(?\w{1,3}[.)]$|^\d+(\.\d+)*\.?$", label))
    if is_label and len(parts) == 2:
        return False                             # list item or numbered heading
    return not any(DOT_LEADER.search(w.text) for part in parts for w in part)


def _is_glossary(table):
    """Two aligned columns are a table only if the left one holds short keys."""
    keys = [c.text for c in table.cells if c.col == 0 and c.colspan == 1 and c.text]
    if len(keys) < 4 or sum(map(len, keys)) / len(keys) >= 28:
        return False
    return not any(re.search(r"\.{4,}", c.text) for c in table.cells)
