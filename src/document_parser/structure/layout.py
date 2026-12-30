"""Words -> lines -> columns. Also finds running headers and footers."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from ..model import SUP_OFF, SUP_ON


class Line:
    __slots__ = ("words", "x0", "y0", "x1", "y1", "base", "size", "bold", "italic", "color",
                 "underline", "text", "page", "hyphen", "role", "col")

    def __init__(self, words, page):
        self.words, self.page = words, page
        self.x0 = words[0].x0
        self.x1 = max(w.x1 for w in words)
        main = [w for w in words if not w.sup] or words
        n = Counter()
        bold = ital = tot = 0
        for w in main:
            k = len(w.text)
            n[(w.style.size, w.style.color, w.base)] += k
            tot += k
            bold += k * w.style.bold
            ital += k * w.style.italic
        (self.size, self.color, self.base), _ = n.most_common(1)[0]
        big = max(w.style.size for w in main)
        if self.size < big <= 1.6 * self.size and all(w.text.upper() == w.text for w in main):
            self.size = big                    # SMALL CAPS set as two sizes
        self.y0 = self.base - .8 * self.size
        self.y1 = self.base + .22 * self.size
        self.bold, self.italic = bold > .85 * tot, ital > .85 * tot
        self.underline = False
        self.text = join_words(words)
        self.hyphen = words[-1].text.endswith("-")
        self.role = None
        self.col = 0

    def __repr__(self):
        return f"L(p{self.page} {self.x0:.0f},{self.y0:.0f} s{self.size} {self.text[:50]!r})"


def rows_of(words) -> list:
    """Group words that share a baseline; attaches super/subscripts to the row they belong to."""
    if not words:
        return []
    words = sorted(words, key=lambda w: (w.base, w.x0))
    rows, cur = [], [words[0]]
    for w in words[1:]:
        if w.base - cur[-1].base <= .18 * max(w.style.size, 4):
            cur.append(w)
        else:
            rows.append(cur)
            cur = [w]
    rows.append(cur)
    out = []
    for r in rows:
        r.sort(key=lambda w: w.x0)
        out.append(r)
    # Fold small raised/lowered fragments into the neighbouring row they touch.
    merged = [False] * len(out)
    for i, r in enumerate(out):
        small = min(w.style.size for w in r)
        for j in (i + 1, i - 1, i + 2):
            if not 0 <= j < len(out) or merged[j]:
                continue
            q = out[j]
            if max(h.style.size for h in q) <= 1.15 * small and not any(h.sup for h in q):
                continue                       # nothing here a smaller word could attach to
            keep = []
            for w in r:
                host = None
                for h in q:
                    if h.sup and abs(w.base - h.base) < .12 * h.style.size and -.35 * h.style.size < w.x0 - h.x1 < .2 * h.style.size:
                        host = h               # second glyph of an exponent such as −6
                        break
                    if h.style.size > 1.15 * w.style.size and abs(w.base - h.base) < .6 * h.style.size \
                            and -.35 * h.style.size < w.x0 - h.x1 < .35 * h.style.size:
                        host = h
                        break
                if host is None:
                    # word following an already attached superscript, or preceding its host (e.g. "aText")
                    host = next((h for h in q if h.style.size > 1.15 * w.style.size and
                                 abs(w.base - h.base) < .6 * h.style.size and
                                 -.3 * h.style.size < h.x0 - w.x1 < .35 * h.style.size), None)
                if host is not None:
                    w.sup = host.sup or w.base < host.base - .1 * host.style.size
                    q.append(w)
                else:
                    keep.append(w)
            if len(keep) != len(r):
                q.sort(key=lambda w: w.x0)
                r[:] = keep
            if not r:
                merged[i] = True
                break
    return [r for r in out if r]


def find_gutters(rows, x0, x1, min_gap=7.0, prose=.35) -> list:
    """x positions of column gutters shared by the prose rows of a region."""
    width = x1 - x0
    if width < 200 or len(rows) < 6:
        return []
    n = int(width) + 2
    # Columns need not share baselines, so count rows on each side of x separately.
    left, right, cross = [0] * n, [0] * n, [0] * n
    for r in rows:
        segs = []
        for w in r:
            if segs and w.x0 - segs[-1][1] < min_gap:
                segs[-1][1] = max(segs[-1][1], w.x1)
            else:
                segs.append([w.x0, w.x1])
        for a, b in segs:
            for x in range(max(0, int(a - x0)), min(n, int(b - x0) + 1)):
                cross[x] += 1
        for x in range(min(n, int(segs[0][1] - x0) + 1), n):
            left[x] += 1
        for x in range(0, max(0, min(n, int(segs[-1][0] - x0)))):
            right[x] += 1
    gap = [min(a, b) for a, b in zip(left, right)]
    lo, hi = int(.18 * width), int(.82 * width)
    best = []
    x = lo
    while x < hi:
        # a gutter is a run where many rows have text on both sides and few cross it
        def ok(x):
            return cross[x] <= .45 * gap[x] and gap[x] >= 5
        if ok(x):
            s = x
            while x < hi and ok(x):
                x += 1
            if x - s >= min_gap - 3:
                m = max(range(s, x), key=lambda k: (gap[k] - cross[k], -abs(k - (s + x) / 2)))
                run = [k for k in range(s, x) if gap[k] - cross[k] == gap[m] - cross[m]]
                best.append(x0 + run[len(run) // 2] + .5)
        x += 1
    out = []
    edges = [x0] + best + [x1]
    for i, g in enumerate(best):
        # Both sides must read like prose, not like a label column plus values.
        L = [sum(w.x1 - w.x0 for w in r if w.x1 <= g and w.x0 >= edges[i] - 1) for r in rows]
        Rr = [sum(w.x1 - w.x0 for w in r if w.x0 >= g and w.x1 <= edges[i + 2] + 1) for r in rows]
        for side, w in ((L, g - edges[i]), (Rr, edges[i + 2] - g)):
            full = sum(1 for v in side if v > .62 * w)
            some = sum(1 for v in side if v > 0)
            if full < 4 or full < prose * some:
                break
        else:
            out.append(g)
    return out


def find_columns(rows, x0, x1) -> tuple:
    """(gutters, region): region is None for the whole page, or the (top, bottom) baselines between
    which the page has columns, as on a first page where title and abstract run across both."""
    g = find_gutters(rows, x0, x1)
    width = x1 - x0
    if g or width < 200 or len(rows) < 12:
        return g, None
    segs = []
    for r in rows:
        s = []
        for w in r:
            if s and w.x0 - s[-1][1] < 7:
                s[-1][1] = max(s[-1][1], w.x1)
            else:
                s.append([w.x0, w.x1])
        segs.append(s)
    best = (6.0, 0, 0)
    for k in range(9):
        x = x0 + width * (.34 + .04 * k)
        run, start = 0.0, 0
        for i, s in enumerate(segs):
            across = any(a < x - 1 and b > x + 1 for a, b in s)
            run += -1.5 if across else 1 if s[0][0] < x < s[-1][1] else .5
            if run <= 0:
                run, start = 0.0, i + 1
            elif run > best[0]:
                best = (run, start, i + 1)
    _, a, b = best
    if b - a < 12:
        return [], None
    # the region begins and ends with text that keeps to the columns
    part = rows[a:b]
    g = find_gutters(part, x0, x1, prose=.55)         # stricter: a small region may be a table
    return (g, (part[0][0].base - 1, part[-1][0].base + 1)) if g else ([], None)


def split_row(row, gutters, gap_em=1.6) -> list:
    """Cut a row at gutters (where nothing crosses them) and at large gaps."""
    segs, cur = [], [row[0]]
    for a, b in zip(row, row[1:]):
        g = b.x0 - max(w.x1 for w in cur)
        size = max(a.style.size, b.style.size)
        at_gutter = any(a.x1 <= x + 1.5 and b.x0 >= x - 1.5 for x in gutters) and g > .28 * size
        if at_gutter or (g > max(gap_em * size, 14) and not _marker(cur)):
            segs.append(cur)
            cur = [b]
        else:
            cur.append(b)
    segs.append(cur)
    return segs


# "!" stands for the bullet of a Symbol font whose glyphs were renumbered
BULLET = re.compile(r"^([!•‣◦●○■□☐☑☒✗▪▫◆◇➢➤►✓❖–—\-*·\uf0b7\uf0a7\uf0d8\uf0a8\uf02d]|o)$")
# Bullets that carry no meaning of their own. Boxes, ticks and "*" do (a choice, a note), so they are kept.
PLAIN = frozenset("!•‣◦●○▪▫◆◇➢➤►❖–—-·o")
NUM_MARK = re.compile(r"^(\(?(\d{1,3}|[a-zA-Z]|[ivxIVX]{1,5})[.)]|\(\d{1,3}\)|(\d{1,3}|[A-Z])(\.\d{1,3})+\.?|\d{1,2}|[A-Z])$")


def _marker(words):
    """Is this just a bullet or a number, with the text set off by a tab?"""
    if len(words) == 1:
        return bool(BULLET.match(words[0].text) or NUM_MARK.match(words[0].text))
    return len(words) == 2 and words[0].text.lower() in ("section", "appendix", "chapter", "part", "annex", "table", "figure")


def page_lines(page, words) -> tuple:
    """Lines of the page's free text in reading order, with column indexes set."""
    rows = rows_of(words)
    if not rows:
        return [], []
    x0 = min(w.x0 for w in words)
    x1 = max(w.x1 for w in words)
    gutters, region = find_columns(rows, x0, x1)
    within = lambda base: region is None or region[0] <= base <= region[1]
    segs = [Line(s, page.index) for r in rows for s in split_row(r, gutters if within(r[0].base) else [])]
    if not gutters:
        segs.sort(key=lambda s: (round(s.base), s.x0))
        return segs, gutters
    # Lines that cross a gutter split the page into bands; inside a band, read column by column.
    out, band = [], []

    def flush():
        band.sort(key=lambda s: (s.col, s.base, s.x0))
        out.extend(band)
        band.clear()
    for s in sorted(segs, key=lambda s: (s.base, s.x0)):
        spans = [g for g in gutters if s.x0 < g - 3 and s.x1 > g + 3]
        if spans or not within(s.base):
            flush()
            s.col = -1
            out.append(s)
        else:
            s.col = sum(1 for g in gutters if s.x0 >= g - 3)
            band.append(s)
    flush()
    return out, gutters


# ---- running headers and footers ---------------------------------------------

def _norm(t):
    t = re.sub(r"\d+", "#", t.lower())
    t = re.sub(r"\b[ivxl]+\b", "#", t)
    return re.sub(r"\W+", "", t.replace("#", "0"))


def strip_furniture(pages, grids) -> int:
    """Remove repeating page headers/footers in place; returns how many words went.

    A line is furniture if the same text sits at the same height on many pages and nothing
    but furniture lies between it and the page edge. Numbers in it must be the same everywhere
    or advance with the page: "Page 7 of 90" is furniture, "Cohort 2: 20 mg" is not.
    A table's repeated header row also looks like that, so rows inside a ruled
    grid only count when the whole grid repeats.
    """
    n = len(pages)
    if n < 2:
        return 0
    rows = []
    seen = defaultdict(dict)                       # key -> {page index: numbers in such lines}
    margin = (.22, .8) if n > 3 else (.1, .9)      # little evidence in a short file: only the very edge
    # (document codes such as 2017N327125_01 change from version to version and carry no dose)
    code = re.compile(r"(?=\S*[A-Za-z_])(?=\S*\d\S*\d\S*\d\S*\d)\S{8,}")
    digits = lambda r: tuple(int(x) for x in re.findall(r"\d{1,9}", " ".join(code.sub("", w.text) for w in r)))
    for p in pages:
        rs = [(r, min(w.y0 for w in r), max(w.y1 for w in r), _norm("".join(w.text for w in r))) for r in rows_of(p.words)]
        rows.append(rs)
        for r, y0, y1, t in rs:
            yb = r[0].base
            top = yb < margin[0] * p.height
            if top or yb > margin[1] * p.height:
                key = (t, top, round((yb if top else p.height - yb) / 4))
                for d in (-1, 0, 1):
                    seen[key[0], key[1], key[2] + d].setdefault(p.index, set()).add(digits(r))
    need = max(2, min(3, n)) if n < 12 else max(3, min(12, int(.06 * n)))
    removed = 0

    def repeated(p, r, t, top):
        yb = r[0].base
        k = (t, top, round((yb if top else p.height - yb) / 4))
        pgs = seen.get(k, {})
        if len(pgs) < need:
            return False
        mine = digits(r)
        if mine:
            pgs = {q for q, ds in pgs.items() if any(len(d) == len(mine) and all(a in (b, b + q - p.index) for a, b in zip(d, mine)) for d in ds)}
            if len(pgs) < need:
                return False
        # a table running over a few pages repeats densely but locally
        lo, hi = max(0, p.index - 12), min(n, p.index + 13)
        near = sum(1 for q in range(lo, hi) if q in pgs)
        return near >= .3 * (hi - lo) or len(pgs) >= .5 * n

    for p, rs, gs in zip(pages, rows, grids):
        drop = set()
        for top in (True, False):
            hit_grid = set()
            order = rs if top else rs[::-1]
            for k, (r, y0, y1, t) in enumerate(order):
                yb = r[0].base
                if not (yb < margin[0] * p.height if top else yb > margin[1] * p.height):
                    break
                edge = yb < .1 * p.height if top else yb > .9 * p.height
                page_no = edge and re.fullmatch(r"(page)?0(of0)?|0", t) and len(r) <= 5
                if not page_no and not repeated(p, r, t, top):
                    # one odd line (a date, a section name) between furniture lines is still furniture
                    nxt = order[k + 1] if k + 1 < len(order) else None
                    if not (edge and nxt and repeated(p, nxt[0], nxt[3], top)):
                        break
                g = next((i for i, g in enumerate(gs) if g[0] - 2 < r[0].x0 < g[2] + 2 and g[1] - 2 < yb < g[3] + 2), None)
                if g is not None:
                    if g not in hit_grid:
                        inside = [q for q in rs if gs[g][1] - 2 < q[0][0].base < gs[g][3] + 2]
                        if not all(repeated(p, q[0], q[3], top) or re.fullmatch(r"\D*0?\D*", q[3]) and len(q[3]) < 4 for q in inside):
                            break
                        hit_grid.add(g)
                drop.update(map(id, r))
        if drop:
            removed += len(drop)
            p.words = [w for w in p.words if id(w) not in drop]
    return removed


def strip_line_numbers(pages) -> int:
    """Remove the 1, 2, 3 ... that some documents print beside every line."""
    hits = []
    for p in pages:
        for left in (True, False):
            best = {}
            for w in p.words:
                if w.text.isdigit() and len(w.text) <= 5:
                    best.setdefault(round((w.x1 if left else w.x0) / 4), []).append(w)
            if not best:
                continue
            k = max(best, key=lambda k: len(best[k]))
            col = sorted(best[k] + best.get(k + 1, []) + best.get(k - 1, []), key=lambda w: w.base)
            if len(col) < 8:
                continue
            up = sum(1 for a, b in zip(col, col[1:]) if int(b.text) - int(a.text) in (1, 5))
            up5 = sum(1 for a, b in zip(col, col[1:]) if int(b.text) - int(a.text) == 5)
            if up < .9 * (len(col) - 1):
                continue
            ids = set(map(id, col))
            rest = [w for w in p.words if id(w) not in ids]
            edge = min(w.x0 for w in col) if not left else max(w.x1 for w in col)
            if rest and sum(1 for w in rest if (w.x0 > edge if left else w.x1 < edge)) < .97 * len(rest):
                continue
            beside = len(rows_of([w for w in rest if col[0].base - 3 < w.base < col[-1].base + 3 and not w.sup]))
            hits.append((p, ids, len(col), left, col, beside, 5 if up5 > up / 2 else 1))
            break
    if len(hits) < 2 and len(pages) > 2:
        return 0
    lines = sum(h[2] * h[6] for h in hits)       # every fifth number stands for five lines
    if lines < (25 if len(hits) == 1 else 12) * len(hits):
        return 0                               # short numbered lists or table keys
    if lines < .6 * sum(h[5] for h in hits):
        return 0                               # a number at the first line of each entry only: a list, such as references
    full = {id(h[0]): h for h in hits}
    drop, last = [], None
    for p in pages:                            # a page with a few lines only: the count goes on where it stopped
        h = full.get(id(p))
        if h:
            col, ids, last = h[4], h[1], h
        elif not last:
            continue
        else:
            edge = (lambda w: w.x1) if last[3] else (lambda w: w.x0)
            at, n = edge(last[4][-1]), int(last[4][-1].text)
            step = 5 if len(last[4]) > 1 and n - int(last[4][-2].text) == 5 else 1
            col = []
            for w in sorted((w for w in p.words if w.text.isdigit() and abs(edge(w) - at) < 6), key=lambda w: w.base):
                if w.text == str(n + step):
                    n += step
                    col.append(w)
            if not col:
                continue
            ids, last = set(map(id, col)), (*last[:4], col)
        drop.append(len(col))
        p.words = [w for w in p.words if id(w) not in ids]
    return sum(drop)


HEADNUM = re.compile(r"^(\d{1,2}(?:\.\d{1,2})+\.?|\d{1,2}\.)(?=[A-Z][A-Za-z]{2})")


def join_words(words) -> str:
    """Words of one line, in x order -> text, with superscripts marked."""
    parts = []
    prev = None
    for w in words:
        t = SUP_ON + w.text + SUP_OFF if w.sup else w.text
        if prev is not None and not (w.glue and w.x0 - prev.x1 < .22 * w.style.size) and not (
                w.x0 - prev.x1 < .08 * min(w.style.size, prev.style.size) and (w.sup != prev.sup or w.glue)):
            parts.append(" ")
        parts.append(t)
        prev = w
    s = "".join(parts).replace(SUP_OFF + SUP_ON, "").replace(SUP_OFF + " " + SUP_ON, " ")
    return HEADNUM.sub(r"\1 ", s)
