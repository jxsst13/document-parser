"""PDF -> Document."""
from __future__ import annotations

import os
import threading
import re
from collections import Counter, defaultdict

import pypdfium2 as pdfium

from ..model import Document, Figure, ListItem, Paragraph, Section, Table, plain
from ..structure.contents import TocEntry, read_toc
from ..structure.headings import find_headings
from ..structure.titles import CAPTION, norm
from ..structure.layout import BULLET, PLAIN, Line, find_columns, join_words, page_lines, rows_of, strip_furniture, strip_line_numbers
from ..structure.links import attach_pdf, finish, slugs
from ..structure.tables import aligned_regions, can_stitch, flatten, from_lattice, highlighted_row, lattices, ruled_regions, stitch, _sideways
from . import pdf_figures as F
from .pdf_extract import MAX_CHARS, Extractor, bookmarks

LIST = re.compile(r"^(\(?(?:\d{1,3}|[a-zA-Z]|[ivxIVX]{1,5})[.)]|\(\d{1,3}\))$")


class Blk:
    """A run of lines with one style, or a table/figure item."""
    __slots__ = ("lines", "text", "page", "size", "bold", "italic", "underline", "color", "nlines", "item",
                 "distinct", "shared_row", "air", "tag", "dead", "level", "source", "conf", "key", "depth",
                 "body_size", "col", "marker", "apart", "runin")

    def __init__(self, lines=None, item=None, page=0):
        self.lines, self.item, self.page = lines or [], item, page
        self.dead, self.level, self.depth, self.tag, self.air = False, 0, 0, None, False
        self.distinct = self.shared_row = self.apart = self.runin = False
        self.source, self.conf, self.marker, self.col, self.text, self.nlines = "", 0., None, 0, "", 0
        self.size = self.body_size = 0
        self.bold = self.italic = self.underline = False
        self.color, self.key = 0, None
        if lines:
            a = lines[0]
            self.page, self.size, self.color, self.col = a.page, max(l.size for l in lines), a.color, a.col
            self.bold = all(l.bold for l in lines)
            self.italic = all(l.italic for l in lines)
            self.underline = all(l.underline for l in lines)
            self.nlines = len(lines)
            self.tag = a.role

    @property
    def bbox(self):
        if self.item is not None:
            return self.item.bbox
        return (min(l.x0 for l in self.lines), min(l.y0 for l in self.lines),
                max(l.x1 for l in self.lines), max(l.y1 for l in self.lines))


class Slot:
    """Lets a table or figure take part in line ordering."""
    __slots__ = ("item", "x0", "x1", "y0", "y1", "base", "col", "page")

    def __init__(self, item, page):
        self.item, self.page, self.col = item, page, 0
        self.x0, self.y0, self.x1, self.y1 = item.bbox
        self.base = self.y0 + 6


# Letters no ordinary document uses in bulk: phonetic blocks, private use, replacement characters.
ODD = re.compile("[\u0250-\u02af\u1d00-\u1dff\u2c60-\u2c7f\ua700-\ua7ff\ue010-\uf8ff\ufffd]")


def _underline(lines, page):
    if not page.hrules:
        return
    hr = sorted(page.hrules)
    for l in lines:
        for y, a, b in hr:
            if y < l.base - .5:
                continue
            if y > l.base + .32 * l.size:
                break
            if a <= l.x0 + 3 and b >= l.x1 - 3 and b - a < 1.05 * (l.x1 - l.x0) + 6:
                l.underline = True
                break
            # one rule per word
            got = sum(min(d, l.x1) - max(c, l.x0) for z, c, d in hr
                      if l.base - .5 <= z <= l.base + .32 * l.size and d > l.x0 and c < l.x1)
            if .8 * (l.x1 - l.x0) < got < 1.05 * (l.x1 - l.x0) + 6:
                l.underline = True
            break


def _captioned_figures(page, lats):
    """Boxes whose own caption calls them a figure (box-and-line diagrams look like grids)."""
    out = []
    caps = []
    for r in rows_of(page.words):
        if r[0].text.lower().rstrip(".") in ("figure", "fig", "table") and len(r) > 1 and re.match(r"[\dA-Z]", r[1].text):
            caps.append((r[0].base, r[0].x0, r[-1].x1, r[0].text[0].lower() == "f"))
    for lat in lats:
        x0, y0, x1, y1 = lat.bbox
        near = [((c[0] - y1) if c[0] > y1 else (y0 - c[0]), c[3]) for c in caps
                if (0 < c[0] - y1 < 45 or 0 < y0 - c[0] < 45) and c[1] < x1 and c[2] > x0]
        if near and min(near)[1]:
            out.append(lat.bbox)
    return out


PREFIX = frozenset("anti non co pre post self well low high long short once twice multi semi sub intra inter re follow end all "
                   "one two three four six open double single cross".split())


class Hyphens:
    """Decides 'treat-|ment' vs 'long-|term' from the document's own vocabulary."""
    def __init__(self, pages):
        self.vocab = Counter()
        for p in pages:
            for w in p.words:
                t = w.text.strip(".,;:()[]").lower()
                if len(t) > 3:
                    self.vocab[t] += 1

    def join(self, a, b):
        left = re.search(r"([^\W\d_]+)-$", a)
        right = re.match(r"([^\W\d_]+)", b)
        if not left or not right or not b[0].islower():
            return a + b
        x, y = left.group(1).lower(), right.group(1).lower()
        whole, hyphened = self.vocab[x + y], self.vocab[x + "-" + y]
        if hyphened > whole or not whole and (x in PREFIX or self.vocab[x] and self.vocab[y]):
            return a + b                # "low-|dose": two words the document also uses on their own
        return a[:-1] + b


def _join_lines(texts, hy):
    s = ""
    for t in texts:
        if not s:
            s = t
        elif s.endswith("-") and len(s) > 1 and s[-2].isalnum():
            s = hy.join(s, t)
        else:
            s += " " + t
    return s


_PDFIUM = threading.Lock()          # PDFium is not thread-safe


def parse_pdf(source, password=None, images="reference", image_dir=None, image_dpi=150,
              keep_headers=False, pages=None) -> Document:
    if images not in ("ignore", "reference", "extract"):
        raise ValueError("images must be 'ignore', 'reference' or 'extract'")
    if images == "extract" and not image_dir:
        raise ValueError("images='extract' needs image_dir")
    if not 10 <= image_dpi <= 600:
        raise ValueError("image_dpi must be between 10 and 600")
    if isinstance(source, bytearray):
        source = bytes(source)
    with _PDFIUM:
        doc = pdfium.PdfDocument(os.fspath(source) if isinstance(source, os.PathLike) else source, password=password)
        try:
            return _parse(doc, images, image_dir, image_dpi, keep_headers, pages)
        finally:
            doc.close()


def _parse(doc, images, image_dir, dpi, keep_headers, only):
    ex = Extractor(doc)
    wanted = range(len(doc)) if only is None else sorted({i - 1 for i in only if 1 <= i <= len(doc)})
    if only is not None and not wanted:
        raise ValueError(f"none of the requested pages exist; the file has pages 1 to {len(doc)}")
    pages = [ex.page(i) for i in wanted]
    warnings = []
    blank = [p.index + 1 for p in pages if not p.words and p.images]
    if blank:
        warnings.append(f"No text layer on {len(blank)} page(s) (scanned?): {_ranges(blank)}. OCR is out of scope.")
    cut = [p.index + 1 for p in pages if p.cut_off]
    if cut:
        warnings.append(f"Text beyond the edge of its frame on page(s) {_ranges(cut)} was left out: it is in the file but not visible on the page.")
    long = [p.index + 1 for p in pages if p.clipped]
    if long:
        warnings.append(f"Page(s) {_ranges(long)} hold more than {MAX_CHARS} characters; the rest of the text on them was left out.")
    odd = [p.index + 1 for p in pages if len(ODD.findall(t := "".join(w.text for w in p.words))) > max(15, .02 * len(t))]
    if odd:
        warnings.append(f"Unreadable characters on page(s) {_ranges(odd)}: a font in the file maps its letters to the "
                        "wrong characters, so copying text from any viewer gives the same result.")
    marks = [TocEntry(t, "", 0, level=l, page=p) for l, t, p in bookmarks(doc)]
    lats = [lattices(p) for p in pages]
    strip_line_numbers(pages)
    if not keep_headers:
        strip_furniture(pages, [[g.bbox for g in ls] for ls in lats])
    toc = read_toc(pages)
    hy = Hyphens(pages)

    # -- per page: tables, figures, lines
    lines_by_page, stray, black = [], [], []
    for p, ls in zip(pages, lats):
        words, slots, taken = p.words, [], []
        drawings = F.drawings(p, ls) + _captioned_figures(p, ls)
        ls = [lat for lat in ls if not any(F.contains(d, lat.bbox) for d in drawings)]
        area = lambda b: (b[2] - b[0]) * (b[3] - b[1])
        nested = {}                         # outer bbox -> [(inner bbox, text)]
        for lat in sorted(ls, key=lambda q: area(q.bbox)):
            holes = nested.get(lat.bbox, ())
            t, inside = from_lattice(lat, words, hy.vocab, p.side, p.turn, bool(p.black), holes)
            if t is None or t.n_rows == 1 and highlighted_row(p, lat.bbox):
                continue
            outer = [q for q in ls if q is not lat and F.contains(q.bbox, lat.bbox, 1) and area(q.bbox) > 1.15 * area(lat.bbox)
                     and len(q.h) + len(q.v) > 4]
            ids = set(map(id, inside))
            if outer:
                host = min(outer, key=lambda q: area(q.bbox))
                # only a table proper is worth nesting, and only in something that is itself a table
                if t.n_rows > 1 and t.n_cols > 1 and from_lattice(host, words, None)[0] is not None:
                    nested.setdefault(host.bbox, []).append((lat.bbox, flatten(t)))
                    words = [w for w in words if id(w) not in ids]
                    continue
            if any(F.contains(q, lat.bbox) for q in taken):
                continue
            words = [w for w in words if id(w) not in ids]
            taken.append(t.bbox)
            slots.append(t)
        figs = F.figures(p, drawings, taken)
        if any(not any(F.contains(q, bb) and area(q) > 3 * area(bb) for q in figs) for bb in p.black):     # part of a drawing is no redaction
            black.append(p.index + 1)
        for bb in figs:
            over = rows_of([w for w in words if F.inside(w, bb)])
            label = []
            if not F.is_prose(over):
                ids = {id(w) for r in over for w in r}
                words = [w for w in words if id(w) not in ids]
                label = [join_words(r) for r in over]
            if images != "ignore":
                slots.append(Figure(p.index + 1, bb, text=plain("\n".join(label))))
            elif label:                              # the picture is unwanted, what it says is not lost
                slots.append(Paragraph(p.index + 1, bb, "Text in figure: " + "; ".join(label)))
        for t, ws in ruled_regions(p, words, taken + figs):
            ids = set(map(id, ws))
            words = [w for w in words if id(w) not in ids]
            taken.append(t.bbox)
            slots.append(t)
        stray += [(p, t) for t in _turned_text(p, taken)]
        rows = rows_of(words)
        if rows:
            gut, _ = find_columns(rows, min(w.x0 for w in words), max(w.x1 for w in words))
            for t, ws in aligned_regions(p, words, gut):
                ids = set(map(id, ws))
                words = [w for w in words if id(w) not in ids]
                slots.append(t)
        for t in slots:
            t.page = p.index + 1
            if isinstance(t, Table):
                t.pages, t.regions = [t.page], [(t.page, tuple(t.bbox))]
        ordered, gutters = page_lines(p, words)
        _underline(ordered, p)
        if p.roles:
            for l in ordered:
                l.role = p.roles.get(l.words[0].style.mcid)
        lines_by_page.append(_place(ordered, [Slot(t, p.index) for t in slots], gutters))
        p.links = [(t, a, url, to) for ws, a, url, to in p.links if (t := join_words(ws).strip(" ,;:.)(]["))]
        p.words = p.side = p.flipped = None if images != "extract" else []
        p.hrules = p.vrules = p.fills = p.ink = ()

    if black:
        warnings.append(f"Blacked-out areas on page(s) {_ranges(black)}; any text beneath them was left out.")

    # Text at another angle: once per wording, unless it is a mark repeated in the margins.
    often = Counter(t for _, t in stray)
    for p, t in stray:
        if often[t] < 3 or often[t] < .2 * len(pages):
            lines_by_page[pages.index(p)].append(Slot(Paragraph(p.index + 1, (0, p.height, p.width, p.height), t), p.index))

    # -- body style
    chars = Counter()
    for ls in lines_by_page:
        for l in ls:
            if isinstance(l, Line):
                chars[l.size, l.bold, l.italic, l.color] += len(l.text)
    bsize = Counter()
    for (s, *_), n in chars.items():
        bsize[s] += n
    body = Blk()
    if chars:
        body.size = bsize.most_common(1)[0][0]
        (_, body.bold, body.italic, body.color), _ = max(((k, n) for k, n in chars.items() if k[0] == body.size), key=lambda q: q[1])
    lead = Counter()
    for ls in lines_by_page:
        for a, b in zip(ls, ls[1:]):
            if isinstance(a, Line) and isinstance(b, Line) and a.size == b.size == body.size and 0 < b.base - a.base < 3 * a.size:
                lead[round((b.base - a.base) / a.size, 1)] += 1
    # tightest spacing that is common, not merely the most common one
    top = max(lead.values(), default=0)
    leading = min((k for k, n in lead.items() if n > .4 * top), default=1.2)

    blocks = []
    for ls in lines_by_page:
        blocks += _blocks(ls, body, leading, hy)
    blocks = _formulas(blocks)
    prose0 = any(b.item is None and b.page == (pages[0].index if pages else 0) and b.nlines >= 3 and
                 len(b.text) > 200 and re.search(r"[a-z,] [a-z]+.*\.", b.text) for b in blocks)
    title = _title(blocks, body, marks, toc, len(doc))
    find_headings(blocks, body, marks, toc, len(doc), prose0)
    for a, b in zip(blocks, blocks[1:]):
        if a.runin and not a.level:                     # not a heading after all
            b.text, b.lines, b.marker, a.dead = f"{a.text} {b.text}", a.lines + b.lines, a.marker, True
            b.nlines = len(b.lines)
    root = _assemble(blocks, title, body, hy)
    d = Document(root, title, len(doc), warnings)
    slugs(d)
    attach_pdf(d, pages)
    finish(d)
    if images == "extract":
        F.save(doc, d, {p.index: p for p in pages}, image_dir, dpi)
    return d


def _ranges(ns):
    out, a = [], ns[0]
    for x, y in zip(ns, ns[1:] + [None]):
        if y != x + 1:
            out.append(f"{a}-{x}" if a != x else str(x))
            a = y
    return ", ".join(out)


def _turned_text(p, taken):
    """Lines of sideways or upside-down text that no table has used."""
    free = lambda ws: [w for w in ws if not any(F.inside(w, bb) for bb in taken)]
    out = []
    for q in range(4):
        out += _sideways([w for w in free(p.side) if w.style.angle == q] , p.turn) if any(w.style.angle == q for w in free(p.side)) else []
    for r in rows_of(free(p.flipped))[::-1]:
        out.append(" ".join(w.text for w in reversed(r)))
    return [t for t in out if re.search(r"\w", t)]


def _place(lines, slots, gutters):
    """Insert tables/figures into the reading order."""
    out = list(lines)
    for s in sorted(slots, key=lambda s: s.y0):
        crossing = any(s.x0 < g - 8 and s.x1 > g + 8 for g in gutters)
        s.col = -1 if crossing or not gutters else sum(1 for g in gutters if (s.x0 + s.x1) / 2 >= g)
        at = len(out)
        if not gutters:
            at = next((i for i, l in enumerate(out) if l.base > s.base), at)
        elif not crossing:
            same = [i for i, l in enumerate(out) if l.col in (s.col, -1)]
            at = next((i for i in same if out[i].base > s.base), same[-1] + 1 if same else at)
        else:
            # before the first line below it that starts a new band; never inside a column run above it
            above = [i for i, l in enumerate(out) if l.base <= s.base]
            below = [i for i, l in enumerate(out) if l.base > s.base]
            at = below[0] if below and (not above or below[0] > above[-1]) else (min(below) if below else at)
            if above and below and below[0] < above[-1]:
                # the two columns wrap around the item: everything above it is read first
                head = [out[i] for i in above]
                tail = [out[i] for i in below]
                out = head + [s] + tail
                continue
        out.insert(at, s)
    return out


def _blocks(ls, body, leading, hy):
    """Group a page's ordered lines into paragraphs and heading-shaped runs."""
    out, cur = [], []
    baselines = Counter()
    for l in ls:
        if isinstance(l, Line):
            baselines[l.col, round(l.base / 2)] += 1
    edge = _full(ls)
    margins = _margins(ls)

    def flush():
        head = _run_in(cur, body)
        if head:
            add(head[0])
            out[-1].runin = True
            add(head[1])
        elif cur:
            add(cur)
        cur.clear()

    def add(cur):
        b = Blk(list(cur))
        b.text = _join_lines([l.text for l in cur], hy)
        b.body_size = body.size
        b.distinct = (b.size >= body.size + .8 or b.bold and not body.bold or b.underline or
                      (b.italic and not body.italic) or (b.color != body.color and b.size >= body.size) or
                      (len(b.text) > 3 and b.text.upper() == b.text and sum(c.isalpha() for c in b.text) > 3))
        b.shared_row = baselines[cur[0].col, round(cur[0].base / 2)] > 1
        w = cur[0].words
        if len(w) > 1 and (BULLET.match(w[0].text) or LIST.match(w[0].text)) and not w[0].sup:
            b.marker = w[0].text
        elif len(w[0].text) > 1 and re.match(r"^[•‣◦●○■□☐☑☒✓✗▪▫➢➤►❖\uf0b7\uf0a7\uf0d8]", w[0].text):
            b.marker = w[0].text[0]
        left, right = margins[b.col]
        b.apart = b.nlines <= 3 and all(abs(l.x0 + l.x1 - left - right) < 8 and l.x0 - left > .06 * (right - left) for l in cur)
        if b.nlines <= 3 and len(w) > 2 and re.match(r"([A-Z]|[IVX]+)\.$", w[0].text) and w[0].style.bold and w[1].style.bold and not body.bold:
            b.apart = True                            # a bold opening, whatever formula the title holds
        out.append(b)
    prev = None
    for l in ls:
        if isinstance(l, Slot):
            flush()
            out.append(Blk(item=l.item, page=l.page))
            prev = None
            continue
        if cur:
            p = cur[-1]
            gap = (l.base - p.base) / max(l.size, p.size, 1)
            first = l.words[0]
            starts = BULLET.match(first.text) and len(l.words) > 1 or LIST.match(first.text) and len(l.words) > 1 \
                or re.match(r"^\d{1,2}(\.\d{1,2})+\.?$", first.text) and l.bold == p.bold and len(l.words) > 1 and l.x0 <= cur[0].x0 + 3
            cut = p.text[-1:] == "-" and p.text[-2:-1].isalpha() and l.text[:1].islower()      # mid-word: never the end
            fits = not cut and p.x1 + (first.x1 - first.x0) + .5 * l.size < edge[id(p)]
            same = abs(l.size - p.size) <= .6 and l.bold == p.bold and l.underline == p.underline and l.color == p.color
            soft = abs(l.size - p.size) <= .6 and not (l.bold or p.bold or l.underline or p.underline)
            # A paragraph may open bold and continue plain, line by line, when nothing else separates it
            runon = abs(l.size - p.size) <= .6 and not fits and l.text[:1].islower()
            middle = abs((l.x0 + l.x1) - (p.x0 + p.x1)) < 6 and abs(l.x0 - p.x0) > 4
            brk = (l.col != p.col or gap <= .3 or gap > max(1.22 * leading, 1.35) * (1.1 if l.size > body.size + .8 else 1)
                   or starts or p.italic and not l.italic and MULTI.match(cur[0].words[0].text) or not (same or soft or runon) or (fits and not (middle and same)))
            if brk:
                flush()
        cur.append(l)
    flush()
    # white space above, relative to normal leading
    prev = None
    for b in out:
        if b.item is None:
            if prev is None or prev.item is not None or prev.col != b.col:
                b.air = True
            else:
                b.air = (b.lines[0].base - prev.lines[-1].base) / max(b.size, 1) > 1.25 * leading
        prev = b
    return out


MATH = re.compile("[\u0370-\u03ff\u2032\u2061-\u2064\u2190-\u2263\u2266-\u22ff\u27e8\u27e9\u2a00-\u2aff\U0001d400-\U0001d7ff]")


def _formulas(blocks):
    """Put the scattered pieces of a displayed formula (limits, fractions, indexes) into one block.

    Their arrangement is lost in plain text either way; one line that says so little is easier to
    skip than thirty.
    """
    out, run = [], []

    def flush():
        maths = sum(1 for b in run if MATH.search(b.text))
        if len(run) >= 4 and maths >= max(2, .25 * len(run)):
            b = Blk([l for q in run for l in q.lines])
            b.text, b.body_size, b.air = " ".join(q.text for q in run), run[0].body_size, run[0].air
            b.distinct, b.shared_row = False, True
            out.append(b)
        else:
            out.extend(run)
        run.clear()
    for b in blocks:
        piece = b.item is None and not b.runin and len(b.text) < 160 and not re.search(r"[^\W\d_]{4,}\s+[^\W\d_]{3,}", b.text) and \
            not (b.distinct and b.bold) and not re.search(r"[A-Za-z]{6}", b.text) and not (b.marker and re.search(r"[A-Za-z]{3}", b.text))
        if piece and run and (b.page != run[-1].page or b.col != run[-1].col or
                              b.lines[0].base - run[-1].lines[-1].base > 3 * max(b.body_size, 6)):
            flush()
        if piece:
            run.append(b)
        else:
            flush()
            out.append(b)
    flush()
    return out


MULTI = re.compile(r"^\d{1,2}(\.\d{1,2})+\.?$")


def _run_in(lines, body):
    """Split "2.1. Dose. The dose was ..." into its emphasised title and the text that follows on the same line."""
    words = [(w, l) for l in lines[:3] for w in l.words]
    part = bool(words) and re.match(r"\d{1,2}\)$", words[0][0].text)      # "1) Data sets: ..." as the third level of I, A
    if len(words) < 5 or not part and not MULTI.match(words[0][0].text):
        return None
    for mark in (lambda w: w.style.bold and not body.bold, lambda w: w.style.italic and not body.italic):
        k = 1
        while k < len(words) and mark(words[k][0]):
            k += 1
        title = " ".join(w.text for w, _ in words[1:k])
        if 1 < k < len(words) and len(title) > 3 and title[0].isupper() and len(title) < 150 and (not part or title[-1] in ":."):
            break
    else:
        return None
    line = words[k][1]
    if line is not words[k - 1][1]:                     # the title fills its line: that is an ordinary heading
        return None
    n = lines.index(line)
    at = next(i for i, w in enumerate(line.words) if w is words[k][0])
    if len(line.words) - at < 2 or title[-1] not in ".:" and len(words) - k < 6:
        return None
    a, z = Line(line.words[:at], line.page), Line(line.words[at:], line.page)
    a.col = z.col = line.col
    a.role = z.role = line.role
    return lines[:n] + [a], [z] + lines[n + 1:]


def _margins(lines):
    """column -> its left and right edge, from the lines that reach them"""
    cols = defaultdict(list)
    for l in lines:
        if isinstance(l, Line):
            cols[l.col].append(l)
    return {c: (sorted(l.x0 for l in ls)[len(ls) // 10], sorted(l.x1 for l in ls)[int(.9 * (len(ls) - 1))]) for c, ls in cols.items()}


def _full(lines):
    """id(line) -> right edge that line could have reached, judged from its neighbours.

    Local, because an indented abstract or quotation is narrower than its column.
    """
    out = {}
    cols = defaultdict(list)
    for l in lines:
        if isinstance(l, Line):
            cols[l.col].append(l)
    for ls in cols.values():
        s = sorted(l.x1 for l in ls)
        column = s[int(.9 * (len(s) - 1))] if len(s) > 4 else s[-1]
        for i, l in enumerate(ls):
            near = [q.x1 for q in ls[max(0, i - 5):i + 6] if abs(q.x0 - l.x0) < 4 and q.size == l.size]
            top = max(near)
            # several neighbours ending together show the real margin
            local = sum(1 for x in near if top - x < .04 * (top - l.x0) + 2) >= 3
            out[id(l)] = min(top, column) if local else column
    return out


def _title(blocks, body, marks, toc, n_pages):
    first = [b for b in blocks if b.item is None and b.page == blocks[0].page] if blocks else []
    if not first:
        return None
    big = max((b.size for b in first if sum(c.isalpha() for c in b.text) > 3), default=0)
    if big < body.size + 1.5:
        return None
    key = lambda b: (b.size, b.bold)
    run = []
    for b in first:
        if b.size == big and sum(c.isalpha() for c in b.text) > 3:
            run.append(b)
        elif run:
            break
    if not run or any(re.match(r"^\d+(\.\d+)*\.?\s", b.text) for b in run):
        return None
    later = sum(1 for b in blocks if b.item is None and b.page != run[0].page and key(b) == key(run[0]) and b.nlines < 4)
    heads = {norm(e.title) for e in toc}
    if later >= 2 and n_pages > 2 or norm(run[0].text) in heads:
        return None                      # that is simply the top heading style
    t = " ".join(b.text for b in run)
    if len(t) > 400:
        return None
    for b in run:
        b.dead = True
    return plain(t)


CONT = re.compile(r"\(?\bcont(inued|['’]?d)?\b\.?\)?", re.I)


def _assemble(blocks, title, body, hy):
    root = Section("", 0, 1)
    stack = [root]
    live = [b for b in blocks if not b.dead]
    _captions(live)
    last_table, since = None, []        # table that may continue, and what came after it
    para = None                         # paragraph that may continue
    indents = []
    for b in live:
        if b.dead:
            continue
        sec = stack[-1]
        if b.item is not None:
            it = b.item
            if isinstance(it, Table):
                if last_table is not None and it.page == last_table.pages[-1] + 1 and \
                        all(s.size < body.size - .4 or s.page == it.page - 1 and s.size < body.size + .1 and s.nlines <= 2 and len(since) <= 2 for s in since) and \
                        (not it.caption or CONT.search(it.caption) or it.caption == last_table.caption) and \
                        can_stitch(last_table, it):
                    stitch(last_table, it)
                    since = []
                    continue
                last_table, since = it, []
            else:
                since.append(b) if it.page == getattr(last_table, "page", 0) else None
            sec.blocks.append(it)
            continue
        bb = b.bbox
        if b.level:
            while stack[-1].level >= b.level:
                stack.pop()
            name = " ".join(b.text.split())
            s = Section(plain(name.rstrip(".:") if b.runin else name), b.level, b.page + 1, bb, b.source, b.conf, parent=stack[-1])
            stack[-1].children.append(s)
            stack.append(s)
            last_table, para, indents = None, None, []
            continue
        since.append(b)
        text = b.text
        if b.marker and len(text) > len(b.marker):
            mk = b.marker
            x = b.lines[0].x0
            while indents and x < indents[-1] - 3:
                indents.pop()
            if not indents or x > indents[-1] + 3:
                indents.append(x)
            it = ListItem(b.page + 1, bb, text[len(mk):].strip(), "-" if mk in PLAIN or ord(mk[0]) > 0xE000 else mk, len(indents) - 1)
            sec.blocks.append(it)
            para = (it, b)
            continue
        if para is not None:
            it, pb = para
            tail = it.raw.rstrip()
            if (sec.blocks and it in (sec.blocks[-1], *(sec.blocks[-2:-1] if getattr(sec.blocks[-1], "kind", "") in ("figure", "table") else ()))
                    and abs(pb.size - b.size) < .6 and pb.bold == b.bold
                    and (b.page != pb.page or b.col != pb.col) and b.page - pb.page <= 1
                    and tail and tail[-1] not in ".:;!?" and (text[:1].islower() or tail.endswith((",", "-")) or (pb.nlines > 1 and text[:1].isdigit()))):
                it.raw = _join_lines([it.raw, text], hy)
                para = (it, b)
                continue
            # hanging continuation of a list item
            if isinstance(it, ListItem) and sec.blocks[-1] is it and b.page == pb.page and text[:1].islower() and \
                    tail[-1:] not in ".;:" and abs(pb.size - b.size) < .6:
                it.raw = _join_lines([it.raw, text], hy)
                continue
        if not isinstance(para and para[0], ListItem) or b.lines[0].x0 < (indents[-1] if indents else 0) - 3:
            indents = []
        it = Paragraph(b.page + 1, bb, text)
        sec.blocks.append(it)
        para = (it, b)
    return root


def _captions(live):
    """Attach 'Table 3 ...' / 'Figure 2 ...' lines to their object.

    Whether captions sit above or below is a house style, so it is learnt per document.
    """
    caps = [i for i, b in enumerate(live) if b.item is None and not b.level and not b.dead and
            CAPTION.match(b.text) and len(b.text) <= 900]
    is_fig = lambda i: live[i].text[:3].lower() in ("fig", "sch")

    def target(i, d):
        """Object next to caption i in direction d, looking past one short line (a subtitle)."""
        for step in (d, 2 * d):
            j = i + step
            if not 0 <= j < len(live) or live[j].page != live[i].page:
                return None
            b = live[j]
            if b.item is not None:
                return j if isinstance(b.item, Figure if is_fig(i) else Table) else None
            if b.level or b.nlines > 2 or CAPTION.match(b.text):
                return None
        return None
    for fig in (True, False):
        mine = [i for i in caps if is_fig(i) == fig]
        only = Counter((target(i, 1) is not None) - (target(i, -1) is not None) for i in mine)
        first = 1 if only[1] > only[-1] or only[1] == only[-1] and not fig else -1
        for d in (first, -first):
            for i in mine:
                j = None if live[i].dead else target(i, d)
                if j is not None and not live[j].item.caption:
                    live[j].item.caption = plain(live[i].text)
                    live[i].dead = True
