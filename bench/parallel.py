"""Parse several documents at once in separate processes and report the memory of all of them together.

usage: parallel.py WORKERS FILE...      (each file is one job; list a file twice to parse it twice)
Memory is the sum of PSS (shared pages counted once) over the pool, sampled every 20 ms.
"""
import os, sys, threading, time
from concurrent.futures import ProcessPoolExecutor

def job(path):
    from document_parser import parse
    t = time.perf_counter(); d = parse(path); md = d.to_markdown()
    return os.path.basename(path), d.n_pages, len(md), round(time.perf_counter() - t, 1)

def pss(pid):
    try:
        with open(f"/proc/{pid}/smaps_rollup") as f:
            return next(int(l.split()[1]) for l in f if l.startswith("Pss:")) / 1024
    except (OSError, StopIteration):
        return 0

if __name__ == "__main__":
    n, files = int(sys.argv[1]), sys.argv[2:]
    peak, stop = [0.0], threading.Event()
    with ProcessPoolExecutor(n) as pool:
        def watch():
            while not stop.wait(.02):
                peak[0] = max(peak[0], sum(map(pss, [os.getpid(), *pool._processes])))
        t = time.perf_counter()
        futures = [pool.submit(job, f) for f in files]
        w = threading.Thread(target=watch); w.start()
        done = [f.result() for f in futures]
        stop.set(); w.join()
    for d in done: print(*d)
    print(f"{len(files)} documents, {sum(d[1] for d in done)} pages, {n} at a time: {time.perf_counter() - t:.1f} s, peak {peak[0]:.0f} MB for all processes together")
