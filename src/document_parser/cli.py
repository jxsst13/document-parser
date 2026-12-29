"""document-parser file.pdf [more files] -o out --formats md,json"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__, parse
from .export import from_dict, to_json, to_jsonl, to_outline, to_yaml
from .render import to_markdown

EXT = {"md": ".md", "json": ".json", "yaml": ".yaml", "jsonl": ".chunks.jsonl", "outline": ".outline.md"}


def render(doc, fmt, args):
    if fmt == "json":
        return to_json(doc)
    if fmt == "yaml":
        return to_yaml(doc)
    if fmt == "jsonl":
        return to_jsonl(doc, args.chunk_chars)
    md = to_markdown(doc, tables=args.tables, page_markers=args.page_markers)
    return md if fmt == "md" else to_outline(doc, md)


def _one(path, args, formats):
    t = time.perf_counter()
    stem = os.path.splitext(os.path.basename(path))[0]
    if path.lower().endswith(".json"):
        with open(path, encoding="utf-8") as f:
            doc = from_dict(json.load(f))
    else:
        kw = {"images": args.images}
        if args.images == "extract":
            kw["image_dir"] = os.path.join(args.output or ".", stem + "_images")
        if args.password:
            kw["password"] = args.password
        doc = parse(path, **kw)
    for w in doc.warnings:
        print(f"{path}: warning: {w}", file=sys.stderr)
    if args.output is None:
        sys.stdout.write(render(doc, formats[0], args))
        return
    os.makedirs(args.output, exist_ok=True)
    for f in formats:
        with open(os.path.join(args.output, stem + EXT[f]), "w", encoding="utf-8") as h:
            h.write(render(doc, f, args))
    print(f"{path}: {doc.n_pages} pages in {time.perf_counter() - t:.1f}s", file=sys.stderr)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="document-parser", description="PDF/Word to structured Markdown, JSON, YAML or search chunks.")
    ap.add_argument("files", nargs="+", help=".pdf, .docx, or .json written earlier by this tool (to convert formats)")
    ap.add_argument("-o", "--output", help="output folder; without it the first format goes to stdout")
    ap.add_argument("-f", "--formats", default="md", help="comma list of: " + ", ".join(EXT))
    ap.add_argument("--images", choices=["ignore", "reference", "extract"], default="reference")
    ap.add_argument("--tables", choices=["auto", "pipe", "html"], default="auto")
    ap.add_argument("--page-markers", action="store_true", help="add <!-- page N --> comments to Markdown")
    ap.add_argument("--chunk-chars", type=int, default=4000)
    ap.add_argument("--password")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)
    formats = [f.strip() for f in args.formats.split(",") if f.strip()]
    if not formats or any(f not in EXT for f in formats):
        ap.error("--formats takes: " + ", ".join(EXT))
    if args.chunk_chars < 200:
        ap.error("--chunk-chars must be at least 200")
    if args.output is None and (len(args.files) > 1 or len(formats) > 1 or args.images == "extract"):
        ap.error("give -o FOLDER when writing several files")
    failed = 0
    for p in args.files:
        try:
            _one(p, args, formats)
        except Exception as e:            # one bad file must not stop a batch
            failed += 1
            print(f"{p}: error: {e}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
