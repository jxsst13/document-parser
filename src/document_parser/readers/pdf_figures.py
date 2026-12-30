"""Find the figures of a PDF page (raster images and vector drawings), and save them as PNG."""
from __future__ import annotations

import math
import os
import struct
import zlib

from .pdf_page import area, overlap

MAX_PIXELS = 12_000_000      # per picture; larger regions are rendered at a lower resolution
MAX_SIDE = 20_000            # pixels
MAX_INK = 4000               # drawn shapes on a page; more than this is one dense plot


def _cluster(boxes, gap):
    """Join boxes that touch within `gap` points. Returns [(joined box, number of boxes in it)]."""
    groups = [[*box, 1] for box in boxes]
    changed = True
    while changed:
        changed = False
        groups.sort()
        joined = []
        for g in groups:
            touching = next((o for o in reversed(joined) if g[0] <= o[2] + gap and g[2] >= o[0] - gap
                             and g[1] <= o[3] + gap and g[3] >= o[1] - gap), None)
            if touching is None:
                joined.append(g)
                continue
            touching[:] = *_union(touching, g), touching[4] + g[4]
            changed = True
        groups = joined
    return [(tuple(g[:4]), g[4]) for g in groups]


def _union(a, b):
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def drawings(page, grids):
    """Boxes of vector artwork: curves, diagonals, and irregular box-and-line diagrams."""
    ink = [box for box in page.ink if area(box) < .9 * page.width * page.height]
    is_plot = len(page.ink) > MAX_INK
    if len(ink) > MAX_INK:                       # one box is enough
        lefts, tops, rights, bottoms = zip(*ink)
        ink = [(min(lefts), min(tops), max(rights), max(bottoms))]
    found = []
    for box, n_shapes in _cluster(ink, 12):
        is_large = box[2] - box[0] > 40 and box[3] - box[1] > 30
        if n_shapes >= 6 and is_large or n_shapes >= 3 and area(box) > 8000 or is_plot:
            found.append(_with_boxes_of_drawing(box, grids))
    found += [grid.bbox for grid in grids if _is_diagram(grid)]
    return [box for box, _ in _cluster(found, 4)]


def _with_boxes_of_drawing(drawing, grids):
    """Boxes that the artwork overlaps belong to the drawing."""
    for grid in grids:
        shared = overlap(drawing, grid.bbox)
        if shared > .25 * min(area(drawing), area(grid.bbox)) and area(grid.bbox) < 1.5 * area(drawing) + 4000:
            drawing = _union(drawing, grid.bbox)
    return drawing


def _is_diagram(grid):
    """Many edges, few of them reaching across: a box-and-line diagram, not a table."""
    xs, ys = {round(x / 3) for x, _, _ in grid.v}, {round(y / 3) for y, _, _ in grid.h}
    if len(xs) <= 8 or len(ys) <= 8:
        return False
    x0, y0, x1, y1 = grid.bbox
    covered_down = sum(end - start for _, start, end in grid.v) / ((y1 - y0) * len(xs))
    covered_across = sum(end - start for _, start, end in grid.h) / ((x1 - x0) * len(ys))
    return covered_down + covered_across < .5


def figures(page, drawing_boxes, table_boxes):
    """Final figure boxes on the page, tables excluded."""
    images = []
    for x0, y0, x1, y1 in page.images:
        if area((x0, y0, x1, y1)) > 900 and min(x1 - x0, y1 - y0) > 14:
            images.append((max(0, x0), max(0, y0), min(page.width, x1), min(page.height, y1)))
    if page.words:                               # a background of the whole page would swallow all text
        images = [box for box in images if area(box) < .85 * page.width * page.height]
    return [box for box, _ in _cluster(images + drawing_boxes, 3)
            if area(box) > 900 and not any(overlap(box, table) > .5 * area(box) for table in table_boxes)]


def is_prose(rows):
    """Text over a picture that is page text (a watermark or letterhead lies behind it), not labels."""
    n_sentences = 0
    for row in rows:
        run = longest = 1                        # words with ordinary spaces between them
        for a, b in zip(row, row[1:]):
            run = run + 1 if b.x0 - a.x1 < .9 * b.style.size else 1
            longest = max(longest, run)
        n_sentences += longest >= 7
    return n_sentences >= 2 or sum(map(len, rows)) > 120


# ---- saving ------------------------------------------------------------------------

def save(pdf, document, pages, folder, dpi):
    """Render every figure to PNG, exactly as it looks on the page. pages: number -> Page."""
    os.makedirs(folder, exist_ok=True)
    n_on_page = {}
    for figure in document.figures:
        k = n_on_page[figure.page] = n_on_page.get(figure.page, 0) + 1
        page = pages[figure.page - 1]
        x0, y0, x1, y1 = figure.bbox
        # margins to cut off: left, bottom, right, top of the upright page
        crop = left, bottom, right, top = max(0, x0), max(0, page.height - y1), max(0, page.width - x1), max(0, y0)
        width, height = page.width - left - right, page.height - bottom - top
        if width < 2 or height < 2:
            continue
        scale = min(dpi / 72, math.sqrt(MAX_PIXELS / (width * height)), MAX_SIDE / max(width, height))
        path = os.path.join(folder, f"page{figure.page:04d}_{k}.png")
        source = pdf[figure.page - 1]
        try:
            extra_rotation = (page.turn * 90 - source.get_rotation()) % 360
            bitmap = source.render(scale=scale, crop=crop, rotation=extra_rotation)
            _write_png(bitmap, path)
            bitmap.close()
        finally:
            source.close()
        figure.path = path


def _write_png(bitmap, path):
    """Write a PDFium BGR(x) or grey bitmap without needing Pillow."""
    width, height, stride, n_channels = bitmap.width, bitmap.height, bitmap.stride, bitmap.n_channels
    pixels = memoryview(bitmap.buffer).cast("B")
    compressor, compressed = zlib.compressobj(6), []
    for y in range(height):
        row = bytes(pixels[y * stride:y * stride + width * n_channels])
        if n_channels > 1:
            rgb = bytearray(width * 3)
            rgb[0::3], rgb[1::3], rgb[2::3] = row[2::n_channels], row[1::n_channels], row[0::n_channels]
            row = bytes(rgb)
        compressed.append(compressor.compress(b"\0" + row))                    # 0: the row is stored as it is
    compressed.append(compressor.flush())

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    grey, true_color = 0, 2
    header = struct.pack(">IIBBBBB", width, height, 8, grey if n_channels == 1 else true_color, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", b"".join(compressed)) + chunk(b"IEND", b""))
