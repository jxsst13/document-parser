"""A very small PDF writer, so tests state exactly what is on the page and need no binary fixtures."""
import zlib

from document_parser import parse

FONTS = {"r": "Helvetica", "b": "Helvetica-Bold", "i": "Helvetica-Oblique", "t": "Times-Roman", "s": "Symbol", "z": "ZapfDingbats"}


class PDF:
    def __init__(self, width=612, height=792):
        self.w, self.h = width, height
        self.pages, self.marks, self.links = [], [], []

    def page(self, rotate=0):
        self.pages.append(([], rotate))
        return self

    def _op(self, s):
        self.pages[-1][0].append(s)
        return self

    def text(self, x, y, s, size=11, font="r", color=(0, 0, 0), angle=0):
        """y is measured from the top, to the baseline."""
        if isinstance(s, str):
            s = s.encode("cp1252")
        s = s.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        m = {0: "1 0 0 1", 90: "0 1 -1 0", 270: "0 -1 1 0"}[angle]
        return self._op(f"BT {color[0]} {color[1]} {color[2]} rg /{font} {size} Tf {m} {x} {self.h - y} Tm (".encode() + s + b") Tj ET")

    def para(self, x, y, lines, size=11, font="r", lead=1.2):
        for n, l in enumerate(lines):
            self.text(x, y + n * size * lead, l, size, font)
        return self

    def line(self, x0, y0, x1, y1, w=.7):
        return self._op(f"{w} w 0 0 0 RG {x0} {self.h - y0} m {x1} {self.h - y1} l S".encode())

    def rect(self, x0, y0, x1, y1, fill=(0, 0, 0)):
        return self._op(f"{fill[0]} {fill[1]} {fill[2]} rg {x0} {self.h - y1} {x1 - x0} {y1 - y0} re f".encode())

    def curve(self, x0, y0, x1, y1):
        h = self.h
        return self._op(f"1 w {x0} {h - y0} m {x0} {h - y1} {x1} {h - y0} {x1} {h - y1} c S".encode())

    def image(self, x, y, w, h):
        return self._op(f"q {w} 0 0 {h} {x} {self.h - y - h} cm /Im Do Q".encode())

    def grid(self, xs, ys, rows, size=10, pad=4):
        """A fully ruled table."""
        for x in xs:
            self.line(x, ys[0], x, ys[-1])
        for y in ys:
            self.line(xs[0], y, xs[-1], y)
        for i, r in enumerate(rows):
            for j, c in enumerate(r):
                if c:
                    self.text(xs[j] + pad, ys[i] + size + 3, c, size)
        return self

    def link(self, x0, y0, x1, y1, page=None, y=0, url=None, on=0):
        """A clickable area on page `on` (the first is 0), to a height on another page or to an address."""
        to = f"/A << /S /URI /URI ({url}) >>".replace("(b)", "\\(b\\)") if url else (page, self.h - y)
        self.links.append((on, (x0, self.h - y1, x1, self.h - y0), to))
        return self

    def bookmark(self, level, title, page):
        self.marks.append((level, title, page))
        return self

    def build(self):
        objs = [None, None]                     # 1 catalog, 2 pages
        def add(b):
            objs.append(b)
            return len(objs)
        fonts = {k: add(f"<< /Type /Font /Subtype /Type1 /BaseFont /{v}".encode() +
                        (b"" if k in "sz" else b" /Encoding /WinAnsiEncoding") + b" >>") for k, v in FONTS.items()}
        px = zlib.compress(bytes(range(48)))
        im = add(b"<< /Type /XObject /Subtype /Image /Width 4 /Height 4 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode /Length %d >>\nstream\n" % len(px) + px + b"\nendstream")
        res = "<< /Font << " + " ".join(f"/{k} {n} 0 R" for k, n in fonts.items()) + f" >> /XObject << /Im {im} 0 R >> >>"
        kids = []
        first = len(objs) + len(self.links) + 2          # page objects follow, two objects each
        areas = {}
        for n, r, to in self.links:
            to = to if isinstance(to, str) else f"/Dest [{first + 2 * (to[0] - 1)} 0 R /XYZ 0 {to[1]} 0]"
            areas.setdefault(n, []).append(add(f"<< /Type /Annot /Subtype /Link /Rect [{r[0]} {r[1]} {r[2]} {r[3]}] {to} >>".encode()))
        for n, (ops, rot) in enumerate(self.pages):
            annots = " /Annots [" + " ".join(f"{a} 0 R" for a in areas[n]) + "]" if n in areas else ""
            data = zlib.compress(b"\n".join(ops))
            c = add(b"<< /Filter /FlateDecode /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
            kids.append(add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.w} {self.h}] /Rotate {rot} /Resources {res} /Contents {c} 0 R{annots} >>".encode()))
        outline = ""
        if self.marks:
            root = len(objs) + 1
            ids = [root + 1 + n for n in range(len(self.marks))]
            objs.append(b"")
            parent, last, info = {0: root}, {}, []
            for n, (lv, title, pg) in enumerate(self.marks):
                info.append(dict(t=title, p=pg, parent=parent[lv - 1], prev=last.get((lv, parent[lv - 1])), next=None, first=None, last=None))
                if info[-1]["prev"]:
                    info[ids.index(info[-1]["prev"])]["next"] = ids[n]
                if lv > 1:
                    q = info[ids.index(parent[lv - 1])]
                    q["first"] = q["first"] or ids[n]
                    q["last"] = ids[n]
                last[lv, parent[lv - 1]] = ids[n]
                parent[lv] = ids[n]
            tops = [i for i, m in zip(ids, self.marks) if m[0] == 1]
            objs[root - 1] = f"<< /Type /Outlines /First {tops[0]} 0 R /Last {tops[-1]} 0 R /Count {len(tops)} >>".encode()
            for d in info:
                refs = "".join(f" /{k.capitalize()} {d[k]} 0 R" for k in ("parent", "prev", "next", "first", "last") if d[k])
                objs.append(f"<< /Title ({d['t']}) /Dest [{kids[d['p'] - 1]} 0 R /Fit]{refs} >>".encode())
            outline = f" /Outlines {root} 0 R"
        objs[0] = f"<< /Type /Catalog /Pages 2 0 R{outline} >>".encode()
        objs[1] = f"<< /Type /Pages /Count {len(kids)} /Kids [{' '.join(f'{k} 0 R' for k in kids)}] >>".encode()
        out, at = bytearray(b"%PDF-1.4\n"), []
        for n, o in enumerate(objs, 1):
            at.append(len(out))
            out += b"%d 0 obj\n" % n + o + b"\nendobj\n"
        x = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % a for a in at)
        out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
        return bytes(out)


LOREM = ("Participants will be assessed at every visit for safety and for efficacy by",
         "trained staff who are not aware of the treatment that has been assigned to",
         "them, and all results are recorded in the electronic case report form.")


def report(sections, contents=None, per_page=3, numbers=True, styles=None):
    """A plain report. sections: [(level, number, title)]; contents: None | 'indent' | 'flat' | the x of each entry."""
    styles = styles or {1: (16, "b"), 2: (13, "b"), 3: (11, "b")}
    d = PDF()
    d.page().text(150, 200, "A Study of Something", 24, "b")
    label = lambda n, t: f"{n} {t}" if numbers else t
    if contents:
        d.page().text(72, 80, "Table of Contents", 14, "b")
        for k, (lv, n, t) in enumerate(sections):
            x = contents[k] if isinstance(contents, list) else 72 + (18 * (lv - 1) if contents == "indent" else 0)
            s = label(n, t)
            y = 110 + 15 * (k % 40)
            if k and k % 40 == 0:
                d.page()
            d.text(x, y, s + " " + "." * (90 - len(s)), 10).text(530, y, str(k // per_page + 1), 10)
    for k, (lv, n, t) in enumerate(sections):
        if k % per_page == 0:
            d.page().text(72, 40, "Confidential", 8).text(500, 760, f"Page {k // per_page + 1}", 8)
        y = 90 + (k % per_page) * 220
        size, font = styles[lv]
        d.text(72, y, label(n, t), size, font).para(72, y + 28, LOREM).para(72, y + 88, LOREM)
    return d


def md(d, **kw):
    """The Markdown of a PDF drawn here, or of the bytes of any file."""
    return parse(d.build() if isinstance(d, PDF) else d, **kw).to_markdown()
