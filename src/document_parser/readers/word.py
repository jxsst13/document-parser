"""Word (.docx) -> the same Document model, using only the standard library.

Word files state their structure, so this mostly reads it: outline levels,
automatic numbering, merged cells, tracked changes. When an author faked
headings with bold text, the PDF heading engine is applied instead.
"""
from __future__ import annotations

import io
import os
import posixpath
import re
import zipfile
import zlib
from collections import Counter
from xml.etree import ElementTree as ET

from ..model import Link, SUP_OFF, SUP_ON, Cell, Document, Figure, ListItem, Paragraph, Section, Table, plain
from ..structure.contents import CONTENTS
from ..structure.headings import find_headings
from ..structure.titles import CAPTION
from ..structure.lines import PLAIN
from ..structure.links import clean_url, finish_links, set_anchors, text_holders
from ..structure.tables import flatten
from . import symbols

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
W_STRICT = "{http://purl.oclc.org/ooxml/wordprocessingml/main}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
MAX_CELLS = 1_000_000        # rows x columns of one table
MAX_XML = 300 * 1024 * 1024
MAX_MEDIA = 200 * 1024 * 1024
MAX_RATIO = 400              # compressed XML rarely exceeds ~50:1
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".emf", ".wmf", ".svg", ".webp"}


class _Zip:
    def __init__(self, source):
        try:
            self.z = zipfile.ZipFile(io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source)
        except zipfile.BadZipFile as e:
            raise ValueError(f"damaged .docx file: {e}") from None
        self.names = set(self.z.namelist())

    def read(self, name, limit=MAX_XML):
        if name not in self.names:
            return None
        info = self.z.getinfo(name)
        if info.file_size > limit or info.file_size > 5_000_000 and info.file_size > MAX_RATIO * max(1, info.compress_size):
            raise ValueError(f"{name} expands to {info.file_size} bytes; refusing to read it")
        try:
            with self.z.open(info) as f:
                data = f.read(limit + 1)
        except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, OSError) as e:
            raise ValueError(f"damaged .docx file: {name}: {e}") from None
        if len(data) > limit:
            raise ValueError(f"{name} is larger than it claims; refusing to read it")
        return data

    def xml(self, name):
        data = self.read(name)
        if data is None:
            return None
        # Word never writes a DTD; one here means an entity-expansion or external-entity attempt.
        # (The whole part is searched: padding could push the declaration out of a fixed window.)
        if re.search(rb"<!\s*(DOCTYPE|ENTITY)", data.replace(b"\x00", b"") if b"\x00" in data else data, re.I):
            raise ValueError(f"{name} contains a DTD; refusing to parse it")
        if W_STRICT[1:-1].encode() in data[:20000]:
            data = data.replace(W_STRICT[1:-1].encode(), W[1:-1].encode()).replace(
                b"http://purl.oclc.org/ooxml/officeDocument/relationships", RID[1:-1].encode()).replace(
                b"http://purl.oclc.org/ooxml/drawingml/main", A[1:-1].encode())
        try:
            return ET.fromstring(data)
        except ET.ParseError as e:
            raise ValueError(f"damaged .docx file: {name}: {e}") from None


def _val(el, tag, default=None):
    x = el.find(W + tag) if el is not None else None
    return default if x is None else x.get(W + "val", "true")


def _on(el, tag):
    v = _val(el, tag)
    return None if v is None else v not in ("0", "false", "none", "off")


def _font(rp):
    f = rp.find(W + "rFonts") if rp is not None else None
    return f.get(W + "ascii") or f.get(W + "hAnsi") if f is not None else None


def _math(el):
    """An equation on one line: (a)/(b), x^(2), x_(i), √(x)."""
    def part(e, tag):
        x = e.find(M + tag)
        return "" if x is None else _math(x)

    def wrap(s):
        return s if re.fullmatch(r"[\w.]*", s) else f"({s})"
    out = []
    for x in el:
        t = x.tag.replace(M, "")
        if t == "t":
            out.append(x.text or "")
        elif t == "f":
            out.append(f"{wrap(part(x, 'num'))}/{wrap(part(x, 'den'))}")
        elif t in ("sSup", "sSub", "sSubSup"):
            out.append(part(x, "e") + (f"_{wrap(part(x, 'sub'))}" if t != "sSup" else "") + (f"^{wrap(part(x, 'sup'))}" if t != "sSub" else ""))
        elif t == "rad":
            deg = part(x, "deg")
            out.append(f"√{'[' + deg + ']' if deg else ''}({part(x, 'e')})")
        elif t == "d":
            pr = x.find(M + "dPr")
            ch = lambda k, d: d if pr is None or pr.find(M + k) is None else pr.find(M + k).get(M + "val", d)
            out.append(ch("begChr", "(") + ", ".join(_math(e) for e in x.findall(M + "e")) + ch("endChr", ")"))
        elif t == "nary":
            pr = x.find(f"{M}naryPr/{M}chr")
            out.append(f"{pr.get(M + 'val', '∫') if pr is not None else '∫'}_{wrap(part(x, 'sub'))}^{wrap(part(x, 'sup'))} {part(x, 'e')}")
        elif not t.endswith("Pr"):
            out.append(_math(x))
    return "".join(out)


def _int(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError, OverflowError):
        return default


class _Styles:
    def __init__(self, root):
        self.s = {}
        self.default = None
        self.base_size = 10.0
        if root is None:
            return
        rpr = root.find(f"{W}docDefaults/{W}rPrDefault/{W}rPr")
        self.base_size = _int(_val(rpr, "sz"), 20) / 2
        for st in root.iter(W + "style"):
            sid = st.get(W + "styleId")
            ppr, rp = st.find(W + "pPr"), st.find(W + "rPr")
            num = ppr.find(W + "numPr") if ppr is not None else None
            self.s[sid] = dict(name=(_val(st, "name") or "").lower(), base=_val(st, "basedOn"), type=st.get(W + "type"),
                               lvl=_val(ppr, "outlineLvl"), num=_val(num, "numId"), ilvl=_val(num, "ilvl"),
                               size=_val(rp, "sz"), bold=_on(rp, "b"), italic=_on(rp, "i"), caps=_on(rp, "caps"), strike=_on(rp, "strike"), font=_font(rp),
                               under=_on(rp, "u"), vanish=_on(rp, "vanish"), sup=_val(rp, "vertAlign"))
            if st.get(W + "type") == "paragraph" and st.get(W + "default") in ("1", "true"):
                self.default = sid

    def get(self, sid, key):
        seen = set()
        while sid in self.s and sid not in seen:
            seen.add(sid)
            v = self.s[sid][key]
            if v is not None and v != "":
                return v
            sid = self.s[sid]["base"]
        return None

    def heading(self, sid):
        """0 = body text, else 1-based level."""
        seen = set()
        while sid in self.s and sid not in seen:
            seen.add(sid)
            st = self.s[sid]
            if st["lvl"] is not None:
                n = _int(st["lvl"], 9)
                return n + 1 if n < 9 else 0
            m = re.fullmatch(r"heading (\d)", st["name"])
            if m:
                return int(m.group(1))
            sid = st["base"]
        return 0


def _alpha(n):
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(97 + r) + s
    return s


def _romanize(n):
    out = ""
    for v, r in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
                 (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while n >= v:
            out, n = out + r, n - v
    return out


class _Numbering:
    """Word stores 'item of list 7, level 2' and computes '4.2.1' on screen; so do we."""

    def __init__(self, root):
        self.abstract, self.num, self.count = {}, {}, {}
        if root is None:
            return
        for a in root.findall(W + "abstractNum"):
            lv = {}
            for l in a.findall(W + "lvl"):
                lv[_int(l.get(W + "ilvl"))] = self.level(l)
            self.abstract[a.get(W + "abstractNumId")] = lv
        for n in root.findall(W + "num"):
            over = {_int(o.get(W + "ilvl")): _int(_val(o, "startOverride"), None) for o in n.findall(W + "lvlOverride")}
            own = {_int(o.get(W + "ilvl")): self.level(o.find(W + "lvl")) for o in n.findall(W + "lvlOverride") if o.find(W + "lvl") is not None}
            self.num[n.get(W + "numId")] = (_val(n, "abstractNumId"), over, own)

    @staticmethod
    def level(l):
        return _int(_val(l, "start"), 1), _val(l, "numFmt", "decimal"), _val(l, "lvlText", ""), _on(l, "isLgl")

    def next(self, num_id, ilvl):
        """-> (marker text, is_bullet) or None"""
        if num_id not in self.num or num_id == "0":
            return None
        aid, over, own = self.num[num_id]
        levels = {**self.abstract.get(aid, {}), **own}
        if ilvl not in levels:
            return None
        c = self.count.setdefault(aid, {})
        for o, start in over.items():             # a restart applies the first time the list is used
            if start is not None and (num_id, o) not in c:
                c[num_id, o] = True
                c[o] = start - 1
        c[ilvl] = c.get(ilvl, levels[ilvl][0] - 1) + 1
        for k in [k for k in c if isinstance(k, int) and k > ilvl]:
            del c[k]
        _, kind, text, legal = levels[ilvl]
        if kind == "bullet":
            return "-", True
        if kind == "none":
            return text, False

        def put(m):
            k = int(m.group(1)) - 1
            start, f, *_ = levels.get(k, (1, "decimal", "", None))
            n = c.setdefault(k, start)
            if legal:
                f = "decimal"
            r = {"lowerLetter": _alpha, "upperLetter": lambda n: _alpha(n).upper(), "lowerRoman": _romanize,
                 "upperRoman": lambda n: _romanize(n).upper(), "decimalZero": lambda n: f"{n:02d}"}.get(f, str)
            return r(min(n, 100000))
        return re.sub(r"%(\d)", put, text), False


class _P:
    """What the heading engine needs to know about a paragraph."""
    def __init__(self, text, size, bold, italic, under, page):
        self.text, self.size, self.bold, self.italic, self.underline, self.page = text, size, bold, italic, under, page
        self.color = self.level = self.depth = 0
        self.item = self.tag = self.key = None
        self.dead = self.shared_row = self.apart = self.runin = False
        self.air, self.source, self.conf, self.body_size, self.marker = True, "", 0., size, None
        self.nlines = 1 + len(text) // 95
        self.ilvl, self.style, self.notes = 0, "", ()
        self.names, self.linked = (), ()
        self.distinct = False


class _Reader:
    def __init__(self, zf, images, image_dir):
        self.zf, self.images, self.image_dir = zf, images, image_dir
        rels = zf.xml("_rels/.rels")
        main = "word/document.xml"
        for r in rels if rels is not None else ():
            if r.get("Type", "").endswith("/officeDocument"):
                main = r.get("Target", main).lstrip("/")
        self.main, base = main, posixpath.dirname(main)
        self.base = base
        self.styles = _Styles(zf.xml(f"{base}/styles.xml"))
        self.nums = _Numbering(zf.xml(f"{base}/numbering.xml"))
        self.rels, self.urls = {}, {}
        rr = zf.xml(f"{base}/_rels/{posixpath.basename(main)}.rels")
        for r in rr if rr is not None else ():
            if r.get("TargetMode") != "External":
                self.rels[r.get("Id")] = r.get("Target", "")
            else:
                self.urls[r.get("Id")] = clean_url(r.get("Target", ""))
        self.page = 1
        self.out = []                 # _P | Table | Figure
        self.saved, self.spent = {}, 0
        self.names, self.linked = [], []   # bookmarks and (words, url, bookmark) met since the last paragraph
        self.fields = []              # stack of open fields; True while inside a contents field
        self.warnings = []
        self.cell_links, self.cell_names = [], []
        self.notes = {}
        for kind in ("footnote", "endnote"):
            root = zf.xml(f"{base}/{kind}s.xml")
            for n in root if root is not None else ():
                if n.get(W + "type") in (None, "normal"):
                    self.notes[kind, n.get(W + "id")] = " ".join(self.runs(p)[0].strip() for p in n.iter(W + "p"))
                    self.page, self.fields = 1, []
        self.names, self.linked = [], []

    # ---- inline content
    def runs(self, p, sid=None):
        """-> (text, weights, figures, notes, textboxes)"""
        parts, figs, notes, boxes = [], [], [], []
        weight = Counter()
        codes = []                              # open fields: [instruction, where their result starts]

        def link(start, url, name):
            words = re.sub(r"\s+", " ", "".join(parts[start:])).strip()
            if words and (url or name):
                self.linked.append((words, url, "" if url else name))

        def field(code, start):
            m = re.match(r'\s*(HYPERLINK|REF|PAGEREF|NOTEREF)\s+(?:(\\l)\s+)?"?([^"\s]+)', code)
            if m and m[1] == "HYPERLINK":
                name = m[2] or re.search(r'\\l\s+"?([^"\s]+)', code)
                link(start, "" if m[2] else clean_url(m[3]), m[3] if m[2] else name[1] if name else "")
            elif m and m[1] == "REF":
                link(start, "", m[3])

        def walk(el, depth):
            if depth > 60:
                return
            for x in el:
                t = x.tag
                if t in (W + "del", W + "moveFrom", W + "pPr", W + "rPr", MC + "Fallback", W + "instrText", W + "delText"):
                    continue                    # deleted by a tracked change, or duplicated content
                if t == W + "r":
                    run(x, depth)
                elif t == M + "oMath":
                    s = _math(x)
                    if s and not any(self.fields):
                        parts.append(f" {s} ")
                        weight[self.styles.base_size, False, False, False] += len(s)
                elif t == W + "txbxContent":
                    boxes.append(x)
                elif t == W + "bookmarkStart":
                    self.names.append(x.get(W + "name") or "")
                elif t in (W + "hyperlink", W + "fldSimple"):
                    start = len(parts)
                    walk(x, depth + 1)
                    if t == W + "fldSimple":
                        field(x.get(W + "instr") or "", start)
                    else:
                        link(start, self.urls.get(x.get(RID + "id"), ""), x.get(W + "anchor") or "")
                else:
                    walk(x, depth + 1)

        def run(r, depth):
            rp = r.find(W + "rPr")
            rs = _val(rp, "rStyle")

            def prop(tag, key):
                v = _on(rp, tag)
                if v is None and rs:
                    v = self.styles.get(rs, key)
                return v if v is not None else self.styles.get(sid, key)
            for x in r:                             # field marks count even in hidden text
                if x.tag == W + "fldChar":
                    k = x.get(W + "fldCharType")
                    if k == "begin":
                        self.fields.append(False)
                        codes.append(["", None])
                        box = x.find(f"{W}ffData/{W}checkBox")
                        if box is not None:
                            on = _on(box, "checked")
                            parts.append(("☒" if (_on(box, "default") if on is None else on) else "☐") + " ")
                    elif k == "separate" and codes:
                        codes[-1][1] = len(parts)
                    elif k == "end" and self.fields:
                        self.fields.pop()
                        if codes:
                            code, start = codes.pop()
                            if start is not None:
                                field(code, start)
                elif x.tag == W + "instrText" and self.fields and re.match(r"\s*TOC\b", x.text or ""):
                    self.fields[-1] = True
                if x.tag == W + "instrText" and codes:
                    codes[-1][0] += x.text or ""
            if prop("vanish", "vanish") or any(self.fields):
                return
            fonts = rp.find(W + "rFonts") if rp is not None else None
            font = (fonts.get(W + "ascii") or fonts.get(W + "hAnsi")) if fonts is not None else None
            table = symbols.kind(font or self.styles.get(rs, "font") or self.styles.get(sid, "font") or "")
            sup = (_val(rp, "vertAlign") or (self.styles.get(rs, "sup") if rs else None)) == "superscript"
            buf = []
            for x in r:
                t = x.tag
                if t == W + "t":
                    s = x.text or ""
                    if table is not None or any("\uf000" <= c <= "\uf0ff" for c in s):
                        s = "".join(c if c.isspace() else symbols.translate(ord(c), table) or c for c in s)
                    buf.append(s)
                elif t in (W + "tab", W + "br", W + "cr", W + "ptab"):
                    if t == W + "br" and x.get(W + "type") == "page":
                        self.page += 1
                    buf.append(" ")
                elif t == W + "noBreakHyphen":
                    buf.append("-")
                elif t == W + "sym":
                    c = _int_hex(x.get(W + "char"))
                    buf.append(symbols.translate(c, symbols.kind(x.get(W + "font") or "")) or (chr(c) if 32 <= c < 0xE000 else ""))
                elif t == W + "lastRenderedPageBreak":
                    self.page += 1
                elif t in (W + "footnoteReference", W + "endnoteReference"):
                    k = (t[len(W):-9], x.get(W + "id"))
                    if k in self.notes:
                        notes.append(k)
                        buf.append(SUP_ON + str(self.note_no(k)) + SUP_OFF)
                elif t in (W + "drawing", W + "pict", W + "object") or t == MC + "AlternateContent":
                    for bl in x.iter(A + "blip"):
                        rid = bl.get(RID + "embed")
                        if rid in self.rels:
                            d = next(x.iter(WP + "docPr"), None)
                            figs.append((rid, (d.get("descr") or "") if d is not None else ""))
                    walk(x, depth + 1)
            s = "".join(buf)
            if s:
                if prop("caps", "caps"):
                    s = "".join(c if c in "µμ" else c.upper() for c in s)      # Μ would read as M: µg -> MG
                if (prop("strike", "strike") or prop("dstrike", "strike")) and s.strip():
                    s = f"~~{s.strip()}~~" + (" " if s[-1:].isspace() else "")
                if sup and s.strip() and SUP_ON not in s:
                    s = SUP_ON + s.strip() + SUP_OFF
                parts.append(s)
                k = len(s.strip())
                size = _int(_val(rp, "sz") or (self.styles.get(rs, "size") if rs else None) or self.styles.get(sid, "size"),
                            2 * self.styles.base_size) / 2
                weight[size, bool(prop("b", "bold")), bool(prop("i", "italic")), bool(prop("u", "under"))] += k
        walk(p, 0)
        text = re.sub(r"\s+", " ", "".join(parts)).replace(SUP_OFF + SUP_ON, "")
        return text.strip(), weight, figs, notes, boxes

    def note_no(self, k):
        order = self.__dict__.setdefault("_order", {})
        return order.setdefault(k, len(order) + 1)

    # ---- blocks
    def body(self, el, depth=0):
        if depth > 40:
            return
        for x in el:
            t = x.tag
            if t == W + "p":
                self.paragraph(x, depth)
            elif t == W + "bookmarkStart":
                self.names.append(x.get(W + "name") or "")
            elif t == W + "tbl":
                self.out.append(self.table(x, depth))
            elif t == W + "sdt":
                gal = x.find(f"{W}sdtPr/{W}docPartObj/{W}docPartGallery")
                if gal is not None and "Contents" in (gal.get(W + "val") or ""):
                    pages = sum(1 for _ in x.iter(W + "lastRenderedPageBreak"))
                    self.page += pages
                    continue
                c = x.find(W + "sdtContent")
                if c is not None:
                    self.body(c, depth + 1)
            elif t in (W + "ins", W + "customXml", W + "smartTag", W + "moveTo"):
                self.body(x, depth + 1)

    def paragraph(self, p, depth):
        ppr = p.find(W + "pPr")
        if ppr is not None and ppr.find(f"{W}rPr/{W}del") is not None and not any(True for _ in p.iter(W + "t")):
            return
        sid = _val(ppr, "pStyle") or self.styles.default
        name = self.styles.s.get(sid, {}).get("name", "")
        if any(self.fields) and self.styles.heading(sid) and not name.startswith("toc"):
            self.fields = []                       # the contents field was never closed
        was_toc = any(self.fields)
        text, weight, figs, notes, boxes = self.runs(p, sid)
        if not text and (was_toc or any(self.fields)) or re.fullmatch(r"toc \d|table of figures|toc heading", name):
            return
        lv = _val(ppr, "outlineLvl")
        level = (_int(lv, 9) + 1) % 10 if lv is not None else self.styles.heading(sid)
        num = ppr.find(W + "numPr") if ppr is not None else None
        nid = _val(num, "numId") or self.styles.get(sid, "num")
        il = _val(num, "ilvl") or self.styles.get(sid, "ilvl")
        il = _int(il if il is not None else (level - 1 if level and nid else 0))
        mark = self.nums.next(nid, il) if nid and (text or figs) else None
        if text:
            top = weight.most_common(1)[0][0] if weight else (self.styles.base_size, False, False, False)
            tot = sum(weight.values()) or 1
            share = lambda k: sum(n for q, n in weight.items() if q[k]) > .85 * tot
            b = _P(text, top[0], share(1), share(2), share(3), self.page)
            b.level, b.style, b.notes = level, name, notes
            b.names, b.linked, self.names, self.linked = self.names, self.linked, [], []
            if level and mark and not mark[1] and mark[0].strip():
                b.text = f"{mark[0].strip()} {text}"
            elif mark and mark[0].strip():
                b.marker, b.ilvl = mark[0].strip(), il
            else:
                m = re.match(r"^([-–•‣◦●○■□☐☑☒✓✗▪▫➢➤►❖*·\uf0b7\uf0a7\uf0d8]|\(?(?:\d{1,2}|[a-z]|[ivx]{1,4})[.)])\s+", text)
                if m and not level:
                    b.marker, b.text = ("-" if m.group(1) in PLAIN or ord(m.group(1)[0]) > 0xE000 else m.group(1)), text[m.end():]
            self.out.append(b)
        if self.images != "ignore":
            for rid, alt in figs:
                f = Figure(self.page, (), text=alt)
                f.path = self.save(rid)
                self.out.append(f)
        for k in notes:
            n = _P(f"{SUP_ON}{self.note_no(k)}{SUP_OFF} {self.notes[k]}", 0, False, False, False, self.page)
            n.style = "footnote"
            self.out.append(n)
        for bx in boxes:
            self.body(bx, depth + 1)

    def save(self, rid):
        if self.images != "extract":
            return None
        if rid in self.saved:
            return self.saved[rid]
        name = posixpath.normpath(posixpath.join(self.base, self.rels[rid])) if not self.rels[rid].startswith("/") else self.rels[rid][1:]
        ext = posixpath.splitext(name)[1].lower()
        path = self.saved.get(name)
        if path is None and ext in IMAGE_EXT and self.spent < MAX_MEDIA:
            data = self.zf.read(name, MAX_MEDIA)
            if data:
                self.spent += len(data)
                if self.spent >= MAX_MEDIA:
                    self.warnings.append("Images add up to more than 200 MB; the remaining ones were not written.")
                os.makedirs(self.image_dir, exist_ok=True)
                # our own file name: the one inside the archive is not trusted
                path = os.path.join(self.image_dir, f"image{len(set(filter(None, self.saved.values()))) + 1:04d}{ext}")
                with open(path, "wb") as f:
                    f.write(data)
        self.saved[rid] = self.saved[name] = path
        return path

    def cell_text(self, tc, depth):
        """Text of a cell; nested tables are flattened into it."""
        keep, self.out = self.out, []
        self.body(tc, depth + 1)
        got, self.out = self.out, keep
        parts, figs = [], []
        for b in got:
            if isinstance(b, Table):
                parts.append(flatten(b))
            elif isinstance(b, Figure):
                figs.append(b)
            else:
                parts.append((b.marker + " " if b.marker else "") + b.text)
                self.cell_links += b.linked
                self.cell_names += b.names
        return " ".join(x for x in parts if x), figs

    def table(self, tbl, depth):
        rows, head, figs = [], 0, []
        keep, self.cell_links, self.cell_names = (self.cell_links, self.cell_names), [], []
        names = []
        start = self.page

        def trs(el):
            for x in el:
                if x.tag == W + "tr":
                    if x.find(f"{W}trPr/{W}del") is None:
                        yield x
                elif x.tag in (W + "sdt", W + "sdtContent", W + "ins", W + "customXml"):
                    yield from trs(x)

        def tcs(el):
            for x in el:
                if x.tag == W + "tc":
                    yield x
                elif x.tag in (W + "sdt", W + "sdtContent", W + "ins", W + "customXml"):
                    yield from tcs(x)
        open_, cells, ncol = {}, [], 0
        for i, tr in enumerate(trs(tbl)):
            trp = tr.find(W + "trPr")
            if _on(trp, "tblHeader") and head == i:
                head += 1
            j = min(_int(_val(trp, "gridBefore")), 200)
            for tc in tcs(tr):
                tp = tc.find(W + "tcPr")
                span = max(1, min(_int(_val(tp, "gridSpan"), 1), 200))
                vm = tp.find(W + "vMerge") if tp is not None else None
                text, fs = self.cell_text(tc, depth)
                figs += fs
                links, self.cell_links = [Link(w, url, name) for w, url, name in self.cell_links], []
                names, self.cell_names = names + self.cell_names, []
                if vm is not None and vm.get(W + "val") != "restart" and j in open_:
                    c = open_[j]
                    c.rowspan = i - c.row + 1
                    if text:
                        c.raw = (c.raw + " " + text).strip()
                        c.links += links
                else:
                    c = Cell(i, j, text, 1, span, links)
                    cells.append(c)
                    for k in range(j, j + span):
                        open_.pop(k, None)
                    if vm is not None:
                        open_[j] = c
                j += span
            ncol = max(ncol, j)
            rows.append(i)
            if len(rows) * ncol > MAX_CELLS:
                raise ValueError(f"a table of {len(rows)} x {ncol} cells; refusing to build it")
        t = Table(start, (), len(rows), ncol, cells, max(1, head))
        t.pages, t.method = list(range(start, self.page + 1)), "word"
        t.figs, t.names = figs, names
        self.cell_links, self.cell_names = keep
        return t


def _int_hex(v):
    try:
        return int(v, 16)
    except (TypeError, ValueError):
        return 0


def parse_docx(source, images="reference", image_dir=None, **unsupported) -> Document:
    if images not in ("ignore", "reference", "extract"):
        raise ValueError("images must be 'ignore', 'reference' or 'extract'")
    if images == "extract" and not image_dir:
        raise ValueError("images='extract' needs image_dir")
    bad = [k for k, v in unsupported.items() if v not in (None, False)]
    if bad:
        raise TypeError(f"option(s) not available for Word files: {', '.join(sorted(bad))}")
    zf = _Zip(source)
    try:
        rd = _Reader(zf, images, image_dir)
        root = zf.xml(rd.main)
        body = root.find(W + "body") if root is not None else None
        if body is None:
            raise ValueError("not a Word document (no document body found)")
        rd.body(body)
        return _build(rd)
    finally:
        zf.z.close()


def _build(rd):
    out = rd.out
    paras = [b for b in out if isinstance(b, _P)]
    sizes = Counter()
    for b in paras:
        if b.style != "footnote":
            sizes[b.size, b.bold] += len(b.text)
    (bsize, bbold), _ = sizes.most_common(1)[0] if sizes else ((rd.styles.base_size, False), 0)
    title = next((b for b in paras[:40] if b.style == "title"), None)
    real = [b for b in paras if b.level]
    if not real:
        if title is None:
            big = max(paras[:12], key=lambda b: b.size, default=None)
            if big is not None and big.size >= bsize + 3 and sum(1 for b in paras if b.size == big.size) == 1:
                title = big
                big.dead = True
        _infer(out, paras, bsize, bbold)
        for b in paras:
            if b.source:
                b.source = "style"
    if title is None and not any(b.level for b in paras[:2]):
        big = max((b for b in paras[:12] if not b.level), key=lambda b: b.size, default=None)
        if big is not None and big.size >= bsize + 3:
            title = big
    doc_title = None
    if title is not None:
        doc_title = plain(title.text)
        title.dead, title.level = True, 0
    root = Section("", 0, 1)
    stack, _prev = [root], None
    items = [b for b in out if not getattr(b, "dead", False)]
    _attach_captions(items)
    # close level gaps the way the PDF side does
    trail, home = [], {}                      # home: bookmark -> the section it is in
    for b in out:
        if getattr(b, "dead", False):         # a caption: its bookmark belongs to the table beside it
            near = next((q for q in items if q is not b and getattr(q, "caption", None) == plain(b.text)), None)
            if near is not None:
                near.names = [*getattr(near, "names", ()), *b.names]
    for b in items:
        if not isinstance(b, _P):
            stack[-1].blocks.append(b)
            home.update((n, stack[-1]) for n in getattr(b, "names", ()))
            for f in getattr(b, "figs", ()):
                stack[-1].blocks.append(f)
            continue
        if b.dead or CONTENTS.match(b.text) and b.level:
            continue
        if b.level:
            while trail and trail[-1] >= b.level:
                trail.pop()
                stack.pop()
            trail.append(b.level)
            s = Section(plain(b.text), len(trail), b.page, (), b.source or "word", .95 if not b.source else .7, parent=stack[-1])
            stack[-1].children.append(s)
            stack.append(s)
        else:
            links = [Link(w, url, name) for w, url, name in b.linked]
            stack[-1].blocks.append(ListItem(b.page, (), b.text, b.marker, min(b.ilvl, 8), links) if b.marker else Paragraph(b.page, (), b.text, links))
        home.update((n, stack[-1]) for n in b.names)
    d = Document(root, doc_title, rd.page, rd.warnings)
    set_anchors(d)
    for s, _, h in text_holders(d):                # so far .section held a bookmark
        for l in h.links:
            l.section = home[l.section].id if l.section in home and home[l.section] is not s else ""
        h.links = [l for l in h.links if l.url or l.section]
    finish_links(d)
    return d


def _infer(out, paras, bsize, bbold):
    """No heading styles used: fall back to typography, as for PDFs."""
    seq = []
    for b in out:
        if isinstance(b, _P):
            b.body_size = bsize
            b.distinct = b.size >= bsize + .8 or b.bold and not bbold or b.underline or b.text.isupper() and len(b.text) > 3
            b.dead = b.dead or b.style in ("footnote", "caption")
            if b.marker and not re.match(r"^[\dA-Z]", b.marker):
                b.distinct = False
            elif b.marker and b.distinct:
                b.text, b.marker = f"{b.marker} {b.text}", None
            seq.append(b)
        else:
            h = _P("", bsize, False, False, False, b.page)
            h.item = b
            seq.append(h)
    body = _P("", bsize, bbold, False, False, 0)
    pages = {b.page for b in seq}
    # page numbers in Word are 1-based; the engine treats page 0 as the cover
    find_headings(seq, body, [], [], len(pages), True)
    for b in paras:
        if b.style in ("footnote", "caption"):
            b.dead = False


def _attach_captions(items):
    for i, b in enumerate(items):
        if not isinstance(b, _P) or b.level or not (b.style == "caption" or CAPTION.match(b.text)) or len(b.text) > 600:
            continue
        fig = b.text[:3].lower() in ("fig", "sch")
        for j in ((i - 1, i + 1) if fig else (i + 1, i - 1)):
            if 0 <= j < len(items) and not isinstance(items[j], _P) and isinstance(items[j], Figure) == fig and not items[j].caption:
                items[j].caption = plain(b.text)
                b.dead = True
                break
