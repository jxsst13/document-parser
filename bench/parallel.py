"""Parse several documents at once with parse_many() and report the memory of all processes together.

usage: parallel.py WORKERS FILE...
Memory is the sum of PSS (shared pages counted once) over all processes, sampled every 20 ms.
"""
import multiprocessing as mp, os, sys, threading, time
from document_parser import ParseError, parse_many

def pss(pid):
    try:
        with open(f"/proc/{pid}/smaps_rollup") as f:
            return next(int(l.split()[1]) for l in f if l.startswith("Pss:")) / 1024
    except (OSError, StopIteration):
        return 0

if __name__ == "__main__":
    n, files = int(sys.argv[1]), sys.argv[2:]
    peak, stop = [0.0], threading.Event()
    def watch():
        while not stop.wait(.02):
            peak[0] = max(peak[0], pss(os.getpid()) + sum(pss(p.pid) for p in mp.active_children()))
    w = threading.Thread(target=watch); w.start()
    t, pages, failed = time.perf_counter(), 0, 0
    for src, doc in parse_many(files, workers=n):
        if isinstance(doc, ParseError):
            failed += 1; print("FAILED", os.path.basename(src), doc)
        else:
            pages += doc.n_pages
    sec = time.perf_counter() - t; stop.set(); w.join()
    print(f"{len(files)} documents ({failed} failed), {pages} pages, {n} at a time: {sec:.1f} s, peak {peak[0]:.0f} MB for all processes together")
