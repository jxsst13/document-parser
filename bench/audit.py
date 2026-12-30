"""Check real PDFs: speed, memory, text kept, and headings against an independent reference.

Text: words from poppler's pdftotext versus words in our output (page furniture excluded).
Headings: the PDF's own bookmarks are the reference; `--blind` hides bookmarks, tags and the
printed contents page from the parser so that only layout inference is measured.
"""
import json, re, resource, subprocess, sys, time
from collections import Counter

def words(s):
    import unicodedata
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", re.sub(r"<sup>|</sup>|\\(?=[*<])", "", s)).lower().replace("\u00ad", ""))

def one(path, blind):
    import document_parser.readers.pdf as X
    from document_parser import parse
    from document_parser.structure.headings import norm, strip_number
    import pypdfium2 as P
    from document_parser.readers.pdf_extract import bookmarks
    doc = P.PdfDocument(path); marks = bookmarks(doc); doc.close()
    if blind:
        X.bookmarks = lambda d: []
        rt = X.read_toc
        def no_toc(pages): rt(pages); return []
        X.read_toc = no_toc
        E = X.Extractor; E._roles = lambda self, raw, p: None
    t = time.perf_counter(); d = parse(path); sec = time.perf_counter() - t
    mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    r = dict(file=path.split("/")[-1], pages=d.n_pages, sec=round(sec, 1), mb=round(mb), heads=len(list(d.walk())), tables=len(d.tables), figs=len(d.figures))
    if marks:
        tops = [m for m in marks if m[0] == 1]
        if len(tops) == 1 and len(marks) > 3: marks = [(l - 1, t, p) for l, t, p in marks if l > 1]
        key = lambda t: norm(strip_number(t))
        got = {}
        for s in d.walk(): got.setdefault(key(s.title), []).append(s)
        from document_parser.structure.headings import CAPTION
        real = [m for m in marks if not CAPTION.match(m[1])]
        [(m, got[key(m[1])][0]) for m in real if key(m[1]) in got]
        # parent agreement: is the heading filed under the same parent as in the bookmarks?
        par, stack = {}, []
        for i, (l, t, p) in enumerate(real):
            while stack and stack[-1][0] >= l: stack.pop()
            par[i] = key(stack[-1][1]) if stack else ""; stack.append((l, t))
        ok = n = 0
        for i, m in enumerate(real):
            c = got.get(key(m[1]))
            if c:
                n += 1; ok += any((key(s.parent.title) if s.parent.level else "") == par[i] for s in c)
        r.update(marks=len(real), found=round(n / max(1, len(real)), 2), parent=round(ok / max(1, n), 2))
    if not blind:
        ref = Counter(words(subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True).stdout))
        mine = Counter(words(d.to_markdown() + " " + " ".join(f.text for f in d.figures)))
        miss = ref - mine
        r["kept"] = round(1 - sum(miss.values()) / max(1, sum(ref.values())), 3)
        # words lost beyond what repeats on every page or in the contents list
        r["lost_unique"] = sum(1 for w in miss if len(w) > 3 and w.isalpha() and mine[w] == 0)
    r["warn"] = len(d.warnings)
    print(json.dumps(r), flush=True)

if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if x != "--blind"]
    if not a or not all(x.lower().endswith(".pdf") for x in a):
        sys.exit("usage: audit.py [--blind] file.pdf ...")
    if len(a) == 1:
        one(a[0], "--blind" in sys.argv)
    else:
        from concurrent.futures import ThreadPoolExecutor
        def run(f):
            p = subprocess.run([sys.executable, __file__, f] + (["--blind"] if "--blind" in sys.argv else []), capture_output=True, text=True)
            return p.stdout.strip() or f + " " + p.stderr[-600:]
        with ThreadPoolExecutor(4) as ex:
            for l in ex.map(run, a): print(l)
