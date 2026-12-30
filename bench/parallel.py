"""Parse several documents at once with parse_many() and report the memory of all processes together.

usage: parallel.py WORKERS FILE...
Memory is the sum of PSS (shared pages counted once) over all processes, sampled every 20 ms.
"""
import multiprocessing
import os
import sys
import threading
import time

from document_parser import ParseError, parse_many


def memory_mb(pid):
    try:
        with open(f"/proc/{pid}/smaps_rollup") as f:
            return next(int(line.split()[1]) for line in f if line.startswith("Pss:")) / 1024
    except (OSError, StopIteration):
        return 0


class PeakMemory(threading.Thread):
    def __init__(self):
        super().__init__()
        self.peak, self.finished = 0, threading.Event()

    def run(self):
        while not self.finished.wait(.02):
            pids = [os.getpid()] + [child.pid for child in multiprocessing.active_children()]
            self.peak = max(self.peak, sum(map(memory_mb, pids)))

    def stop(self):
        self.finished.set()
        self.join()
        return self.peak


def main(n_workers, files):
    memory = PeakMemory()
    memory.start()
    started, n_pages, n_failed = time.perf_counter(), 0, 0
    for path, document in parse_many(files, workers=n_workers):
        if isinstance(document, ParseError):
            n_failed += 1
            print("FAILED", os.path.basename(path), document)
        else:
            n_pages += document.n_pages
    seconds, peak = time.perf_counter() - started, memory.stop()
    print(f"{len(files)} documents ({n_failed} failed), {n_pages} pages, {n_workers} at a time: "
          f"{seconds:.1f} s, peak {peak:.0f} MB for all processes together")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2:])
