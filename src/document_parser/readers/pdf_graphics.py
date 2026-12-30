"""Lines, filled boxes, drawings and images of a PDF page."""
from __future__ import annotations

import ctypes as C
import math

import pypdfium2.raw as R

from .pdf_page import area, is_under, overlap

MAX_OBJECTS = 40_000         # per page; beyond this the page is a plot, not a layout
MAX_SEGMENTS = 60_000        # per page, looked at one by one
MAX_PATH_SEGMENTS = 5_000    # in one shape; more than this is a plot
MAX_NESTING = 6              # forms inside forms
IDENTITY = (1, 0, 0, 1, 0, 0)


class GraphicsReader:
    """Fills hrules, vrules, fills, black, ink and images of a Page."""

    def __init__(self, raw_page, page, to_box):
        self.raw_page, self.page = raw_page, page
        self.to_box = to_box                     # two corners in PDF space -> upright box
        self.page_area = page.width * page.height
        self.n_objects = self.n_segments = 0

    def read(self):
        self._visit(R.FPDFPage_CountObjects, R.FPDFPage_GetObject, self.raw_page, IDENTITY, 0)

    def _visit(self, count, get, holder, matrix, depth):
        page = self.page
        for k in range(count(holder)):
            self.n_objects += 1
            if self.n_objects > MAX_OBJECTS:
                return
            obj = get(holder, k)
            kind = R.FPDFPageObj_GetType(obj)
            if kind == R.FPDF_PAGEOBJ_PATH:
                self._read_path(obj, matrix)
            elif kind == R.FPDF_PAGEOBJ_IMAGE:
                box = self._bounds(obj, matrix)
                if box and box[2] - box[0] > 8 and box[3] - box[1] > 8:
                    page.images.append(box)
                elif box:
                    self._add_rule(box)          # some producers draw lines as images one pixel high
            elif kind == R.FPDF_PAGEOBJ_SHADING:
                box = self._bounds(obj, matrix)
                if box and _is_thin(box):
                    self._add_rule(box)          # and some paint them as gradients
                elif box and area(box) < .6 * self.page_area:
                    page.ink.append(box)
            elif kind == R.FPDF_PAGEOBJ_FORM and depth < MAX_NESTING:
                self._visit(R.FPDFFormObj_CountObjects, R.FPDFFormObj_GetObject, obj, _with_own_matrix(obj, matrix), depth + 1)

    def _bounds(self, obj, matrix):
        """Upright box around an object, or None."""
        left, bottom, right, top = (C.c_float() for _ in range(4))
        if not R.FPDFPageObj_GetBounds(obj, left, bottom, right, top):
            return None
        corners = [(x.value, y.value) for y in (bottom, top) for x in (left, right)]
        if matrix != IDENTITY:
            corners = [_transform(matrix, x, y) for x, y in corners]
        return self._box_around(corners)

    def _box_around(self, points):
        xs, ys = [x for x, _ in points], [y for _, y in points]
        return self.to_box(min(xs), min(ys), max(xs), max(ys))

    def _add_rule(self, box):
        """Add a thin box as a line. False if it is none."""
        x0, y0, x1, y1 = box
        width, height = x1 - x0, y1 - y0
        if height <= 2.6 and width > 3 and width > 2 * height:
            self.page.hrules.append(((y0 + y1) / 2, x0, x1))
            return True
        if width <= 2.6 and height > 3 and height > 2 * width:
            self.page.vrules.append(((x0 + x1) / 2, y0, y1))
            return True
        return False

    def _read_path(self, obj, matrix):
        page = self.page
        fill_mode, stroke = C.c_int(), C.c_int()
        R.FPDFPath_GetDrawMode(obj, fill_mode, stroke)
        is_filled, is_stroked = bool(fill_mode.value), bool(stroke.value)
        if not is_filled and not is_stroked:
            return
        box = self._bounds(obj, matrix)
        if not box or box[2] < 0 or box[0] > page.width or box[3] < 0 or box[1] > page.height:
            return
        if box[3] - box[1] > .96 * page.height:
            return                               # page background, comment pane, crop marks
        rgb, alpha = _color(obj, is_stroked)
        is_white = rgb is not None and (min(rgb) > 250 or alpha < 8)
        n = R.FPDFPath_CountSegments(obj)
        if _is_thin(box) and n <= 6:
            if not is_white:
                self._add_rule(box)
            return
        self.n_segments += n
        if n > MAX_PATH_SEGMENTS or self.n_segments > MAX_SEGMENTS:
            page.ink.append(box)                 # a plot: its outline is all we need
            return

        # Points are in the path's own space; its bounds are not.
        own_matrix = _with_own_matrix(obj, matrix)
        segments, outlines, has_curves = _read_segments(obj, n, own_matrix)
        straight = [self.to_box(*start, *end) for start, end in segments]
        if has_curves or any(x1 - x0 >= .8 and y1 - y0 >= .8 for x0, y0, x1, y1 in straight):
            if not is_white:
                page.ink.append(box)
        elif is_stroked and not is_white:
            thickness = _stroke_width(obj, own_matrix)
            for x0, y0, x1, y1 in straight:
                self._add_rule((x0, y0, x1, y1))
                if thickness > 5 and _is_black(rgb, alpha):                    # as good as a filled box
                    half = thickness / 2
                    self._add_black_box((x0 - half * (y1 > y0), y0 - half * (x1 > x0), x1 + half * (y1 > y0), y1 + half * (x1 > x0)))
            if is_filled:
                fill_rgb, fill_alpha = _color(obj, of_stroke=False)
                if len(outlines) == 1 and _is_black(fill_rgb, fill_alpha):
                    self._add_black_box(box)
        elif is_filled and is_white:
            if alpha > 200:                      # painted over a black box: that one was only a frame
                page.black = [b for b in page.black if overlap(b, box) < .8 * area(b)]
        elif is_filled:
            self._add_filled_boxes(outlines, rgb or (0, 0, 0), alpha, is_stroked)

    def _add_filled_boxes(self, outlines, rgb, alpha, is_stroked):
        """Often every border of a table comes as a thin box in one path."""
        for points in outlines:
            if len(points) < 3:
                continue
            box = self._box_around(points)
            if self._add_rule(box) or area(box) >= .7 * self.page_area:
                continue
            self.page.fills.append((*box, rgb[0] << 16 | rgb[1] << 8 | rgb[2]))
            if not is_stroked and _is_black(rgb, alpha) and box[3] - box[1] > 5 and box[2] - box[0] > 5:
                self.page.black.append(box)


    def _add_black_box(self, box):
        """One made in an unusual way, so only if there is a word under it."""
        page = self.page
        if any(is_under(w, box) for w in page.words) or any(is_under(w, box, is_upright=False) for w in page.side + page.flipped):
            page.black.append(box)


def _is_black(rgb, alpha):
    return rgb is not None and max(rgb) < 45 and alpha >= 200


def _stroke_width(obj, matrix):
    width = C.c_float()
    if not R.FPDFPageObj_GetStrokeWidth(obj, width):
        return 0
    a, b, c, d, _, _ = matrix
    return width.value * math.sqrt(abs(a * d - b * c))


def _color(obj, of_stroke):
    """((r, g, b) or None, opacity 0-255)"""
    r, g, b, a = C.c_uint(), C.c_uint(), C.c_uint(), C.c_uint()
    get = R.FPDFPageObj_GetStrokeColor if of_stroke else R.FPDFPageObj_GetFillColor
    if not get(obj, r, g, b, a):
        return None, 0
    return (r.value, g.value, b.value), a.value


def _read_segments(path, n, matrix):
    """(straight segments as point pairs, points of each outline, are there curves?)"""
    segments, outlines, has_curves = [], [], False
    start = last = None
    x, y = C.c_float(), C.c_float()
    for k in range(n):
        segment = R.FPDFPath_GetPathSegment(path, k)
        kind = R.FPDFPathSegment_GetType(segment)
        R.FPDFPathSegment_GetPoint(segment, x, y)
        point = _transform(matrix, x.value, y.value)
        if kind == R.FPDF_SEGMENT_MOVETO:
            start = point
            outlines.append([point])
        elif kind == R.FPDF_SEGMENT_LINETO:
            if last:
                segments.append((last, point))
            if outlines:
                outlines[-1].append(point)
        else:
            has_curves = True
        last = point
        if R.FPDFPathSegment_GetClose(segment) and start and last != start:
            segments.append((last, start))
            last = start
    return segments, outlines, has_curves


def _is_thin(box):
    return box[2] - box[0] <= 2.6 or box[3] - box[1] <= 2.6


def _transform(matrix, x, y):
    a, b, c, d, e, f = matrix
    return a * x + c * y + e, b * x + d * y + f


def _with_own_matrix(obj, matrix):
    """The object's own matrix, followed by the given one."""
    own = R.FS_MATRIX()
    if not R.FPDFPageObj_GetMatrix(obj, C.byref(own)):
        return matrix
    a, b, c, d, e, f = matrix
    return (own.a * a + own.b * c, own.a * b + own.b * d,
            own.c * a + own.d * c, own.c * b + own.d * d,
            own.e * a + own.f * c + e, own.e * b + own.f * d + f)
