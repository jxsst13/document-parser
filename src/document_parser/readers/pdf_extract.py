"""PDFium -> compact per-page primitives (words, rules, fills, images).

Everything is mapped to upright, top-left-origin coordinates here, so no later
stage has to care about /Rotate, crop boxes or sideways landscape tables.
"""
from __future__ import annotations

import ctypes as C
import math
import re
from collections import Counter

import pypdfium2 as pdfium
import pypdfium2.raw as R

from . import symbols
from ..structure.links import clean_url

NAMELESS = re.compile(r"(cidfont|font|tt|t|f|)[\W_]*f?\d*$", re.I)
BOLD = re.compile(r"bold|black|heavy|semibold|demi|[-,]bd|medi(?!um)|cmbx", re.I)
ITALIC = re.compile(r"ital|obli|[-,]it\b|cmti", re.I)
MAX_OBJECTS = 40000      # per page; beyond this the page is a plot, not a layout
MAX_CHARS = 150000       # per page; a dense printed page has about 10,000


class Style:
    __slots__ = ("size", "bold", "italic", "color", "font", "angle", "mcid", "symbol")

    def __init__(self, size, bold, italic, color, font, angle, mcid):
        self.size, self.bold, self.italic, self.color = size, bold, italic, color
        self.font, self.angle, self.mcid = font, angle, mcid
        self.symbol = symbols.kind(font)


CUT_OFF = Style(0, False, False, 0, "", 0, -1)          # text outside its clipping area: on no page a reader sees


class Word:
    __slots__ = ("text", "x0", "y0", "x1", "y1", "base", "style", "glue", "sup")

    def __init__(self, text, x0, y0, x1, y1, base, style, glue):
        self.text, self.x0, self.y0, self.x1, self.y1 = text, x0, y0, x1, y1
        self.base, self.style, self.glue, self.sup = base, style, glue, False

    def __repr__(self):
        return f"W({self.text!r} {self.x0:.0f},{self.base:.0f})"


class Page:
    __slots__ = ("index", "width", "height", "words", "hrules", "vrules", "fills", "ink",
                 "images", "turn", "geom", "roles", "side", "black", "flipped", "clipped", "cut_off", "links")

    def __init__(self, index, width, height):
        self.index, self.width, self.height = index, width, height
        self.words, self.hrules, self.vrules, self.fills = [], [], [], []
        self.ink, self.images = [], []       # boxes: vector drawing, raster images
        self.black = []                      # near-black filled boxes: redactions or dark headers
        self.side = []                       # words at a right angle to the page (rotated headers)
        self.turn, self.geom = 0, None       # how to get back to PDF space
        self.flipped = []                    # upside-down words
        self.cut_off = False                 # held text outside its clipping area
        self.clipped = False                 # more characters than MAX_CHARS
        self.links = []                      # (words, bbox, url, (page, x, y))
        self.roles = {}                      # marked-content id -> structure role


def _mul(a, m):
    """Affine product: apply a, then m."""
    return (a[0] * m[0] + a[1] * m[2], a[0] * m[1] + a[1] * m[3],
            a[2] * m[0] + a[3] * m[2], a[2] * m[1] + a[3] * m[3],
            a[4] * m[0] + a[5] * m[2] + m[4], a[4] * m[1] + a[5] * m[3] + m[5])


def _overlap(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _utf16(fn, *args):
    n = fn(*args, None, 0)
    if n <= 2:
        return ""
    buf = C.create_string_buffer(n)
    fn(*args, buf, n)
    return buf.raw[:n - 2].decode("utf-16-le", "replace")


def _own_style(font):
    """(bold, italic) as the embedded font file states it, for fonts the PDF gives no real name."""
    n = C.c_size_t()
    if not R.FPDFFont_GetFontData(font, None, 0, n) or not 12 < n.value < 1 << 25:
        return False, False
    buf = (C.c_uint8 * n.value)()
    if not R.FPDFFont_GetFontData(font, buf, n.value, n):
        return False, False
    data = memoryview(buf).cast("B")
    if bytes(data[:4]) not in (b"\0\1\0\0", b"true", b"OTTO"):
        return False, False
    word = lambda at: int.from_bytes(data[at:at + 2], "big")
    for at in range(12, 12 + 16 * min(word(4), 64), 16):
        if bytes(data[at:at + 4]) == b"head":
            style = word(int.from_bytes(data[at + 8:at + 12], "big") + 44)
            return bool(style & 1), bool(style & 2)
    return False, False


class Extractor:
    def __init__(self, doc: pdfium.PdfDocument):
        self.doc = doc
        self.fonts = {}

    # ---- fonts ---------------------------------------------------------
    def _font(self, obj):
        f = R.FPDFTextObj_GetFont(obj)
        key = C.cast(f, C.c_void_p).value if f else 0
        hit = self.fonts.get(key)
        if hit is None:
            name, bold, italic = "", False, False
            if f:
                n = R.FPDFFont_GetBaseFontName(f, None, 0)
                buf = C.create_string_buffer(max(n, 1))
                R.FPDFFont_GetBaseFontName(f, buf, n)
                name = buf.value.decode("utf-8", "replace").split("+")[-1]
                flags = R.FPDFFont_GetFlags(f)
                bold = bool(BOLD.search(name)) or (flags > 0 and bool(flags & (1 << 18)))
                italic = bool(ITALIC.search(name)) or (flags > 0 and bool(flags & (1 << 6)))
                if NAMELESS.match(name):
                    b, i = _own_style(f)
                    bold, italic = bold or b, italic or i
            hit = self.fonts[key] = (name, bold, italic)
        return hit

    # ---- pages ---------------------------------------------------------
    def page(self, i) -> Page:
        page = self.doc[i]
        try:
            return self._page(page, i)
        finally:
            page.close()
            self.fonts.clear()   # font handles do not outlive the page

    def _page(self, page, i):
        raw = page.raw
        l, b, r, t = page.get_bbox()
        rot = (page.get_rotation() // 90) % 4
        self.cut_off = False
        words, turned, clipped = self._words(page)
        # A sideways table on an unrotated page: turn the page so its text is upright.
        turn = (rot + turned(rot)) % 4
        w, h = r - l, t - b
        if turn % 2:
            w, h = h, w
        if turn == 0:
            fx = lambda x, y: (x - l, t - y)
        elif turn == 1:
            fx = lambda x, y: (y - b, x - l)
        elif turn == 2:
            fx = lambda x, y: (r - x, y - b)
        else:
            fx = lambda x, y: (t - y, r - x)

        def box(x0, y0, x1, y1):
            ax, ay = fx(x0, y0)
            bx, by = fx(x1, y1)
            return (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))

        p = Page(i, w, h)
        p.turn, p.geom, p.clipped, p.cut_off = turn, (l, b, r, t), clipped, self.cut_off
        seen = set()
        for text, x0, y0, x1, y1, ox, oy, st, glue in words:
            bx = box(x0, y0, x1, y1)
            if bx[2] < 0 or bx[3] < 0 or bx[0] > w or bx[1] > h:
                continue        # clipped off the page
            # Fake bold / shadows draw the same word twice in (almost) the same place.
            k = (text, round(bx[0] / 1.5), round(bx[1] / 1.5))
            if k in seen:
                continue
            seen.add(k)
            p.words.append(Word(text, *bx, fx(ox, oy)[1], st, glue))
        p.side = [wd for wd in p.words if wd.style.angle is not None and (wd.style.angle - turn) % 2]
        p.flipped = [wd for wd in p.words if wd.style.angle == (turn + 2) % 4]
        p.words = [wd for wd in p.words if wd.style.angle is None or wd.style.angle == turn]
        for f in self._fields(raw, box):          # sits on the baseline of the label beside it
            f.base = min((w.base for w in p.words), key=lambda y: abs(y - f.base), default=f.base) if any(
                abs(w.base - f.base) < .6 * f.style.size for w in p.words) else f.base
            p.words.append(f)
        self._links(raw, p, box)
        self._graphics(raw, p, box)
        self._redact(p)
        self._roles(raw, p)
        return p

    def _words(self, page):
        tp = page.get_textpage()
        try:
            return self._read_chars(tp.raw)
        finally:
            tp.close()

    def _glyph_ids(self, tp, font):
        """Is the text of this font glyph ids, or readable with a stray control character in it?

        Whichever reading has more of the common letters is the right one.
        """
        codes = [R.FPDFText_GetUnicode(tp, i) for i in range(min(R.FPDFText_CountChars(tp), MAX_CHARS))
                 if self._font(R.FPDFText_GetTextObject(tp, i))[0] == font]
        common = lambda k: sum(1 for u in codes if 32 < u + k < 128 and chr(u + k) in "etaoinsrETAOINSR")
        return common(29) >= common(0)

    def _read_chars(self, tp, shifted=None):
        shifted = {} if shifted is None else shifted          # font -> does it hold glyph ids?
        raw_font = ""
        n = R.FPDFText_CountChars(tp)
        clipped, n = n > MAX_CHARS, min(n, MAX_CHARS)
        uni, getobj, loose = R.FPDFText_GetUnicode, R.FPDFText_GetTextObject, R.FPDFText_GetLooseCharBox
        rect, mat = R.FS_RECTF(), R.FS_MATRIX()
        ox, oy = C.c_double(), C.c_double()
        prect = C.byref(rect)
        styles, cache = {}, {}
        out, angles = [], Counter()
        cur, st, broke, obj_key = None, None, True, None
        hi = 0
        for i in range(n):
            u = uni(tp, i)
            if 0xD800 <= u < 0xDC00:
                hi = u
                continue
            if 0xDC00 <= u < 0xE000:
                u = 0x10000 + ((hi - 0xD800) << 10) + (u - 0xDC00) if hi else 0xFFFD
                hi = 0
            if u in (32, 9, 10, 13, 160, 0) or 0x2000 <= u <= 0x200B or u in (0x3000, 0xFEFF):
                cur, broke = None, True
                continue
            if u == 2:          # PDFium's mark for a line-end hyphen
                u = 45
            elif u == 0xAD:
                u = 45
            elif u < 32:
                # Raw glyph ids of a font without a Unicode map; TrueType puts "!" at 4, i.e. ASCII - 29.
                raw_font = self._font(getobj(tp, i))[0]
                if u == 3:
                    if raw_font not in shifted:
                        shifted[raw_font] = self._glyph_ids(tp, raw_font)
                        return self._read_chars(tp, shifted)
                    cur, broke = None, True
                    continue
                u += 29
                raw_font = None
            obj = getobj(tp, i)
            if shifted and raw_font is not None and shifted.get(self._font(obj)[0]):
                # glyphs 98 and up follow the MacRoman upper half
                u = u + 29 if u < 98 else ord(bytes([u + 30]).decode("mac_roman")) if u < 226 else u
            if 0x7F <= u < 0xA0:
                u = 0xFFFD                       # visible sign that a character could not be decoded
            raw_font = ""
            key = C.cast(obj, C.c_void_p).value
            if key != obj_key:
                obj_key = key
                new = cache.get(key)
                if new is None:
                    new = cache[key] = CUT_OFF if obj and self._cut_off(obj) else self._style(tp, i, obj, mat, styles)
                if new is not st:
                    st = new
                    if cur is not None:
                        cur = None
            if st is CUT_OFF:
                self.cut_off = True
                continue
            if not loose(tp, i, prect):
                continue
            x0, y0, x1, y1 = rect.left, rect.bottom, rect.right, rect.top
            if x0 > x1:
                x0, x1 = x1, x0
            if y0 > y1:
                y0, y1 = y1, y0
            ch = chr(u)
            if st.symbol is not None or 0xF000 <= u <= 0xF0FF:
                got = None if ch in symbols.DECODED else symbols.translate(u, st.symbol)
                if ch in "xyz" and out and cur is None and st.symbol is symbols.SYMBOL:
                    got = "•"                   # subset fonts renumber glyphs; a lone x, y or z is the bullet
                if got == "":
                    continue
                ch = got or ch
            if cur is not None:
                # gap measured along the writing direction
                a = st.angle
                if a == 0: gap, off = x0 - cur[3], abs(y0 - cur[2])
                elif a == 1: gap, off = y0 - cur[4], abs(x0 - cur[1])
                elif a == 2: gap, off = cur[1] - x1, abs(y0 - cur[2])
                elif a == 3: gap, off = cur[2] - y1, abs(x0 - cur[1])
                else: gap, off = 0, 0
                s = st.size
                if gap > .22 * s or gap < -.6 * s or off > .3 * s:
                    cur, broke = None, broke or gap > .22 * s or off > .3 * s
            if cur is None:
                R.FPDFText_GetCharOrigin(tp, i, C.byref(ox), C.byref(oy))
                cur = [ch, x0, y0, x1, y1, ox.value, oy.value, st, not broke]
                out.append(cur)
                broke = False
            else:
                cur[0] += ch
                if x0 < cur[1]: cur[1] = x0
                if y0 < cur[2]: cur[2] = y0
                if x1 > cur[3]: cur[3] = x1
                if y1 > cur[4]: cur[4] = y1
            angles[st.angle] += 1

        def turned(rot):
            """Quarter turns to add to /Rotate so the dominant text direction is horizontal."""
            known = {a: c for a, c in angles.items() if a is not None}
            if not known:
                return 0
            best = max(known, key=known.get)
            if best != rot and known[best] > 2 * known.get(rot, 0) and known[best] > 40:
                return best - rot
            return 0
        return out, turned, clipped

    def _links(self, raw, p, box):
        """Clickable areas, with the words under them."""
        pos, link, quad = C.c_int(0), R.FPDF_LINK(), R.FS_QUADPOINTSF()
        rect, x, y, z = R.FS_RECTF(), C.c_float(), C.c_float(), C.c_float()
        has = [C.c_int() for _ in range(3)]
        for _ in range(3000):
            if not R.FPDFLink_Enumerate(raw, C.byref(pos), C.byref(link)):
                break
            url, dest = "", R.FPDFLink_GetDest(self.doc.raw, link)
            if not dest:
                act = R.FPDFLink_GetAction(link)
                if act and R.FPDFAction_GetType(act) == R.PDFACTION_URI:
                    n = R.FPDFAction_GetURIPath(self.doc.raw, act, None, 0)
                    buf = C.create_string_buffer(max(1, min(n, 4000)))
                    R.FPDFAction_GetURIPath(self.doc.raw, act, buf, len(buf))
                    url = clean_url(buf.value.decode("utf-8", "replace"))
                elif act and R.FPDFAction_GetType(act) == R.PDFACTION_GOTO:
                    dest = R.FPDFAction_GetDest(self.doc.raw, act)
            to = None
            if dest and not url:
                to = [R.FPDFDest_GetDestPageIndex(self.doc.raw, dest) + 1, None, None]
                if R.FPDFDest_GetLocationInPage(dest, *map(C.byref, has), C.byref(x), C.byref(y), C.byref(z)):
                    to[1], to[2] = x.value if has[0].value else None, y.value if has[1].value else None
            if not url and (not to or to[0] < 1):
                continue
            areas = []
            for k in range(min(R.FPDFLink_CountQuadPoints(link), 50)):      # one per line of a long link
                if R.FPDFLink_GetQuadPoints(link, k, C.byref(quad)):
                    xs, ys = (quad.x1, quad.x2, quad.x3, quad.x4), (quad.y1, quad.y2, quad.y3, quad.y4)
                    areas.append(box(min(xs), min(ys), max(xs), max(ys)))
            if not areas and R.FPDFLink_GetAnnotRect(link, C.byref(rect)):
                areas = [box(rect.left, rect.bottom, rect.right, rect.top)]
            for a in areas:
                under = sorted((w for w in p.words if a[1] < w.base - .25 * w.style.size < a[3]
                                and min(w.x1, a[2]) - max(w.x0, a[0]) > .5 * (w.x1 - w.x0)), key=lambda w: (round(w.base), w.x0))
                if under and len(under) < 60:
                    p.links.append((under, a, url, to))

    @staticmethod
    def _fields(raw, box):
        """What was typed into form fields and text notes; it is not part of the page's own text."""
        out, rect = [], R.FS_RECTF()
        for k in range(min(R.FPDFPage_GetAnnotCount(raw), 3000)):
            an = R.FPDFPage_GetAnnot(raw, k)
            if not an:
                continue
            try:
                kind = R.FPDFAnnot_GetSubtype(an)
                if kind not in (R.FPDF_ANNOT_WIDGET, R.FPDF_ANNOT_FREETEXT) or R.FPDFAnnot_GetFlags(an) & 2:
                    continue                         # flag 2: hidden
                get = lambda key: _utf16(lambda buf, n: R.FPDFAnnot_GetStringValue(an, key, C.cast(buf, C.POINTER(R.FPDF_WCHAR)) if buf else None, n))
                if kind == R.FPDF_ANNOT_FREETEXT:
                    text = get(b"Contents")
                else:
                    state = get(b"AS")
                    text = ("☐" if state == "Off" else "☒") if state else get(b"V")
                text = " ".join(text.split())
                if not text or not R.FPDFAnnot_GetRect(an, C.byref(rect)):
                    continue
                bx = box(rect.left, rect.bottom, rect.right, rect.top)
                size = max(4.0, min(11.0, .75 * (bx[3] - bx[1])))
                out.append(Word(text, *bx, (bx[1] + bx[3]) / 2 + .35 * size, Style(size, False, False, 0, "", 0, -1), False))
            finally:
                R.FPDFPage_CloseAnnot(an)
        return out

    @staticmethod
    def _cut_off(obj):
        """Does the text lie outside its clipping area? A cropped figure still holds the page it was cut from."""
        clip = R.FPDFPageObj_GetClipPath(obj)
        n = R.FPDFClipPath_CountPaths(clip) if clip else 0
        if not 0 < n < 50:
            return False
        l, b, r, t = (C.c_float() for _ in range(4))
        if not R.FPDFPageObj_GetBounds(obj, l, b, r, t):
            return False
        x, y = C.c_float(), C.c_float()
        for k in range(n):
            m = R.FPDFClipPath_CountPathSegments(clip, k)
            if not 3 < m < 200:
                continue
            xs, ys = [], []
            for j in range(m):
                if R.FPDFPathSegment_GetPoint(R.FPDFClipPath_GetPathSegment(clip, k, j), x, y):
                    xs.append(x.value)
                    ys.append(y.value)
            if xs and max(xs) - min(xs) > 1 and max(ys) - min(ys) > 1 and (
                    r.value < min(xs) or l.value > max(xs) or t.value < min(ys) or b.value > max(ys)):
                return True
        return False

    def _style(self, tp, i, obj, mat, styles):
        name, bold, italic = self._font(obj) if obj else ("", False, False)
        size, angle = R.FPDFText_GetFontSize(tp, i), 0
        if R.FPDFText_GetMatrix(tp, i, C.byref(mat)):
            k = math.hypot(mat.c, mat.d)
            size *= k or 1
            deg = math.degrees(math.atan2(mat.b, mat.a)) % 360
            q = round(deg / 90) % 4
            angle = q if abs((deg - q * 90 + 180) % 360 - 180) < 3 else None
            if abs(mat.c) > .15 * k and angle == 0:
                italic = True       # synthetic slant
        color = 0
        r, g, b, a = C.c_uint(), C.c_uint(), C.c_uint(), C.c_uint()
        if obj:
            if R.FPDFPageObj_GetFillColor(obj, r, g, b, a):
                color = r.value << 16 | g.value << 8 | b.value
            if R.FPDFTextObj_GetTextRenderMode(obj) == 2:
                bold = True
        mcid = R.FPDFPageObj_GetMarkedContentID(obj) if obj else -1
        size = round(size * 2) / 2 if size < 40 else round(size)
        key = (size, bold, italic, color, name, angle, mcid)
        s = styles.get(key)
        if s is None:
            s = styles[key] = Style(*key)
        return s

    @staticmethod
    def _redact(p):
        """Drop dark text under black boxes: a reader cannot see it, so neither should we repeat it."""
        if not p.black:
            return
        hidden, keep = set(), []
        for bb in p.black:
            under = [w for w in p.words if bb[0] <= (w.x0 + w.x1) / 2 <= bb[2] and bb[1] <= w.base - .25 * w.style.size <= bb[3]]
            light = [w for w in under if max(w.style.color >> 16, w.style.color >> 8 & 255, w.style.color & 255) > 120]
            if light and len(light) >= .5 * len(under):
                keep.append(bb)                 # white on black: a table header
            else:
                hidden.update(map(id, under))
        gone = [b for b in p.black if b not in keep]
        if gone:
            p.fills = [f for f in p.fills if f[:4] not in gone]
            p.words = [w for w in p.words if id(w) not in hidden]
        p.black = gone

    # ---- graphics ------------------------------------------------------
    def _graphics(self, raw, p, box):
        objs = [0]
        self.segments = 0
        l, b, r, t = (C.c_float() for _ in range(4))
        ident = (1, 0, 0, 1, 0, 0)
        page_area = p.width * p.height

        def bounds(o, m):
            if not R.FPDFPageObj_GetBounds(o, l, b, r, t):
                return None
            pts = [(l.value, b.value), (r.value, b.value), (l.value, t.value), (r.value, t.value)]
            if m != ident:
                pts = [(m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]) for x, y in pts]
            xs, ys = [q[0] for q in pts], [q[1] for q in pts]
            return box(min(xs), min(ys), max(xs), max(ys))

        def visit(count, get, holder, m, depth):
            for k in range(count(holder)):
                objs[0] += 1
                if objs[0] > MAX_OBJECTS:
                    return
                o = get(holder, k)
                kind = R.FPDFPageObj_GetType(o)
                if kind == R.FPDF_PAGEOBJ_PATH:
                    self._path(o, m, p, box, bounds, page_area)
                elif kind == R.FPDF_PAGEOBJ_IMAGE:
                    bb = bounds(o, m)
                    if bb and bb[2] - bb[0] > 8 and bb[3] - bb[1] > 8:
                        p.images.append(bb)
                    elif bb:
                        self._rule(p, bb)       # some producers draw rules as 1px images
                elif kind == R.FPDF_PAGEOBJ_SHADING:
                    bb = bounds(o, m)
                    if bb and self._thin(bb):
                        self._rule(p, bb)       # and some paint them as gradients
                    elif bb and (bb[2] - bb[0]) * (bb[3] - bb[1]) < .6 * page_area:
                        p.ink.append(bb)
                elif kind == R.FPDF_PAGEOBJ_FORM and depth < 6:
                    fm = R.FS_MATRIX()
                    m2 = m
                    if R.FPDFPageObj_GetMatrix(o, C.byref(fm)):
                        m2 = _mul((fm.a, fm.b, fm.c, fm.d, fm.e, fm.f), m)
                    visit(R.FPDFFormObj_CountObjects, R.FPDFFormObj_GetObject, o, m2, depth + 1)

        visit(R.FPDFPage_CountObjects, R.FPDFPage_GetObject, raw, ident, 0)

    @staticmethod
    def _rule(p, bb):
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        if h <= 2.6 and w > 3 and w > 2 * h:
            p.hrules.append(((bb[1] + bb[3]) / 2, bb[0], bb[2]))
            return True
        if w <= 2.6 and h > 3 and h > 2 * w:
            p.vrules.append(((bb[0] + bb[2]) / 2, bb[1], bb[3]))
            return True
        return False

    def _path(self, o, m, p, box, bounds, page_area):
        fill, stroke = C.c_int(), C.c_int()
        R.FPDFPath_GetDrawMode(o, fill, stroke)
        if not fill.value and not stroke.value:
            return
        bb = bounds(o, m)
        if not bb or bb[2] < 0 or bb[0] > p.width or bb[3] < 0 or bb[1] > p.height:
            return
        r, g, b, a = C.c_uint(), C.c_uint(), C.c_uint(), C.c_uint()
        if bb[3] - bb[1] > .96 * p.height:
            return                                   # page background, comment pane, crop marks
        white = False
        if (R.FPDFPageObj_GetStrokeColor if stroke.value else R.FPDFPageObj_GetFillColor)(o, r, g, b, a):
            white = min(r.value, g.value, b.value) > 250 or a.value < 8
        n = R.FPDFPath_CountSegments(o)
        if self._thin(bb) and n <= 6:
            if not white:
                self._rule(p, bb)
            return
        self.segments += n
        see_through = a.value < 200
        if n > 5000 or self.segments > 60000:       # a plot: its outline is all we need
            p.ink.append(bb)
            return
        # Segment points are in the path's own space; bounds are not.
        om = R.FS_MATRIX()
        if R.FPDFPageObj_GetMatrix(o, C.byref(om)):
            m = _mul((om.a, om.b, om.c, om.d, om.e, om.f), m)
        # Break the path into axis-aligned segments; anything else is drawing ink.
        x, y = C.c_float(), C.c_float()
        segs, subs, curved, start, last = [], [], False, None, None
        for k in range(n):
            s = R.FPDFPath_GetPathSegment(o, k)
            ty = R.FPDFPathSegment_GetType(s)
            R.FPDFPathSegment_GetPoint(s, x, y)
            X, Y = x.value, y.value
            pt = (m[0] * X + m[2] * Y + m[4], m[1] * X + m[3] * Y + m[5])
            if ty == R.FPDF_SEGMENT_MOVETO:
                start = pt
                subs.append([pt])
            elif ty == R.FPDF_SEGMENT_LINETO:
                if last: segs.append((last, pt))
                if subs: subs[-1].append(pt)
            else:
                curved = True
            last = pt
            if R.FPDFPathSegment_GetClose(s) and start and last != start:
                segs.append((last, start))
                last = start
        straight = [box(*u, *v) for u, v in segs]
        axis = not curved and all(q[2] - q[0] < .8 or q[3] - q[1] < .8 for q in straight)
        if not axis:
            if not white:
                p.ink.append(bb)
            return
        if stroke.value and not white:
            for q in straight:
                self._rule(p, q)
        elif fill.value and white:
            if a.value > 200:                       # painted over a black box: that one was only a frame
                p.black = [q for q in p.black if _overlap(q, bb) < .8 * (q[2] - q[0]) * (q[3] - q[1])]
        elif fill.value:
            for q in subs:                      # often every border of a table in one path
                if len(q) < 3:
                    continue
                xs, ys = [z[0] for z in q], [z[1] for z in q]
                bb = box(min(xs), min(ys), max(xs), max(ys))
                if not self._rule(p, bb) and (bb[2] - bb[0]) * (bb[3] - bb[1]) < .7 * page_area:
                    p.fills.append(bb + (r.value << 16 | g.value << 8 | b.value,))
                    if stroke.value == 0 and not see_through and max(r.value, g.value, b.value) < 45 and bb[3] - bb[1] > 5 and bb[2] - bb[0] > 5:
                        p.black.append(bb)

    @staticmethod
    def _thin(bb):
        return bb[2] - bb[0] <= 2.6 or bb[3] - bb[1] <= 2.6

    # ---- structure tree --------------------------------------------------
    def _roles(self, raw, p):
        """Map marked-content ids to H1..H6 where the authoring tool tagged them."""
        tree = R.FPDF_StructTree_GetForPage(raw)
        if not tree:
            return
        try:
            budget = [20000]

            def visit(el, role, depth):
                budget[0] -= 1
                if not el or depth > 40 or budget[0] < 0:
                    return
                ty = _utf16(R.FPDF_StructElement_GetType, el)
                if re.fullmatch(r"H[1-6]?|Title", ty):
                    role = ty
                if role:
                    for k in range(R.FPDF_StructElement_GetMarkedContentIdCount(el)):
                        mc = R.FPDF_StructElement_GetMarkedContentIdAtIndex(el, k)
                        if mc >= 0:
                            p.roles[mc] = role
                for k in range(R.FPDF_StructElement_CountChildren(el)):
                    ch = R.FPDF_StructElement_GetChildAtIndex(el, k)
                    if ch:
                        visit(ch, role, depth + 1)
            for k in range(R.FPDF_StructTree_CountChildren(tree)):
                visit(R.FPDF_StructTree_GetChildAtIndex(tree, k), None, 0)
        finally:
            R.FPDF_StructTree_Close(tree)


def bookmarks(doc) -> list:
    """[(level from 1, title, page index or None)]"""
    out = []
    try:
        for bm in doc.get_toc(max_depth=12):
            title = " ".join((bm.get_title() or "").split())
            try:
                dest = bm.get_dest()
                page = dest.get_index() if dest else None
            except Exception:
                page = None
            if title:
                out.append((bm.level + 1, title, page))
    except Exception:
        pass
    return out


# "1.0BACKGROUND": the gap after a section number is often too small to read as a space
