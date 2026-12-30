"""Parse many documents at once, each in its own short-lived process.

Why processes: PDFium is not thread-safe, and it is native code reading files from strangers. A
process per document gives real parallelism, returns all memory after every file, and keeps a
crash, an endless loop or a memory bomb in one file from reaching the others or the caller.
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import time
from collections import deque
from multiprocessing.connection import wait


class ParseError(RuntimeError):
    """A document could not be parsed; the message says why."""


def _child(conn, source, memory_mb, options):
    try:
        if memory_mb:
            try:
                import resource
                resource.setrlimit(resource.RLIMIT_AS, (memory_mb << 20,) * 2)
            except (ImportError, ValueError, OSError):
                pass                                 # Windows/macOS: no such limit
        from . import parse
        from .output.render import to_dict
        doc = parse(source, **options)
        conn.send_bytes(b"D" + json.dumps(to_dict(doc, raw=True), ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace"))
    except MemoryError:
        conn.send_bytes(b"Eneeds more than the memory allowed for one document")
    except Exception as e:
        conn.send_bytes(b"E" + f"{type(e).__name__}: {e}".encode("utf-8", "replace"))
    finally:
        conn.close()


def parse_many(sources, workers=4, timeout=300, memory_mb=450, options_for=None, **options):
    """Parse several documents at the same time; the way to handle files from strangers.

    Yield (source, Document or ParseError) for each source, in the order they finish.

    workers:   documents parsed at the same time
    timeout:   seconds one document may take before it is stopped (None = no limit)
    memory_mb: address space one document may use, Linux only (None = no limit). This counts
               reserved memory, about two to four times what is really used. Four documents at
               the default stay under 2 GB even if all of them are hostile.
    options:   as for parse(), the same for every document
    image_dir: with images="extract", every document gets its own folder inside it
    options_for: function of the source returning extra options for that one, e.g. its own image_dir
    """
    from .output.export import from_dict
    if isinstance(sources, (str, bytes, bytearray, os.PathLike)):
        raise TypeError("parse_many takes a list of documents; use parse() for one")
    if workers < 1:
        raise ValueError("workers must be at least 1")
    if mp.current_process().daemon:
        raise RuntimeError("parse_many cannot start processes from inside a daemonic worker (a multiprocessing pool, "
                           "Celery prefork). That worker is already a separate process: call parse() in it.")
    ctx = mp.get_context("spawn")
    todo, running, n = deque(sources), {}, 0
    try:
        while todo or running:
            while todo and len(running) < workers:
                src = todo.popleft()
                rx, tx = ctx.Pipe(duplex=False)
                opts = dict(options)
                n += 1
                if opts.get("image_dir"):
                    stem = "" if isinstance(src, (bytes, bytearray)) else "_" + os.path.splitext(os.path.basename(os.fspath(src)))[0]
                    opts["image_dir"] = os.path.join(opts["image_dir"], f"{n:04d}{stem}")
                opts.update(options_for(src) if options_for else {})
                p = ctx.Process(target=_child, daemon=True,
                                args=(tx, os.fspath(src) if isinstance(src, os.PathLike) else src, memory_mb, opts))
                p.start()
                tx.close()
                running[rx] = (p, src, time.monotonic())
            pause = None if timeout is None else max(0.0, min(t for _, _, t in running.values()) + timeout - time.monotonic())
            for rx in wait(list(running), pause):
                p, src, _ = running.pop(rx)
                try:
                    msg = rx.recv_bytes()
                except (EOFError, OSError):
                    msg = b""
                rx.close()
                p.join()
                if msg[:1] == b"D":
                    yield src, from_dict(json.loads(msg[1:].decode("utf-8")))
                elif msg:
                    yield src, ParseError(msg[1:].decode("utf-8", "replace"))
                else:
                    yield src, ParseError(f"the parser process died (exit code {p.exitcode}); the file is probably damaged")
            if timeout is not None:
                now = time.monotonic()
                for rx in [r for r, (_, _, t) in running.items() if now - t >= timeout]:
                    if rx.poll():
                        continue                     # finished in the last instant; read next round
                    p, src, _ = running.pop(rx)
                    p.kill()
                    p.join()
                    rx.close()
                    yield src, ParseError(f"stopped after {timeout} s")
    finally:                                         # the caller stopped early
        for rx, (p, _, _) in running.items():
            p.kill()
            p.join()
            rx.close()
