"""Table reconstruction from rules, shading and text alignment, plus page-to-page stitching."""
from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter, defaultdict

from ..model import Cell, Table
from .headings import CAPTION
from .layout import BULLET, join_words, rows_of

TOL = 3.0


def _merge_rules(rules, tol=1.6, join=3.5):
    """Collapse near-duplicate, overlapping or touching collinear rules."""
    out = []
    for c, a, b in sorted(rules):
        hit = None
        for r in reversed(out):
            if c - r[0] > tol:
                break
            if a <= r[2] + join and b >= r[1] - join:
                hit = r
                break
        if hit:
            hit[1], hit[2] = min(a, hit[1]), max(b, hit[2])
        else:
            out.append([c, a, b])
    # joining can make two earlier rules touch
    changed = True
    while changed:
        changed = False
        for i in range(len(out) - 1, 0, -1):
            for j in range(i - 1, -1, -1):
                if out[i][0] - out[j][0] > tol:
                    break
                if out[i][1] <= out[j][2] + join and out[i][2] >= out[j][1] - join:
                    out[j][1], out[j][2] = min(out[i][1], out[j][1]), max(out[i][2], out[j][2])
                    del out[i]
                    changed = True
                    break
    return out


def _snap(vals, tol):
    vals = sorted(vals)
    groups = [[vals[0]]]
    for v in vals[1:]:
        if v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def _drop_slivers(edges, rules, width, words):
    """Merge edge pairs too close to hold text (double borders, shading inset by cell padding)."""
    length = [0.0] * len(edges)
    for c, a, b in rules:
        length[min(range(len(edges)), key=lambda k: abs(edges[k] - c))] += b - a
    out = [0]
    for k in range(1, len(edges)):
        a = edges[out[-1]]
        if edges[k] - a < width and not any(p > a - 2 and q < edges[k] + 2 for p, q in words):
            if out[-1] != 0 and (length[k] > length[out[-1]] or k == len(edges) - 1):
                out[-1] = k
        else:
            out.append(k)
    return [edges[k] for k in out]


class Lattice:
    __slots__ = ("bbox", "h", "v", "fills")

    def __init__(self, bbox, h, v, fills):
        self.bbox, self.h, self.v, self.fills = bbox, h, v, fills


def _row_borders(bands, nc):
    """Do rules separate single rows (whose cells may wrap), or blocks of several rows?

    bands: for each stretch between two rules, how many cells each of its text lines fills.
    """
    bands = [b for b in bands if b]
    full = [sum(1 for n in b if n >= max(2, nc - 1)) for b in bands]
    return bool(bands) and max(full) < 4 and sum(1 for n in full if n > 1) <= .4 * len(bands)


def _implied_columns(rules, vrules, words):
    """Column borders told by the gaps in row borders.

    Word draws a row border cell by cell, so a table without vertical lines still shows where its
    columns meet: every row border breaks at the same x.
    """
    lines = []                                       # [y, [(a, b), ...]]
    for y, a, b in sorted(rules):
        if b - a < 14:
            continue
        if lines and y - lines[-1][0] < 1.6:
            lines[-1][1].append((a, b))
        else:
            lines.append([y, [(a, b)]])
    groups = defaultdict(list)
    for y, seg in lines:
        seg.sort()
        cuts = [(b + c) / 2 for (_, b), (c, _) in zip(seg, seg[1:]) if -3 < c - b < 2.5]
        if len(cuts) == len(seg) - 1:                # one line from end to end, possibly in pieces
            key = next((k for k in groups if abs(k[0] - seg[0][0]) < 4 and abs(k[1] - seg[-1][1]) < 4), None)
            groups[key or (seg[0][0], seg[-1][1])].append((y, cuts))
    out = []
    near = lambda x, cuts: any(abs(x - c) < 3 for c in cuts)
    for (x0, x1), rows in groups.items():
        if any(x0 - 4 < x < x1 + 4 and p < rows[-1][0] and q > rows[0][0] for x, p, q in vrules):
            continue                                 # drawn columns speak for themselves
        count = Counter()
        for _, cuts in rows:
            for c in cuts:
                count[next((x for x in count if abs(x - c) < 3), c)] += 1
        cols = [x for x, n in count.items() if n >= 4]
        if not cols:
            continue
        add, bands = [], []
        for (ya, ca), (yb, cb) in zip(rows, rows[1:]):
            mid = [w for w in words if ya < w.base < yb + 1 and x0 - 3 < w.x0 < x1]
            if not any(near(x, ca) and near(x, cb) for x in cols):
                continue
            bands.append([len(_segments(r)) for r in rows_of(mid)])
            for x in cols:
                a, b = near(x, ca), near(x, cb)
                if a and b or (a or b) and not any(w.x0 < x - 2 and w.x1 > x + 2 for w in mid):
                    add.append((x, ya, yb))
            add += [(x0, ya, yb), (x1, ya, yb)]
        if _row_borders(bands, len(cols) + 1):
            out += add
    return out


def _join_shading(fills):
    """One rectangle for shading that was painted line by line inside a cell.

    The reader sees no border between two touching areas of one colour. That alone is no proof, since
    a shaded table may be painted row by row; it is when the cell beside them runs across the seam.
    """
    by = defaultdict(list)
    for f in sorted(set(fills), key=lambda f: f[1]):
        by[f[4]].append(f)
    out = []
    for group in by.values():
        done, tall = [], []
        for f in group:
            for k in range(len(done) - 1, max(-1, len(done) - 60), -1):
                q, y = done[k], f[1]
                if abs(q[3] - y) < 1.5 and abs(q[0] - f[0]) < 1.5 and abs(q[2] - f[2]) < 1.5 and any(
                        o[1] < y - 4 and o[3] > y + 4 and (abs(o[0] - f[2]) < 8 or abs(o[2] - f[0]) < 8) for o in group):
                    done[k] = (q[0], q[1], q[2], f[3], f[4])
                    tall.append(k)
                    break
            else:
                done.append(f)
        for k in tall:                          # the short lines of text beside it end with the cell too
            _, a, _, b, _ = done[k]
            done = [(f[0], f[1], f[2], b, f[4]) if abs(f[1] - a) < 1.5 and a < f[3] < b - 1.5 else f for f in done]
        out += done
    return out


def lattices(page) -> list:
    """Connected groups of crossing horizontal and vertical rules."""
    h, v = list(page.hrules), list(page.vrules)
    if len(h) < 4000:
        v += _implied_columns(h, page.vrules, page.words)
    # Shaded cells give edges even when no line is drawn.
    fills = [f for f in page.fills if f[2] - f[0] > 6 and f[3] - f[1] > 6
             # a tall panel with nothing printed on it is background (Word's comment pane), not a cell
             and (f[3] - f[1] < .4 * page.height or any(f[0] <= w.x0 < f[2] and f[1] < w.y1 <= f[3] for w in page.words))]
    if len(fills) <= 3000:
        fills = _join_shading(fills)
        for x0, y0, x1, y1, _ in fills:
            h += [(y0, x0, x1), (y1, x0, x1)]
            v += [(x0, y0, y1), (x1, y0, y1)]
    if not h or not v or len(h) + len(v) > 12000:
        return []
    h, v = _merge_rules(h), _merge_rules(v)
    parent = list(range(len(h) + len(v)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    hy = [r[0] for r in h]
    for j, (x, a, b) in enumerate(v):
        for i in range(bisect_left(hy, a - TOL), len(h)):
            y, c, d = h[i]
            if y > b + TOL:
                break
            if c - TOL <= x <= d + TOL:
                parent[find(i)] = find(len(h) + j)
    groups = {}
    for i in range(len(parent)):
        groups.setdefault(find(i), []).append(i)
    # A redaction bar painted over some rows leaves the table in two pieces; put it back together.
    if page.black and len(groups) > 1:
        def extent(g):
            ex = [(h[i][1], h[i][2], h[i][0], h[i][0]) if i < len(h) else
                  (v[i - len(h)][0], v[i - len(h)][0], v[i - len(h)][1], v[i - len(h)][2]) for i in g]
            return min(e[0] for e in ex), min(e[2] for e in ex), max(e[1] for e in ex), max(e[3] for e in ex)
        ext = {k: extent(g) for k, g in groups.items()}
        for bx in page.black:
            near = [k for k, e in ext.items() if e[2] - e[0] > 60 and e[3] - e[1] > 8 and abs(e[0] - bx[0]) < 6 and abs(e[2] - bx[2]) < 6
                    and e[1] < bx[3] + 6 and e[3] > bx[1] - 6]
            for k in near[1:]:
                if k in groups and near[0] in groups:
                    groups[near[0]] += groups.pop(k)
                    ext[near[0]] = extent(groups[near[0]])
    out = []
    for g in groups.values():
        gh = [h[i] for i in g if i < len(h)]
        gv = [v[i - len(h)] for i in g if i >= len(h)]
        if len(gh) < 2 or len(gv) < 1:
            continue
        bb = (min(min(r[1] for r in gh), min(r[0] for r in gv)), min(min(r[0] for r in gh), min(r[1] for r in gv)),
              max(max(r[2] for r in gh), max(r[0] for r in gv)), max(max(r[0] for r in gh), max(r[2] for r in gv)))
        if bb[2] - bb[0] < 30 or bb[3] - bb[1] < 10:
            continue
        out.append(Lattice(bb, gh, gv, []))
    out.sort(key=lambda t: t.bbox[1])
    return out


def _broken(a, b, vocab):
    """Did a narrow column cut one word in two ('Pharmacokin|etic')?"""
    if not vocab or not a[-1:].isalpha() or not b[:1].islower():
        return False
    x, y = re.search(r"[^\W\d_]+$", a).group().lower(), re.match(r"[^\W\d_]+", b).group().lower()
    return vocab[x + y] > 0 and (vocab[x] == 0 or vocab[y] == 0) and vocab[x + y] >= min(vocab[x], vocab[y])


def _sideways(words, turn):
    """Lines of text that runs up or down the page."""
    up = (words[0].style.angle - turn) % 4 == 1
    cols = []
    for w in sorted(words, key=lambda w: w.x0 if up else -w.x1):
        if cols and min(w.x1, cols[-1][0].x1) - max(w.x0, cols[-1][0].x0) > .5 * (w.x1 - w.x0):
            cols[-1].append(w)
        else:
            cols.append([w])
    return [" ".join(w.text for w in sorted(c, key=lambda w: -w.y1 if up else w.y0)) for c in cols]


def _cell_text(words, vocab=None, side=(), turn=0):
    lines = (_sideways(side, turn) if side else []) + [join_words(r) for r in rows_of(words)]
    s = ""
    for ln in lines:
        if s.endswith("-") and ln[:1].islower() and len(s) > 1 and s[-2].isalpha():
            s += ln            # keep the hyphen: tables are full of real ones
        elif s and _broken(s, ln, vocab):
            s += ln
        else:
            s += (" " if s else "") + ln
    return s


def _split_damaged(rects, bucket, tilted, xs):
    """Redaction deletes cell borders with the text; use the column grid to separate what is left."""
    nr, nb, nt = [], [], []
    for (i, j, r, c), b, q in zip(rects, bucket, tilted):
        edges = xs[j + 1:j + c]
        cols = {bisect_left(xs, (w.x0 + w.x1) / 2) - 1 for w in b}
        clean = sum(1 for w in b if any(w.x0 + 1 < e < w.x1 - 1 for e in edges)) == 0
        if c < 4 or len(cols) < 3 or not clean or any(
                w.glue is False and v.x0 - w.x1 < .5 * w.style.size and bisect_left(xs, w.x0 + 1) != bisect_left(xs, v.x0 + 1)
                for row in rows_of(b) for w, v in zip(row, row[1:])):
            nr.append((i, j, r, c)); nb.append(b); nt.append(q)
            continue
        for k in range(j, j + c):
            nr.append((i, k, r, 1))
            nb.append([w for w in b if xs[k] < (w.x0 + w.x1) / 2 <= xs[k + 1]])
            nt.append([])
    return nr, nb, nt


def from_lattice(lat, words, vocab=None, side=(), turn=0, damaged=False, insets=()):
    """Ruled grid -> Table, or None when the drawing is not a table."""
    x0, y0, x1, y1 = lat.bbox
    hit = lambda w: x0 - 2 <= (w.x0 + w.x1) / 2 <= x1 + 2 and y0 - 2 <= (w.y0 + w.y1) / 2 <= y1 + 2
    inside, side = [w for w in words if hit(w)], [w for w in side if hit(w)]
    if not inside and not insets:
        return None, []
    xs = _snap([r[0] for r in lat.v] + [x0, x1], 3)
    ys = _snap([r[0] for r in lat.h] + [y0, y1], 2.5)
    xs = _drop_slivers(xs, lat.v, 11, [(w.x0, w.x1) for w in inside])
    ys = _drop_slivers(ys, lat.h, 4.5, ())
    nr, nc = len(ys) - 1, len(xs) - 1
    if nr < 1 or nc < 1 or nr * nc < 2 or nr * nc > 60000 or nc > 80:
        return None, inside
    # Which borders exist between neighbouring grid slots?
    right = [[False] * nc for _ in range(nr)]
    below = [[False] * nc for _ in range(nr)]
    for x, a, b in lat.v:
        j = min(range(len(xs)), key=lambda k: abs(xs[k] - x)) - 1
        if 0 <= j < nc:
            for i in range(nr):
                if min(b, ys[i + 1]) - max(a, ys[i]) > .5 * (ys[i + 1] - ys[i]):
                    right[i][j] = True
    for y, a, b in lat.h:
        i = min(range(len(ys)), key=lambda k: abs(ys[k] - y)) - 1
        if 0 <= i < nr:
            for j in range(nc):
                if min(b, xs[j + 1]) - max(a, xs[j]) > .5 * (xs[j + 1] - xs[j]):
                    below[i][j] = True
    used = [[False] * nc for _ in range(nr)]
    rects = []
    for i in range(nr):
        for j in range(nc):
            if used[i][j]:
                continue
            c = 1
            while j + c < nc and not right[i][j + c - 1] and not used[i][j + c]:
                c += 1
            r = 1
            while i + r < nr and not any(below[i + r - 1][k] or used[i + r][k] for k in range(j, j + c)) \
                    and not any(right[i + r][k] for k in range(j, j + c - 1)):
                r += 1
            for a in range(i, i + r):
                for k in range(j, j + c):
                    used[a][k] = True
            rects.append((i, j, r, c))
    if len(rects) < 2:
        return None, inside
    slot = {}
    for n, (i, j, r, c) in enumerate(rects):
        for a in range(i, i + r):
            for k in range(j, j + c):
                slot[a, k] = n
    bucket = [[] for _ in rects]
    for w in inside:
        cx, cy = (w.x0 + w.x1) / 2, w.base - .3 * w.style.size
        j = min(max(bisect_left(xs, cx) - 1, 0), nc - 1)
        # a word that starts in a cell belongs there even if it overflows
        js = min(max(bisect_left(xs, w.x0 + 1) - 1, 0), nc - 1)
        i = min(max(bisect_left(ys, cy) - 1, 0), nr - 1)
        if js < j and w.x1 - w.x0 > xs[j] - xs[js]:
            j = js
        bucket[slot[i, j]].append(w)
    tilted = [[] for _ in rects]
    for w in side:
        j = min(max(bisect_left(xs, (w.x0 + w.x1) / 2) - 1, 0), nc - 1)
        i = min(max(bisect_left(ys, (w.y0 + w.y1) / 2) - 1, 0), nr - 1)
        tilted[slot[i, j]].append(w)
    if damaged:
        rects, bucket, tilted = _split_damaged(rects, bucket, tilted, xs)
    # Journal tables often have one vertical rule or none that reaches across: the drawn grid is
    # then much coarser than the text it holds, and the text alignment is the better witness.
    tall = max(len(rows_of(b)) for b in bucket)
    open_sides = all(min(abs(r[0] - x0), abs(r[0] - x1)) > 3 for r in lat.v)
    if tall >= (2 if open_sides else 3) and nr <= 6 and len(rects) <= 24 and len(inside) >= 6:
        rows = rows_of(inside)
        multi = sum(1 for r in rows if len(_segments(r)) > 1)
        if multi >= .7 * len(rows):
            t = from_text(inside, x0 - 1, x1 + 1, sorted(r[0] for r in lat.h if r[2] - r[1] > .6 * (x1 - x0)), "rules", 2, side, turn)
            if t is not None and t.n_rows > nr and (t.n_cols > nc or open_sides and t.n_cols == nc):
                t.bbox = tuple(lat.bbox)
                return t, inside
    cells = [Cell(i, j, _cell_text(b, vocab, q, turn), r, c) for (i, j, r, c), b, q in zip(rects, bucket, tilted)]
    placed = 0
    for bb, text in insets:                   # tables drawn inside a cell
        cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
        for c in cells:
            if xs[c.col] <= cx <= xs[c.col + c.colspan] and ys[c.row] <= cy <= ys[c.row + c.rowspan]:
                c.raw = (c.raw + " " + text).strip()
                placed += 1
                break
    filled = sum(1 for c in cells if c.raw)
    blank_form = nc > 1 and all(c.raw for c in cells if c.row == 0)
    if filled < 2 or filled < .12 * len(cells) and len(cells) > 12 and not blank_form:
        return None, inside
    bold = [all(w.style.bold for w in b) if b else None for b in bucket]
    t = _tidy(cells, nr, nc, xs, ys, bold)
    if t is None or t.n_rows * t.n_cols < 2 or (t.n_rows == 1 and t.n_cols == 1):
        return None, inside
    if t.n_cols < 2 and not placed:
        return None, inside            # a boxed paragraph
    t.bbox = tuple(lat.bbox)
    t.method = "ruled"
    # Rows the author separated only by spacing (rules between columns only).
    if t.n_rows <= 2:
        t = _split_open_rows(t, cells, rects, bucket, xs, ys, nc) or t
    return t, inside


def _split_open_rows(t, cells, rects, bucket, xs, ys, nc):
    """A grid whose body is one tall row: split it by the text baselines of its columns."""
    tall = [k for k, (i, j, r, c) in enumerate(rects) if i + r == len(ys) - 1]
    if len(tall) < 3 or any(rects[k][3] != 1 for k in tall):
        return None
    rows = [[r[0].base for r in rows_of(bucket[k])] for k in tall]
    n = {len(r) for r in rows if r}
    if len(n) != 1 or n.pop() < 3 or sum(1 for r in rows if r) < 3:
        return None
    ref = next(r for r in rows if r)
    if any(r and any(abs(a - b) > 3 for a, b in zip(r, ref)) for r in rows):
        return None
    top = min(rects[k][0] for k in tall)
    out = [c for k, c in enumerate(cells) if k not in tall]
    for k in tall:
        for m, r in enumerate(rows_of(bucket[k])):
            out.append(Cell(top + m, rects[k][1], join_words(r)))
        if not bucket[k]:
            out += [Cell(top + m, rects[k][1], "") for m in range(len(ref))]
    nt = _tidy(out, top + len(ref), nc, xs, None, None)
    nt.bbox, nt.method = t.bbox, t.method
    return nt


def _tidy(cells, nr, nc, xs, ys, bold):
    """Drop grid lines that separate nothing (double borders, frame gaps, drawing noise)."""
    rowfree = [True] * nr
    colfree = [True] * nc
    for c in cells:
        if c.raw:
            # a row/column is needed if some filled cell starts there
            rowfree[c.row] = False
            colfree[c.col] = False
    if ys is not None:
        for i in range(nr):
            if rowfree[i] and ys[i + 1] - ys[i] > 7 and any(c.row == i and c.rowspan == 1 for c in cells):
                rowfree[i] = False       # an empty row someone meant to be filled in
    for j in range(nc):
        if colfree[j] and xs[j + 1] - xs[j] > 9 and any(c.col == j and c.colspan == 1 for c in cells):
            colfree[j] = False
    rmap, cmap, k = [], [], 0
    for f in rowfree:
        rmap.append(k)
        k += not f
    NR = k
    rmap.append(k)
    k = 0
    for f in colfree:
        cmap.append(k)
        k += not f
    NC = k
    cmap.append(k)
    out, hb = [], {}
    for n, c in enumerate(cells):
        r0, r1, c0, c1 = rmap[c.row], rmap[c.row + c.rowspan], cmap[c.col], cmap[c.col + c.colspan]
        if r1 <= r0 or c1 <= c0:
            if not c.raw:
                continue
            r1, c1 = max(r1, r0 + 1), max(c1, c0 + 1)
        out.append(Cell(r0, c0, c.raw, r1 - r0, c1 - c0))
        if bold is not None and bold[n] is not None:
            hb.setdefault(r0, []).append(bold[n])
    if not out:
        return None
    t = Table(0, (), NR, NC, out)
    # Header rows: rows covered by a spanning first cell, or leading all-bold rows.
    head = 1
    first = next((c for c in out if c.row == 0 and c.col == 0), None)
    if first and first.rowspan > 1 and first.rowspan < NR and any(c.colspan > 1 and c.row == 0 for c in out):
        head = first.rowspan
    while head < min(NR - 1, 5) and any(c.row < head and c.row + c.rowspan > head for c in out):
        head += 1
    b = 0
    while b < NR - 1 and b < 5 and hb.get(b) and all(hb[b]):
        b += 1
    if b > head and b < NR / 2:
        head = b
    t.header_rows = head
    t.xs = [xs[j] for j in range(nc) if not colfree[j]] + [xs[-1]]
    return t


# ---- tables without vertical rules --------------------------------------------

NUMERIC = re.compile(r"^[-+−–±(<>≤≥~$€£]*\d[\d.,:%)*†‡]*$|^[-–—]$|^n/?a$|^x$", re.I)


def _segments(row, em=.85):
    """Cells of a text row: words closer than about one em stay together, numbers split sooner."""
    segs, cur = [], [row[0]]
    for w in row[1:]:
        g = w.x0 - max(q.x1 for q in cur)
        if g > max(em * w.style.size, 4.5) or g > .4 * w.style.size and NUMERIC.match(w.text) and NUMERIC.match(cur[-1].text):
            segs.append(cur)
            cur = [w]
        else:
            cur.append(w)
    segs.append(cur)
    return segs


def _columns(seg_rows, x0, x1):
    """Separator positions voted for by the rows' white space."""
    n = int(x1 - x0) + 3
    cover = [0] * n
    multi = [s for s in seg_rows if len(s) > 1]
    if len(multi) < 2:
        return []
    for segs in multi:
        for s in segs:
            for x in range(max(0, int(s[0].x0 - x0)), min(n, int(max(w.x1 for w in s) - x0) + 1)):
                cover[x] += 1
    limit = .12 * len(multi)
    seps, x = [], 0
    while x < n:
        if cover[x] <= limit:
            s = x
            while x < n and cover[x] <= limit:
                x += 1
            if s > 0 and x < n and x - s >= 3:
                m = min(cover[s:x])
                run = [k for k in range(s, x) if cover[k] == m]
                seps.append(x0 + (run[0] + run[-1]) / 2)
        x += 1
    return seps


def from_text(words, x0, x1, hlines=(), method="rules", min_cols=2, side=(), turn=0, whole=True):
    """Region with aligned text -> Table."""
    rows = rows_of(words)
    segs = [_segments(r) for r in rows]
    seps = _columns(segs, x0, x1)
    nc = len(seps) + 1
    if nc < min_cols:
        return None
    xs = [x0] + seps + [x1]
    grid = []
    for r, sg in zip(rows, segs):
        cells = []
        for s in sg:
            a, b = s[0].x0, max(w.x1 for w in s)
            c0 = max(0, bisect_left(xs, a + 1.5) - 1)
            c1 = min(nc - 1, max(c0, bisect_left(xs, b - 1.5) - 1))
            if c1 > c0 and len(s) > 1:
                # text bridging a separator: one spanning cell only if it really has no gap there
                cur, parts = [s[0]], []
                for w in s[1:]:
                    if any(cur[-1].x1 <= g + 1 <= w.x0 + 2 for g in seps) and w.x0 - cur[-1].x1 > .45 * w.style.size:
                        parts.append(cur)
                        cur = [w]
                    else:
                        cur.append(w)
                parts.append(cur)
                if len(parts) > 1:
                    for q in parts:
                        d0 = max(0, bisect_left(xs, q[0].x0 + 1.5) - 1)
                        d1 = min(nc - 1, max(d0, bisect_left(xs, q[-1].x1 - 1.5) - 1))
                        cells.append([d0, d1, q])
                    continue
            cells.append([c0, c1, s])
        grid.append([r[0].base, max(w.style.size for w in r), cells])
    band = lambda y: bisect_left(edges, y)
    edges, one_row = sorted(hlines), False
    if len(edges) >= 5 and whole:                 # (redaction bars wipe out some of the rules)
        # Are the rules row borders? Then each band is one row, however its cells wrap.
        bands = defaultdict(list)
        for base, _, cells in grid:
            bands[band(base - 1)].append(len(cells))
        one_row = _row_borders(bands.values(), nc)
    # Wrapped lines: a row that leaves the key column empty and sits tight below continues the row above.
    gaps = sorted(b[0] - a[0] for a, b in zip(grid, grid[1:]))
    out = []
    for k, (base, size, cells) in enumerate(grid):
        cont = False
        if out:
            pb, _ps, pc = out[-1][0], out[-1][1], out[-1][2]
            tight = base - pb < 1.45 * size
            ruled = any(pb < y < base - .3 * size for y in hlines)
            has_key = any(c[0] == 0 for c in cells)
            prev_cols = {c[0] for c in pc}
            # Without extra row spacing, only a sparse or mid-sentence row can be a wrap: a full row
            # with a blank key is a new row of the same group.
            cont = tight and not ruled and not has_key and all(c[0] in prev_cols for c in cells) and \
                (gaps[-1] > 1.12 * gaps[0] and base - pb < 1.08 * gaps[0] or len(cells) < max(2, nc - 1) or
                 all(c[2][0].text[:1].islower() for c in cells))
            if not cont and tight and not ruled and has_key and pc[0][0] == 0 and len(cells) < max(2, len(pc)) and \
                    pc[0][2][-1].text.endswith("-") and cells[0][2][0].text[:1].islower():
                cont = True                          # "Life-" / "threatening"
            # wrapped key column: more than one line gap size exists and this one is the tight kind
            if not cont and tight and not ruled and has_key and gaps[-1] > 1.3 * gaps[0] and base - pb < 1.1 * gaps[0] \
                    and all(c[0] in prev_cols for c in cells) and len(cells) < max(2, len(pc)):
                cont = True
            if one_row:
                cont = band(base - 1) == band(pb - 1)
        if cont:
            out[-1][0] = base
            for c0, c1, s in cells:
                hit = next((c for c in out[-1][2] if c[0] == c0), None)
                if hit is None:
                    out[-1][2].append([c0, c1, list(s)])
                    continue
                hit[1] = max(hit[1], c1)
                hit[2] = hit[2] + s
        else:
            out.append([base, size, [list(c) for c in cells]])
    cells, bold = [], []
    if side:                                  # rotated column heads sit above their columns
        mid = [[] for _ in range(nc)]
        for w in side:
            mid[min(max(bisect_left(xs, (w.x0 + w.x1) / 2) - 1, 0), nc - 1)].append(w)
        low = max(w.y1 for w in side)
        k = 0
        while k < len(out) and out[k][0] <= low + 2:
            k += 1
        if k <= 1:
            flat = {c[0]: _cell_text(c[2]) for q in out[:k] for c in q[2]}
            for j in range(nc):
                cells.append(Cell(0, j, _cell_text([], None, mid[j], turn) if mid[j] else flat.get(j, "")))
                bold.append(True if cells[-1].raw else None)
            out = [None] + out[k:]
    for i, row in enumerate(out):
        if row is None:
            continue
        cs, nxt = row[2], 0
        for c0, c1, s in sorted(cs, key=lambda c: c[0]):
            for j in range(nxt, c0):
                cells.append(Cell(i, j, ""))
                bold.append(None)
            if c0 < nxt:                      # two segments in one slot
                last = next(c for c in reversed(cells) if c.raw)
                last.raw += " " + _cell_text(s)
                continue
            cells.append(Cell(i, c0, _cell_text(s), 1, c1 - c0 + 1))
            bold.append(all(w.style.bold for w in s))
            nxt = c1 + 1
        for j in range(nxt, nc):
            cells.append(Cell(i, j, ""))
            bold.append(None)
    if len(out) < 2:
        return None
    t = _tidy(cells, len(out), nc, xs, None, bold)
    if t is None or t.n_cols < min_cols:
        return None
    if t.n_cols == 2 and all(c.col or not c.text or BULLET.match(c.text) for c in t.cells):
        return None                         # a bulleted list
    if hlines:
        # everything above the second rule is header
        inner = sorted(hlines)[1:-1]
        if inner:
            k = sum(1 for r in out if r is None or r[0] < inner[0] + 1)
            if 0 < k < len(out) / 2 + 1 and k < len(out):
                t.header_rows = k
    t.method = method
    t.starts = {}
    for _, _, cs in filter(None, out):
        for c0, c1, sgm in cs:
            t.starts[c0] = min(t.starts.get(c0, 1e9), sgm[0].x0)
    t.bbox = (min(w.x0 for w in words), min(w.y0 for w in words), max(w.x1 for w in words), max(w.y1 for w in words))
    return t


def highlighted_row(page, bb):
    """Is this shaded strip one row of a table that has only horizontal rules?"""
    if any(bb[1] - 2 < v[1] and v[2] < bb[3] + 2 and bb[0] - 2 < v[0] < bb[2] + 2 for v in page.vrules):
        return False
    wide = [r[0] for r in _merge_rules(page.hrules) if abs(r[1] - bb[0]) < 8 and abs(r[2] - bb[2]) < 8]
    return any(y < bb[1] - 6 for y in wide) and len(wide) > 2


def ruled_regions(page, words, taken):
    """Spans between horizontal rules of equal extent (journal-style tables)."""
    rules = [r for r in _merge_rules(page.hrules) if r[2] - r[1] > 60 and
             not any(t[1] - 3 < r[0] < t[3] + 3 and t[0] - 3 < (r[1] + r[2]) / 2 < t[2] + 3 for t in taken)]
    used, out = set(), []
    for i, r in enumerate(rules):
        if i in used:
            continue
        grp, foot = [i], []
        for j in range(i + 1, len(rules)):
            q = rules[j]
            if j in used or abs(q[1] - r[1]) > 4 or abs(q[2] - r[2]) > 4:
                continue
            y0 = rules[grp[-1]][0]
            mid = [w for w in words if y0 < w.base < q[0] + 2 and r[1] - 4 < (w.x0 + w.x1) / 2 < r[2] + 4]
            if mid:
                rows = rows_of(mid)
                multi = sum(1 for z in rows if len(_segments(z)) > 1)
                cap = next((k for k, z in enumerate(rows) if CAPTION.match(join_words(z))), None)
                if cap is not None and grp[1:]:     # the next table begins here; this one has no rule at its foot
                    rows = rows[:cap]
                    if len(rows) > 1 and sum(1 for z in rows if len(_segments(z)) > 1) >= .7 * len(rows):
                        foot = [max(w.y1 for w in rows[-1]) + 1]
                    break
                if multi < .5 * len(rows) or q[0] - y0 > .85 * page.height:
                    break
            grp.append(j)
        if len(grp) < 2:
            continue
        ys = [rules[k][0] for k in grp] + foot
        inside = [w for w in words if ys[0] < w.base < ys[-1] + 2 and r[1] - 6 < (w.x0 + w.x1) / 2 < r[2] + 6]
        if len(inside) < 4:
            continue
        t = from_text(inside, min(r[1], min(w.x0 for w in inside)) - 1, max(r[2], max(w.x1 for w in inside)) + 1, ys, "rules", 2,
                      [w for w in page.side if ys[0] - 2 < w.y0 and w.y1 < ys[-1] and r[1] - 6 < w.x0 < r[2] + 6], page.turn, not page.black)
        if t is not None and t.n_cols == 2 and sum(1 for c in t.cells if c.col == 0 and re.match(r"^\d+(\.\d+)+\.?$", c.raw)) >= .5 * t.n_rows:
            continue                        # numbered headings between rules
        if t is None or len(grp) < 3 and t.n_cols < 3:
            continue
        t.bbox = (r[1], ys[0], r[2], ys[-1])
        used.update(grp)
        used.update(k for k, q in enumerate(rules) if ys[0] <= q[0] <= ys[-1] and q[1] > r[1] - 4 and q[2] < r[2] + 4)
        ids = set(map(id, inside))
        words = [w for w in words if id(w) not in ids]
        out.append((t, inside))
    return out


def _spaced_regions(rows):
    """Tables without rules whose cells are centred or set to the right: found by the white space all rows share."""
    segs = [_segments(r, 1.25) for r in rows]
    out, i = [], 0
    while i < len(rows):
        if not _tabular(segs[i]):
            i += 1
            continue
        last, j = i, i + 1
        while j < len(rows) and j - last < 4:
            size = rows[j][0].style.size
            if rows[j][0].base - rows[j - 1][0].base > 2.6 * size or CAPTION.match(join_words(rows[j])):
                break
            if _tabular(segs[j]):
                last = j
            j += 1
        block, sg = rows[i:last + 1], segs[i:last + 1]
        full = [s for s in sg if len(s) >= 3]
        if len(full) >= 5 and len(full) >= .5 * len(block):
            ws = [w for r in block for w in r]
            x0, x1 = min(w.x0 for w in ws) - 1, max(w.x1 for w in ws) + 1
            edges = [x0, *_columns(sg, x0, x1), x1]
            slot = lambda s: bisect_left(edges, (s[0].x0 + max(w.x1 for w in s)) / 2)
            fits = sum(1 for s in full if len({slot(c) for c in s}) == len(s))
            numbers = sum(1 for s in full for c in s if NUMERIC.match(c[0].text))
            typical = sorted(map(len, full))[len(full) // 2]          # formulas and plots scatter over far more columns
            if 4 <= len(edges) <= typical + 3 and fits >= .85 * len(full) and numbers >= .4 * sum(map(len, full)):
                t = from_text(ws, x0, x1, (), "aligned", 3)
                if t is not None:
                    out.append((t, ws))
        i = last + 1
    return out


def aligned_regions(page, words, gutters=()):
    """Runs of rows whose text lines up in columns, with no rules at all."""
    rows = rows_of(words)
    if len(rows) < 3 or gutters:
        return []
    found = _spaced_regions(rows)
    if found:
        used = {id(w) for _, ws in found for w in ws}
        return found + aligned_regions(page, [w for w in words if id(w) not in used], gutters)
    segs = [_segments(r, 1.25) for r in rows]
    out, i = [], 0
    while i < len(rows):
        if not _tabular(segs[i]):
            i += 1
            continue
        starts = [s[0].x0 for s in segs[i]]
        j, last, multi, miss = i + 1, i, 1, 0
        while j < len(rows):
            gap = rows[j][0].base - rows[j - 1][0].base
            size = rows[j][0].style.size
            if gap > 3.2 * size:
                break
            st = [s[0].x0 for s in segs[j]]
            hits = sum(1 for x in st if any(abs(x - y) < 4 for y in starts))
            if len(st) > 1 and hits >= max(2, len(st) - 1) and _tabular(segs[j]):
                multi += 1
                last, miss = j, 0
                if len(st) > len(starts):
                    starts = st
            elif len(st) >= 1 and hits == len(st) and segs[j][0][0].x0 > starts[0] + 8 and \
                    max(w.x1 for w in rows[j]) < page.width:
                last = j               # wrapped cell
            else:
                miss += 1
                break
            j += 1
        # the page may open in the middle of a wrapped row
        up = i
        while up > 0 and len(segs[up - 1]) < len(starts) and rows[up][0].base - rows[up - 1][0].base < 1.6 * rows[up][0].style.size \
                and all(any(abs(q[0].x0 - y) < 4 for y in starts[1:]) for q in segs[up - 1]):
            up -= 1
        block = rows[up:last + 1]
        nc = len(starts)
        if multi >= (3 if nc >= 3 else 5) and multi >= .3 * len(block):
            ws = [w for r in block for w in r]
            x0, x1 = min(w.x0 for w in ws) - 1, max(w.x1 for w in ws) + 1
            t = from_text(ws, x0, x1, (), "aligned", 2)
            if t is not None and (t.n_cols >= 3 or _glossary(t)):
                out.append((t, ws))
                i = last + 1
                continue
        i += 1
    return out


def _tabular(segs):
    if len(segs) < 2:
        return False
    head = segs[0]
    if len(head) == 1 and (BULLET.match(head[0].text) or re.match(r"^\(?\w{1,3}[.)]$|^\d+(\.\d+)*\.?$", head[0].text)) and len(segs) == 2:
        return False                    # list item or numbered heading
    return not any(re.search(r"\.{4,}|(\. ){3,}|…", w.text) for s in segs for w in s)


def _glossary(t):
    """Two aligned columns are a table only if the left one holds short keys."""
    keys = [c.text for c in t.cells if c.col == 0 and c.colspan == 1]
    ks = [k for k in keys if k]
    return len(ks) >= 4 and sum(len(k) for k in ks) / len(ks) < 28 and not any(re.search(r"\.{4,}", c.text) for c in t.cells)


# ---- stitching ------------------------------------------------------------------

def _row_texts(t, n):
    g = t.grid
    return [tuple(" ".join(c.lower().split()) for c in g[i]) for i in range(min(n, t.n_rows))]


def _remap(t, xs):
    """Re-express t's columns on the finer edge list xs."""
    m = [min(range(len(xs)), key=lambda k: abs(xs[k] - x)) for x in t.xs]
    for c in t.cells:
        a, b = m[c.col], m[c.col + c.colspan]
        c.col, c.colspan = a, max(1, b - a)
    t.xs, t.n_cols = list(xs), len(xs) - 1


def _header_plus(a, b):
    """b's first row is a's header with the tail of a cut row glued on -> {col: tail}"""
    ha = {c.col: c for c in a.cells if c.row == 0 and c.raw}
    hb = {c.col: c for c in b.cells if c.row == 0 and c.raw}
    if not ha or set(ha) != set(hb) or any(not hb[k].raw.startswith(ha[k].raw) for k in ha):
        return None
    return {k: hb[k].raw[len(ha[k].raw):].strip() for k in ha}


def _same_header(a, b):
    """Rows of b that repeat a's header, even if the page break changed how its rows were cut."""
    def bag(t, n):
        return sorted(w.lower() for c in t.cells if c.row < n for w in c.raw.split())
    for h in range(min(a.header_rows, a.n_rows - 1, 6), 0, -1):
        want = bag(a, h)
        if len(want) < 3:
            continue
        for k in range(1, min(b.n_rows, 8)):
            if bag(b, k) == want and not any(c.row < k < c.row + c.rowspan for c in b.cells):
                return k
    return 0


def can_stitch(a, b) -> bool:
    """Does table b continue table a from the page before?"""
    if not getattr(a, "xs", None) or not getattr(b, "xs", None):
        return False
    same_header = _row_texts(a, 1) == _row_texts(b, 1) and any(_row_texts(a, 1)[0])
    if a.n_cols == b.n_cols and (same_header or _header_plus(a, b) is not None):
        return True
    if (a.method == "ruled") != (b.method == "ruled"):
        return False
    wa, wb = a.xs[-1] - a.xs[0], b.xs[-1] - b.xs[0]
    if abs(wa - wb) > 6:
        return False
    # odd/even page margins may shift the whole table sideways
    d = b.xs[0] - a.xs[0]
    if a.method != "ruled":
        sa, sb = getattr(a, "starts", {}), getattr(b, "starts", {})
        return a.n_cols == b.n_cols and sum(1 for k in sb if k in sa and abs(sb[k] - d - sa[k]) < 4) >= max(2, len(sb) - 1)
    fine, coarse = (a, b) if a.n_cols >= b.n_cols else (b, a)
    s = d if fine is a else -d
    return all(min(abs(x - s - y) for y in fine.xs) < 4 for x in coarse.xs)


def stitch(a, b):
    """Append b's rows to a, dropping b's repeated header and healing a row cut by the page break."""
    d = b.xs[0] - a.xs[0]
    b.xs = [x - d for x in b.xs]
    if a.n_cols != b.n_cols:
        if a.n_cols > b.n_cols:
            _remap(b, a.xs)
        else:
            _remap(a, b.xs)
    tail = None if a.method == "ruled" else _header_plus(a, b)
    if tail and any(tail.values()):
        end = {c.col: c for c in a.cells if c.row + c.rowspan == a.n_rows}
        for c in b.cells:
            if c.row == 0 and tail.get(c.col):
                c.raw = c.raw[:-len(tail[c.col])].strip()
                end[c.col].raw = (end[c.col].raw + " " + tail[c.col]).strip()
    skip = 0
    ra, rb = _row_texts(a, 6), _row_texts(b, 6)
    while skip < min(len(ra), len(rb), b.n_rows - 1) and ra[skip] == rb[skip] and any(ra[skip]):
        skip += 1
    skip = max(skip, _same_header(a, b))
    if skip:
        a.header_rows = max(1, min(skip, a.n_rows - 1)) if skip > a.header_rows else a.header_rows
    body = [c for c in b.cells if c.row >= skip]
    n = a.n_rows
    # A row split by the break: its key cell is empty and its text runs on mid-sentence.
    first = {c.col: c for c in body if c.row == skip and c.rowspan == 1}
    last = {c.col: c for c in a.cells if c.row + c.rowspan == n}
    blanks = sum(1 for c in first.values() if not c.raw)
    heal = (0 in first and 0 in last and last[0].raw and set(first) == set(last) and 0 < blanks < len(first) and
            (not first[0].raw or 2 * blanks >= len(first)) and
            all(not c.raw or (last[k].raw and (c.raw[:1].islower() or last[k].raw[-1:] in ",;-(" or c.raw.isdigit() and blanks == len(first) - 1 > 2)) for k, c in first.items()))
    if heal:
        for k, c in first.items():
            if c.raw:
                last[k].raw += " " + c.raw
        body = [c for c in body if c.row != skip]
        skip += 1
    for c in body:
        c.row += n - skip
        a.cells.append(c)
    a.n_rows = n + b.n_rows - skip
    a.pages += b.pages
    a.regions += b.regions


def flatten(t):
    """One-line form of a nested table: cells split by |, rows by ;"""
    rows = {}
    for c in sorted(t.cells, key=lambda c: (c.row, c.col)):
        rows.setdefault(c.row, []).append(c.raw)
    return "; ".join(" | ".join(r) for r in rows.values() if any(r))
