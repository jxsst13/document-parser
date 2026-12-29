"""Raster images and vector drawings."""
from __future__ import annotations

import math
import os
import struct
import zlib


MAX_PIXELS = 12_000_000      # per picture; larger regions are rendered at a lower resolution


def contains(a, b, pad=3):
    return a[0] - pad <= b[0] and a[1] - pad <= b[1] and a[2] + pad >= b[2] and a[3] + pad >= b[3]


def inside(w, bb):
    x, y = (w.x0 + w.x1) / 2, (w.y0 + w.y1) / 2
    return bb[0] <= x <= bb[2] and bb[1] <= y <= bb[3]


def _area(b):
    return max(0, b[2] - b[0]) * max(0, b[3] - b[1])


def _overlap(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def _cluster(boxes, gap):
    """Union boxes that touch within `gap` points."""
    boxes = [list(b) + [1] for b in boxes]
    changed = True
    while changed:
        changed = False
        boxes.sort()
        out = []
        for b in boxes:
            for o in reversed(out):
                if b[0] <= o[2] + gap and b[2] >= o[0] - gap and b[1] <= o[3] + gap and b[3] >= o[1] - gap:
                    o[0], o[1], o[2], o[3] = min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3])
                    o[4] += b[4]
                    changed = True
                    break
            else:
                out.append(b)
        boxes = out
    return boxes


def drawings(page, lats):
    """Regions of vector artwork: curves, diagonals, and irregular box-and-line diagrams."""
    ink = [b for b in page.ink if _area(b) < .9 * page.width * page.height]
    if len(ink) > 4000:                        # a dense plot: one box is enough
        ink = [(min(b[0] for b in ink), min(b[1] for b in ink), max(b[2] for b in ink), max(b[3] for b in ink), len(ink))]
    out = []
    for c in _cluster([b[:4] for b in ink], 12):
        if c[4] >= 6 and c[2] - c[0] > 40 and c[3] - c[1] > 30 or c[4] >= 3 and _area(c) > 8000 or len(page.ink) > 4000:
            out.append(tuple(c[:4]))
    # boxes that the artwork overlaps belong to the drawing
    grown = []
    for d in out:
        d = list(d)
        for lat in lats:
            b = lat.bbox
            if _overlap(d, b) > .25 * min(_area(d), _area(b)) and _area(b) < 1.5 * _area(d) + 4000:
                d = [min(d[0], b[0]), min(d[1], b[1]), max(d[2], b[2]), max(d[3], b[3])]
        grown.append(tuple(d))
    for lat in lats:
        # many edges, few of them reaching across: a diagram, not a grid
        xs, ys = {round(v[0] / 3) for v in lat.v}, {round(h[0] / 3) for h in lat.h}
        w, h = lat.bbox[2] - lat.bbox[0], lat.bbox[3] - lat.bbox[1]
        if len(xs) > 8 and len(ys) > 8:
            cover = sum(v[2] - v[1] for v in lat.v) / (h * len(xs)) + sum(q[2] - q[1] for q in lat.h) / (w * len(ys))
            if cover < .5:
                grown.append(tuple(lat.bbox))
    return [tuple(c[:4]) for c in _cluster(grown, 4)]


def figures(page, draws, taken):
    """Final figure boxes on the page, tables excluded."""
    full = page.width * page.height
    imgs = [b for b in page.images if _area(b) > 900 and min(b[2] - b[0], b[3] - b[1]) > 14]
    imgs = [(max(0, b[0]), max(0, b[1]), min(page.width, b[2]), min(page.height, b[3])) for b in imgs]
    # full-page backgrounds would swallow all text
    if page.words:
        imgs = [b for b in imgs if _area(b) < .85 * full]
    boxes = [tuple(c[:4]) for c in _cluster(imgs + list(draws), 3)]
    return [b for b in boxes if _area(b) > 900 and not any(_overlap(b, t) > .5 * _area(b) for t in taken)]


def is_prose(rows):
    """Text over a picture that is page text (a watermark or letterhead lies behind it), not labels."""
    long = 0
    for r in rows:
        run = best = 1
        for a, b in zip(r, r[1:]):
            run = run + 1 if b.x0 - a.x1 < .9 * b.style.size else 1
            best = max(best, run)
        long += best >= 7
    return long >= 2 or sum(map(len, rows)) > 120


def _png(bitmap, path):
    """Write a PDFium BGR(x)/grey bitmap without needing Pillow."""
    w, h, stride, n = bitmap.width, bitmap.height, bitmap.stride, bitmap.n_channels
    buf = memoryview(bitmap.buffer).cast("B")
    pack, data = zlib.compressobj(6), []
    for y in range(h):
        row = bytes(buf[y * stride:y * stride + w * n])
        if n > 1:
            rgb = bytearray(w * 3)
            rgb[0::3], rgb[1::3], rgb[2::3] = row[2::n], row[1::n], row[0::n]
            row = bytes(rgb)
        data.append(pack.compress(b"\0" + row))
    data.append(pack.flush())

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0 if n == 1 else 2, 0, 0, 0)) +
                chunk(b"IDAT", b"".join(data)) + chunk(b"IEND", b""))


def save(pdf, document, pages, folder, dpi):
    """Render every figure region to PNG, exactly as it looks on the page."""
    os.makedirs(folder, exist_ok=True)
    count = {}
    for fig in document.figures:
        p = pages[fig.page - 1]
        k = count[fig.page] = count.get(fig.page, 0) + 1
        x0, y0, x1, y1 = fig.bbox
        # crop = margins (left, bottom, right, top) of the upright page
        crop = (max(0, x0), max(0, p.height - y1), max(0, p.width - x1), max(0, y0))
        page = pdf[fig.page - 1]
        try:
            extra = (p.turn * 90 - page.get_rotation()) % 360
            if p.width - crop[0] - crop[2] < 2 or p.height - crop[1] - crop[3] < 2:
                continue
            wide, high = p.width - crop[0] - crop[2], p.height - crop[1] - crop[3]
            scale = min(dpi / 72, math.sqrt(MAX_PIXELS / (wide * high)), 20000 / max(wide, high))
            bm = page.render(scale=scale, crop=crop, rotation=extra)
            path = os.path.join(folder, f"page{fig.page:04d}_{k}.png")
            _png(bm, path)
            bm.close()
            fig.path = path
        finally:
            page.close()
