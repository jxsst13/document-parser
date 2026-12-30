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

from .output import from_dict


class ParseError(RuntimeError):
    """A document could not be parsed; the message says why."""


DOCUMENT, ERROR = b"D", b"E"     # first byte of what a child process sends


def _child(connection, source, memory_mb, options):
    """Runs in the new process: parse one document and send it back as JSON."""
    try:
        if memory_mb:
            _limit_memory(memory_mb)
        from . import parse
        from .output import to_dict
        data = json.dumps(to_dict(parse(source, **options), raw=True), ensure_ascii=False, separators=(",", ":"))
        connection.send_bytes(DOCUMENT + data.encode("utf-8", "replace"))
    except MemoryError:
        connection.send_bytes(ERROR + b"needs more than the memory allowed for one document")
    except Exception as e:
        connection.send_bytes(ERROR + f"{type(e).__name__}: {e}".encode("utf-8", "replace"))
    finally:
        connection.close()


def _limit_memory(megabytes):
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (megabytes << 20, megabytes << 20))
    except (ImportError, ValueError, OSError):
        pass                                     # Windows and macOS have no such limit


def parse_many(sources, workers=4, timeout=300, memory_mb=450, options_for=None, **options):
    """Parse several documents at the same time; the way to handle files from strangers.

    Yield (source, Document or ParseError) for each source, in the order they finish.

    workers:   documents parsed at the same time
    timeout:   seconds one document may take before it is stopped (None = no limit)
    memory_mb: address space one document may use, Linux only (None = no limit). This counts
               reserved memory, about two to four times what is really used. Four documents at
               the default take at most 1.8 GB even if all of them are hostile; the calling
               process, which holds the results, comes on top.
    options:   as for parse(), the same for every document
    image_dir: with images="extract", every document gets its own folder inside it
    options_for: function of the source returning extra options for that one, e.g. its own image_dir
    """
    if isinstance(sources, (str, bytes, bytearray, os.PathLike)):
        raise TypeError("parse_many takes a list of documents; use parse() for one")
    if workers < 1:
        raise ValueError("workers must be at least 1")
    if mp.current_process().daemon:
        raise RuntimeError("parse_many cannot start processes from inside a daemonic worker (a multiprocessing pool, "
                           "Celery prefork). That worker is already a separate process: call parse() in it.")
    waiting, running = deque(enumerate(sources, 1)), {}                        # running: connection -> _Job
    try:
        while waiting or running:
            while waiting and len(running) < workers:
                number, source = waiting.popleft()
                own_options = _options_of(source, number, options, options_for)
                job = _Job(source, memory_mb, own_options)
                running[job.connection] = job
            pause = None
            if timeout is not None:
                pause = max(0.0, min(job.started for job in running.values()) + timeout - time.monotonic())
            for connection in wait(list(running), pause):
                job = running.pop(connection)
                yield job.source, job.result()
            if timeout is None:
                continue
            for job in [job for job in running.values() if time.monotonic() - job.started >= timeout]:
                if job.connection.poll():
                    continue                     # finished in the last instant; read next round
                del running[job.connection]
                job.stop()
                yield job.source, ParseError(f"stopped after {timeout} s")
    finally:                                     # the caller stopped early
        for job in running.values():
            job.stop()


def _options_of(source, number, options, options_for):
    """The options for one document; its images get a folder of their own."""
    options = dict(options)
    if options.get("image_dir"):
        is_path = not isinstance(source, (bytes, bytearray))
        name = "_" + os.path.splitext(os.path.basename(os.fspath(source)))[0] if is_path else ""
        options["image_dir"] = os.path.join(options["image_dir"], f"{number:04d}{name}")
    if options_for:
        options.update(options_for(source))
    return options


class _Job:
    """One document in its own process."""

    def __init__(self, source, memory_mb, options):
        context = mp.get_context("spawn")
        self.source, self.started = source, time.monotonic()
        self.connection, childs_end = context.Pipe(duplex=False)
        if isinstance(source, os.PathLike):
            source = os.fspath(source)
        self.process = context.Process(target=_child, daemon=True, args=(childs_end, source, memory_mb, options))
        self.process.start()
        childs_end.close()

    def result(self):
        """Document or ParseError, once the connection has something to read."""
        try:
            message = self.connection.recv_bytes()
        except (EOFError, OSError):
            message = b""
        self.connection.close()
        self.process.join()
        kind, content = message[:1], message[1:].decode("utf-8", "replace")
        if kind == DOCUMENT:
            return from_dict(json.loads(content))
        if kind == ERROR:
            return ParseError(content)
        return ParseError(f"the parser process died (exit code {self.process.exitcode}); the file is probably damaged")

    def stop(self):
        self.process.kill()
        self.process.join()
        self.connection.close()
