"""Find the drawn grids of a page: groups of lines that cross."""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict

from ..layout import rows_of
from .cells import rules_separate_single_rows, split_row

TOUCH = 3.0            # lines this close to each other cross


class Grid:
    """Lines that belong together: `h` horizontal, `v` vertical."""
    __slots__ = ("bbox", "h", "v")

    def __init__(self, h, v):
        self.h, self.v = h, v
        self.bbox = _extent(h, v)


def _extent(h, v):
    return (min([start for _, start, _ in h] + [x for x, _, _ in v]), min([y for y, _, _ in h] + [start for _, start, _ in v]),
            max([end for _, _, end in h] + [x for x, _, _ in v]), max([y for y, _, _ in h] + [end for _, _, end in v]))


def find_grids(page) -> list:
    """Connected groups of crossing horizontal and vertical lines, from top to bottom."""
    h, v = list(page.hrules), list(page.vrules)
    if len(h) < 4000:
        v += _implied_columns(h, page.vrules, page.words)
    shaded = [f for f in page.fills if _may_be_cell(f, page)]
    if len(shaded) <= 3000:                      # shaded cells give edges even when no line is drawn
        for x0, y0, x1, y1, _ in _join_shading(shaded):
            h += [(y0, x0, x1), (y1, x0, x1)]
            v += [(x0, y0, y1), (x1, y0, y1)]
    if not h or not v or len(h) + len(v) > 12000:
        return []
    h, v = merge_rules(h), merge_rules(v)
    groups = [([h[i] for i in g if i < len(h)], [v[i - len(h)] for i in g if i >= len(h)]) for g in _connected(h, v)]
    if page.black and len(groups) > 1:
        groups = _rejoin_redacted(groups, page.black)
    grids = [Grid(gh, gv) for gh, gv in groups if len(gh) >= 2 and gv]
    grids = [g for g in grids if g.bbox[2] - g.bbox[0] >= 30 and g.bbox[3] - g.bbox[1] >= 10]
    return sorted(grids, key=lambda g: g.bbox[1])


def _may_be_cell(fill, page):
    x0, y0, x1, y1, _ = fill
    if x1 - x0 <= 6 or y1 - y0 <= 6:
        return False
    # a tall panel with nothing printed on it is background (Word's comment pane), not a cell
    return y1 - y0 < .4 * page.height or any(x0 <= w.x0 < x1 and y0 < w.y1 <= y1 for w in page.words)


def merge_rules(rules, tolerance=1.6, max_gap=3.5):
    """Collapse near-duplicate, overlapping or touching lines that lie on top of each other."""
    merged = []
    for at, start, end in sorted(rules):
        for other in reversed(merged):
            if at - other[0] > tolerance:
                merged.append([at, start, end])
                break
            if start <= other[2] + max_gap and end >= other[1] - max_gap:
                other[1], other[2] = min(start, other[1]), max(end, other[2])
                break
        else:
            merged.append([at, start, end])
    changed = True
    while changed:                               # joining can make two earlier lines touch
        changed = False
        for i in range(len(merged) - 1, 0, -1):
            for j in range(i - 1, -1, -1):
                line, other = merged[i], merged[j]
                if line[0] - other[0] > tolerance:
                    break
                if line[1] <= other[2] + max_gap and line[2] >= other[1] - max_gap:
                    other[1], other[2] = min(line[1], other[1]), max(line[2], other[2])
                    del merged[i]
                    changed = True
                    break
    return merged


def _connected(h, v):
    """Groups of lines that cross directly or through others. Line numbers: first all of h, then all of v."""
    parent = list(range(len(h) + len(v)))        # union-find

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    ys = [y for y, _, _ in h]
    for j, (x, top, bottom) in enumerate(v):
        for i in range(bisect_left(ys, top - TOUCH), len(h)):
            y, left, right = h[i]
            if y > bottom + TOUCH:
                break
            if left - TOUCH <= x <= right + TOUCH:
                parent[root(i)] = root(len(h) + j)
    groups = {}
    for i in range(len(parent)):
        groups.setdefault(root(i), []).append(i)
    return list(groups.values())


def _rejoin_redacted(groups, black):
    """A redaction bar painted over some rows leaves the table in two pieces; put it back together."""
    boxes = [_extent(h, v) for h, v in groups]
    for left, top, right, bottom in (b[:4] for b in black):
        pieces = [n for n, box in enumerate(boxes)
                  if box and box[2] - box[0] > 60 and box[3] - box[1] > 8
                  and abs(box[0] - left) < 6 and abs(box[2] - right) < 6 and box[1] < bottom + 6 and box[3] > top - 6]
        for n in pieces[1:]:
            h, v = groups[n]
            groups[pieces[0]] = (groups[pieces[0]][0] + h, groups[pieces[0]][1] + v)
            boxes[pieces[0]], boxes[n] = _extent(*groups[pieces[0]]), None
    return [g for g, box in zip(groups, boxes) if box]


# ---- borders that are not drawn as lines --------------------------------------

def _implied_columns(rules, vrules, words):
    """Column borders told by the gaps in row borders.

    Word draws a row border cell by cell, so a table without vertical lines still shows where its
    columns meet: every row border breaks at the same x.
    """
    found = []
    for (x0, x1), borders in _broken_borders(rules).items():
        first_y, last_y = borders[0][0], borders[-1][0]
        if any(x0 - 4 < x < x1 + 4 and top < last_y and bottom > first_y for x, top, bottom in vrules):
            continue                             # drawn columns speak for themselves
        count = Counter()
        for _, breaks in borders:
            for x in breaks:
                count[next((known for known in count if abs(known - x) < 3), x)] += 1
        columns = [x for x, n in count.items() if n >= 4]
        if not columns:
            continue
        lines, bands = [], []
        for (top, breaks_above), (bottom, breaks_below) in zip(borders, borders[1:]):
            between = [w for w in words if top < w.base < bottom + 1 and x0 - 3 < w.x0 < x1]
            sides = {x: (_near(x, breaks_above), _near(x, breaks_below)) for x in columns}
            if not any(all(both) for both in sides.values()):
                continue
            bands.append([len(split_row(row)) for row in rows_of(between)])
            for x, both in sides.items():
                crossed = any(w.x0 < x - 2 and w.x1 > x + 2 for w in between)
                if all(both) or any(both) and not crossed:
                    lines.append((x, top, bottom))
            lines += [(x0, top, bottom), (x1, top, bottom)]
        if rules_separate_single_rows(bands, len(columns) + 1):
            found += lines
    return found


def _near(x, others):
    return any(abs(x - other) < 3 for other in others)


def _broken_borders(rules):
    """{(left, right): [(y, [x of each break]), ...]} for lines that run from end to end, possibly in pieces."""
    lines = []                                   # [y, pieces]
    for y, start, end in sorted(rules):
        if end - start < 14:
            continue
        if lines and y - lines[-1][0] < 1.6:
            lines[-1][1].append((start, end))
        else:
            lines.append([y, [(start, end)]])
    groups = defaultdict(list)
    for y, pieces in lines:
        pieces.sort()
        breaks = [(end + start) / 2 for (_, end), (start, _) in zip(pieces, pieces[1:]) if -3 < start - end < 2.5]
        if len(breaks) < len(pieces) - 1:
            continue
        left, right = pieces[0][0], pieces[-1][1]
        same = next((k for k in groups if abs(k[0] - left) < 4 and abs(k[1] - right) < 4), (left, right))
        groups[same].append((y, breaks))
    return groups


def _join_shading(fills):
    """One rectangle for shading that was painted line by line inside a cell.

    The reader sees no border between two touching areas of one colour. That alone is no proof, since
    a shaded table may be painted row by row; it is when the cell beside them runs across the seam.
    """
    by_color = defaultdict(list)
    for fill in sorted(set(fills), key=lambda f: f[1]):
        by_color[fill[4]].append(fill)
    joined = []
    for group in by_color.values():
        done, tall = [], []
        for fill in group:
            x0, y0, x1, y1, color = fill
            for k in range(len(done) - 1, max(-1, len(done) - 60), -1):
                above = done[k]
                touches = abs(above[3] - y0) < 1.5 and abs(above[0] - x0) < 1.5 and abs(above[2] - x1) < 1.5
                if touches and any(o[1] < y0 - 4 and o[3] > y0 + 4 and (abs(o[0] - x1) < 8 or abs(o[2] - x0) < 8) for o in group):
                    done[k] = (above[0], above[1], above[2], y1, color)
                    tall.append(k)
                    break
            else:
                done.append(fill)
        for k in tall:                           # the short lines of text beside it end with the cell too
            _, top, _, bottom, _ = done[k]
            done = [(*f[:3], bottom, f[4]) if abs(f[1] - top) < 1.5 and top < f[3] < bottom - 1.5 else f for f in done]
        joined += done
    return joined
