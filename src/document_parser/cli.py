"""document-parser file.pdf [more files] -o out --formats md,json"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__, parse, parse_many
from .output import from_dict, to_json, to_jsonl, to_markdown, to_outline, to_yaml

EXTENSIONS = {"md": ".md", "json": ".json", "yaml": ".yaml", "jsonl": ".chunks.jsonl", "outline": ".outline.md"}


def main(argv=None) -> int:
    args, formats = _arguments(argv)
    if hasattr(sys.stdout, "reconfigure"):       # Windows would otherwise fail at the first "≥"
        sys.stdout.reconfigure(encoding="utf-8")
    stems = _output_names(args.files)
    if args.output is not None:
        os.makedirs(args.output, exist_ok=True)
    started, n_failed = time.perf_counter(), 0
    for path, doc in _results(stems, args):
        if not isinstance(doc, Exception):
            try:
                _write(path, stems[path], doc, args, formats)
                continue
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError) as e:
                doc = e
        n_failed += 1                            # one bad file must not stop a batch
        print(f"{path}: error: {doc}", file=sys.stderr)
    if len(stems) > 1:
        print(f"{len(stems) - n_failed} of {len(stems)} files in {time.perf_counter() - started:.1f}s", file=sys.stderr)
    return 1 if n_failed else 0


def _arguments(argv):
    """(parsed options, list of formats)"""
    parser = argparse.ArgumentParser(prog="document-parser", description="PDF/Word to structured Markdown, JSON, YAML or search chunks.")
    add = parser.add_argument
    add("files", nargs="+", help=".pdf, .docx, or .json written earlier by this tool (to convert formats)")
    add("-o", "--output", help="output folder; without it the first format goes to stdout")
    add("-f", "--formats", default="md", help="comma list of: " + ", ".join(EXTENSIONS))
    add("--images", choices=["ignore", "reference", "extract"], default="reference")
    add("--tables", choices=["auto", "pipe", "html"], default="auto")
    add("--page-markers", action="store_true", help="add <!-- page N --> comments to Markdown")
    add("--no-links", dest="links", action="store_false", help="leave links out of Markdown (JSON and chunks keep them)")
    add("--chunk-chars", type=int, default=4000)
    add("-j", "--jobs", type=int, default=min(4, os.cpu_count() or 1), help="documents parsed at the same time (default %(default)s)")
    add("--timeout", type=float, default=300, help="seconds allowed per document when parsing several (default %(default)s)")
    add("--password", help="visible to other users of this machine; prefer the Python API for secrets")
    add("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    formats = [f.strip() for f in args.formats.split(",") if f.strip()]
    if not formats or any(f not in EXTENSIONS for f in formats):
        parser.error("--formats takes: " + ", ".join(EXTENSIONS))
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if args.chunk_chars < 200:
        parser.error("--chunk-chars must be at least 200")
    if args.output is None and (len(args.files) > 1 or len(formats) > 1 or args.images == "extract"):
        parser.error("give -o FOLDER when writing several files")
    return args, formats


def _output_names(paths):
    """{path: name of its output without extension}. a.pdf and other/a.pdf must not overwrite each other."""
    stems, used = {}, set()
    for path in paths:
        if path in stems:
            continue
        base = stem = os.path.splitext(os.path.basename(path))[0]
        n = 1
        while stem.lower() in used:
            n += 1
            stem = f"{base}_{n}"
        used.add(stem.lower())
        stems[path] = stem
    return stems


def _results(stems, args):
    """(path, Document or exception) for every input file."""
    saved = [path for path in stems if path.lower().endswith(".json")]
    fresh = [path for path in stems if path not in saved]
    for path in saved:
        try:
            with open(path, encoding="utf-8") as f:
                yield path, from_dict(json.load(f))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
            yield path, ValueError(f"not a JSON file written by this tool ({type(e).__name__}: {e})")
    if len(fresh) == 1:
        path = fresh[0]
        try:
            yield path, parse(path, **_parse_options(path, stems[path], args))
        except Exception as e:
            yield path, e
    elif fresh:
        yield from parse_many(fresh, workers=args.jobs, timeout=args.timeout,
                              options_for=lambda path: _parse_options(path, stems[path], args))


def _parse_options(path, stem, args):
    options = {"images": args.images}
    if args.images == "extract":
        options["image_dir"] = os.path.join(args.output, stem + "_images")
    if args.password and not path.lower().endswith(".docx"):
        options["password"] = args.password
    return options


def _write(path, stem, doc, args, formats):
    for warning in doc.warnings:
        print(f"{path}: warning: {warning}", file=sys.stderr)
    if args.output is None:
        sys.stdout.write(_render(doc, formats[0], args))
        return
    for name in formats:
        with open(os.path.join(args.output, stem + EXTENSIONS[name]), "w", encoding="utf-8") as f:
            f.write(_render(doc, name, args))
    print(f"{path}: {doc.n_pages} pages", file=sys.stderr)


def _render(doc, name, args):
    if name == "json":
        return to_json(doc)
    if name == "yaml":
        return to_yaml(doc)
    if name == "jsonl":
        return to_jsonl(doc, args.chunk_chars)
    markdown = to_markdown(doc, tables=args.tables, page_markers=args.page_markers, links=args.links, relative_to=args.output)
    return markdown if name == "md" else to_outline(doc, markdown)


if __name__ == "__main__":
    sys.exit(main())
