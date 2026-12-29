"""Score parsed output against the generated ground truth."""
import json, re, resource, sys, time, pathlib
from document_parser import parse

n = lambda s: re.sub(r"\W+", "", s.lower())

def lcs(a, b):
    import difflib
    return sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())

def score(pdf, truth):
    t0 = time.perf_counter(); d = parse(pdf); dt = time.perf_counter() - t0
    got = [(s.level, n(s.title)) for s in d.walk()]; want = [(l, n(t)) for l, t in truth["headings"]]
    tg = [g[1] for g in got]; tw = [w[1] for w in want]
    hit = lcs(tg, tw); both = lcs(got, want)
    # tables: exact cell matches after normalising, on the repeated-text grid
    cells = ok = 0; whole = 0
    ts = list(d.tables)
    for t in truth["tables"]:
        g = t["grid"]; tot = len(g) * len(g[0]); cells += tot
        m = next((x for x in ts if x.caption and n(x.caption) == n(t["caption"])), None)
        if not m: continue
        same = sum(1 for a, b in zip(g, m.grid) for x, y in zip(a, b) if n(x) == n(y)) if m.n_cols == len(g[0]) else 0
        ok += same; whole += same == tot and m.n_rows == len(g)
    ps = {n(b.text) for s in d.root.walk() for b in s.blocks if b.kind in ("paragraph", "list_item")}
    pok = sum(1 for p in truth["paras"] if n(p) in ps)
    return dict(pages=d.n_pages, sec=round(dt, 2), found=f"{hit}/{len(want)}", extra=len(got) - hit, level_ok=f"{both}/{len(want)}",
                tables=f"{whole}/{len(truth['tables'])}", n_tables=len(ts), cells=f"{ok}/{cells}", paras=f"{pok}/{len(truth['paras'])}", title=d.title == truth.get("title"))

if __name__ == "__main__":
    for f in sorted(pathlib.Path(sys.argv[1]).glob("*.truth.json")):
        pdf = f.with_name(f.name.replace(".truth.json", ".pdf"))
        print(f"{pdf.stem:12}", score(pdf, json.loads(f.read_text())))
    print("peak MB", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
