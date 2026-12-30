"""document-parser file.pdf [more files] -o out --formats md,json"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__, parse, parse_many
from .output.export import from_dict, to_json, to_jsonl, to_outline, to_yaml
from .output.render import to_markdown

EXT = {"md": ".md", "json": ".json", "yaml": ".yaml", "jsonl": ".chunks.jsonl", "outline": ".outline.md"}


def render(doc, fmt, args):
    if fmt == "json":
        return to_json(doc)
    if fmt == "yaml":
        return to_yaml(doc)
    if fmt == "jsonl":
        return to_jsonl(doc, args.chunk_chars)
    md = to_markdown(doc, tables=args.tables, page_markers=args.page_markers, links=args.links, relative_to=args.output)
    return md if fmt == "md" else to_outline(doc, md)


def _options(path, stem, args):
    kw = {"images": args.images}
    if args.images == "extract":
        kw["image_dir"] = os.path.join(args.output, stem + "_images")
    if args.password and not path.lower().endswith(".docx"):
        kw["password"] = args.password
    return kw


def _write(path, stem, doc, args, formats):
    for w in doc.warnings:
        print(f"{path}: warning: {w}", file=sys.stderr)
    if args.output is None:
        sys.stdout.write(render(doc, formats[0], args))
        return
    for f in formats:
        with open(os.path.join(args.output, stem + EXT[f]), "w", encoding="utf-8") as h:
            h.write(render(doc, f, args))
    print(f"{path}: {doc.n_pages} pages", file=sys.stderr)


def _results(stems, args):
    """(path, Document or exception) for every input file."""
    saved = [p for p in stems if p.lower().endswith(".json")]
    fresh = [p for p in stems if p not in saved]
    for p in saved:
        try:
            with open(p, encoding="utf-8") as f:
                yield p, from_dict(json.load(f))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
            yield p, ValueError(f"not a JSON file written by this tool ({type(e).__name__}: {e})")
    if len(fresh) == 1:
        try:
            yield fresh[0], parse(fresh[0], **_options(fresh[0], stems[fresh[0]], args))
        except Exception as e:
            yield fresh[0], e
    elif fresh:
        yield from parse_many(fresh, workers=args.jobs, timeout=args.timeout,
                              options_for=lambda p: _options(p, stems[p], args))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="document-parser", description="PDF/Word to structured Markdown, JSON, YAML or search chunks.")
    ap.add_argument("files", nargs="+", help=".pdf, .docx, or .json written earlier by this tool (to convert formats)")
    ap.add_argument("-o", "--output", help="output folder; without it the first format goes to stdout")
    ap.add_argument("-f", "--formats", default="md", help="comma list of: " + ", ".join(EXT))
    ap.add_argument("--images", choices=["ignore", "reference", "extract"], default="reference")
    ap.add_argument("--tables", choices=["auto", "pipe", "html"], default="auto")
    ap.add_argument("--page-markers", action="store_true", help="add <!-- page N --> comments to Markdown")
    ap.add_argument("--no-links", dest="links", action="store_false", help="leave links out of Markdown (JSON and chunks keep them)")
    ap.add_argument("--chunk-chars", type=int, default=4000)
    ap.add_argument("-j", "--jobs", type=int, default=min(4, os.cpu_count() or 1), help="documents parsed at the same time (default %(default)s)")
    ap.add_argument("--timeout", type=float, default=300, help="seconds allowed per document when parsing several (default %(default)s)")
    ap.add_argument("--password", help="visible to other users of this machine; prefer the Python API for secrets")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)
    formats = [f.strip() for f in args.formats.split(",") if f.strip()]
    if not formats or any(f not in EXT for f in formats):
        ap.error("--formats takes: " + ", ".join(EXT))
    if args.jobs < 1:
        ap.error("--jobs must be at least 1")
    if args.chunk_chars < 200:
        ap.error("--chunk-chars must be at least 200")
    if args.output is None and (len(args.files) > 1 or len(formats) > 1 or args.images == "extract"):
        ap.error("give -o FOLDER when writing several files")
    stems, used = {}, set()
    for p in args.files:                  # a.pdf and other/a.pdf must not overwrite each other
        base = stem = os.path.splitext(os.path.basename(p))[0]
        n = 1
        while stem.lower() in used:
            n += 1
            stem = f"{base}_{n}"
        if p not in stems:
            used.add(stem.lower())
            stems[p] = stem
    if args.output is not None:
        os.makedirs(args.output, exist_ok=True)
    t, failed = time.perf_counter(), 0
    for p, doc in _results(stems, args):
        if isinstance(doc, Exception):    # one bad file must not stop a batch
            failed += 1
            print(f"{p}: error: {doc}", file=sys.stderr)
        else:
            _write(p, stems[p], doc, args, formats)
    if len(stems) > 1:
        print(f"{len(stems) - failed} of {len(stems)} files in {time.perf_counter() - t:.1f}s", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
