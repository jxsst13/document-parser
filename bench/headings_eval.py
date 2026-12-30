"""Heading accuracy with and without number prefixes, on the same real documents.

Reference: the bookmarks of each PDF (entries whose text exists on a page, captions excluded).
Bookmarks, contents pages and accessibility tags are hidden from the parser in both runs.
"with":    pages as published.
"without": every section number in front of a heading is erased before parsing, so only
           typography and nesting are left to infer the hierarchy.
"without+contents": the same, but the printed contents page stays, minus its numbers. This is
           what a real unnumbered document with a contents page looks like.
Scores: found = reference headings recovered; extra = headings we report that are not in the
reference (many are real sub-headings the bookmarks omit); level = found headings with the
right depth after aligning top levels; parent = filed under the right parent section.
"""
import json, re, subprocess, sys

LABEL = re.compile(r"^\s*(?:(?:section|appendix|annex|chapter|attachment)\s+)?(?:[IVXL]+|[A-Z]|\d+)(?:[-.](?:[A-Z]|\d+))*[.:)]?(?:\s+|$)", re.I)

def run(path, strip, keep_toc=False):
    import document_parser.readers.pdf as X
    import pypdfium2 as P
    from document_parser import parse
    from document_parser.readers.pdf_extract import Extractor, bookmarks
    from document_parser.structure.headings import CAPTION, norm, number_depth, strip_number
    from document_parser.structure.layout import rows_of
    d = P.PdfDocument(path); marks = bookmarks(d); d.close()
    marks = [m for m in marks if not CAPTION.match(m[1]) and len(norm(strip_number(m[1]))) > 2]
    # wrapper entries ("protocol-v2.pdf") are not headings: keep those printed on their page
    ex = Extractor(d := P.PdfDocument(path)); text = {}
    def printed(t, p):
        if p is None: return False
        for q in (p, p + 1):
            if q < len(d) and q not in text: text[q] = norm("".join(w.text for w in ex.page(q).words))
        return any(norm(strip_number(t))[:60] in text.get(q, "") for q in (p, p + 1))
    marks = [m for m in marks if printed(m[1], m[2])]; d.close()
    if len(marks) < 8: return None
    if len([m for m in marks if m[0] == 1]) == 1: marks = [(l - 1, t, p) for l, t, p in marks if l > 1]
    def key(t):                                 # bookmarks may leave out "II." or write "II-A" for "A."
        u = LABEL.sub("", t, count=1)
        return norm(u if len(norm(u)) > 2 else t)
    X.bookmarks = lambda d: []
    toc = X.read_toc; 
    def contents(pages):
        es = toc(pages)
        if not keep_toc: return []
        if strip:
            for e in es: e.title = strip_number(e.title)
            X_levels(es)
        return es
    from document_parser.structure.headings import _toc_levels as X_levels
    X.read_toc = contents
    Extractor._roles = lambda self, raw, p: None
    if strip:
        names = {key(t) for _, t, _ in marks}
        page = Extractor.page
        def cut(self, i):
            p = page(self, i); drop = set()
            for r in rows_of(p.words):
                " ".join(w.text for w in r)
                if len(r) > 1 and re.fullmatch(r"(\d+|[A-Z])(\.\d+)*\.?", r[0].text) and any(n.startswith(norm(" ".join(w.text for w in r[1:]))[:25]) for n in names):
                    drop.add(id(r[0])); r[1].x0 = r[0].x0      # the title moves to where its number stood
            p.words = [w for w in p.words if id(w) not in drop]
            return p
        Extractor.page = cut
    doc = parse(path)
    secs = list(doc.walk()); got = {}
    for s in secs: got.setdefault(key(s.title), []).append(s)
    num = sum(1 for m in marks if number_depth(m[1])) / len(marks)
    stack, n, lev, par = [], 0, 0, 0
    for l, t, p in marks:
        while stack and stack[-1][0] >= l: stack.pop()
        up = key(stack[-1][1]) if stack else ""; depth = len(stack) + 1
        stack.append((l, t))
        c = got.get(key(t))
        if c:
            n += 1
            lev += any(s.level == depth for s in c)
            par += any((key(s.parent.title) if s.parent.level else "") == up for s in c)
    return dict(file=path.split("/")[-1], ref=len(marks), numbered=round(num, 2), found=round(n / len(marks), 3),
                extra=len(secs) - n, level=round(lev / max(1, n), 3), parent=round(par / max(1, n), 3), n=n, lev=lev, par=par)

if __name__ == "__main__":
    if sys.argv[1] == "one":
        print(json.dumps(run(sys.argv[2], "without" in sys.argv[3], "contents" in sys.argv[3])))
    else:
        from concurrent.futures import ThreadPoolExecutor
        def go(a):
            p = subprocess.run([sys.executable, __file__, "one", *a], capture_output=True, text=True)
            return json.loads(p.stdout) if p.returncode == 0 else {"file": a[0], "error": p.stderr[-300:]}
        for mode in ("with", "without", "without+contents"):
            with ThreadPoolExecutor(4) as ex: rs = [r for r in ex.map(go, [(f, mode) for f in sys.argv[1:]]) if r]
            print("==", mode.replace("+contents", " (contents page kept, its numbers erased too)"), "section numbers")
            for r in rs: print({k: v for k, v in r.items() if k not in ("n", "lev", "par")})
            rs = [r for r in rs if "n" in r]
            N = sum(r["ref"] for r in rs); n = sum(r["n"] for r in rs)
            print(f"TOTAL {len(rs)} files, {N} headings: found {n / N:.1%}, level {sum(r['lev'] for r in rs) / n:.1%}, parent {sum(r['par'] for r in rs) / n:.1%}")
