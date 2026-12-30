"""Safe access to the parts of a .docx file, which is a zip archive of XML files."""
from __future__ import annotations

import io
import re
import zipfile
import zlib
from xml.etree import ElementTree as ET

# Prefixes of the tag names, as ElementTree writes them
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
VML = "{urn:schemas-microsoft-com:vml}"
# "Strict" files use other names for the same things: (strict, usual)
STRICT_NAMES = [(b"http://purl.oclc.org/ooxml/wordprocessingml/main", W[1:-1].encode()),
                (b"http://purl.oclc.org/ooxml/officeDocument/relationships", R[1:-1].encode()),
                (b"http://purl.oclc.org/ooxml/officeDocument/math", M[1:-1].encode()),
                (b"http://purl.oclc.org/ooxml/drawingml/wordprocessingDrawing", WP[1:-1].encode()),
                (b"http://purl.oclc.org/ooxml/drawingml/main", A[1:-1].encode())]

MAX_XML = 300 * 1024 * 1024
MAX_RATIO = 400              # compressed XML rarely exceeds ~50:1
DAMAGED = (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, OSError)


class DocxFile:
    def __init__(self, source):
        if isinstance(source, (bytes, bytearray)):
            source = io.BytesIO(source)
        try:
            self.archive = zipfile.ZipFile(source)
        except (zipfile.BadZipFile, NotImplementedError) as e:
            raise ValueError(f"damaged .docx file: {e}") from None
        self.names = set(self.archive.namelist())

    def close(self):
        self.archive.close()

    def read(self, name, limit=MAX_XML, max_ratio=MAX_RATIO):
        """The bytes of a part, or None if there is no such part. max_ratio: of the size to the compressed size."""
        if name not in self.names:
            return None
        info = self.archive.getinfo(name)
        is_bomb = info.file_size > 5_000_000 and info.file_size > max_ratio * max(1, info.compress_size)
        if info.file_size > limit or is_bomb:
            raise ValueError(f"{name} expands to {info.file_size} bytes; refusing to read it")
        try:
            with self.archive.open(info) as f:
                data = f.read(limit + 1)
        except DAMAGED as e:
            raise ValueError(f"damaged .docx file: {name}: {e}") from None
        if len(data) > limit:
            raise ValueError(f"{name} is larger than it claims; refusing to read it")
        return data

    def xml(self, name):
        """The root element of a part, or None if there is no such part."""
        data = self.read(name)
        if data is None:
            return None
        # Word never writes a DTD; one here means an entity-expansion or external-entity attempt.
        # (The whole part is searched: padding could push the declaration out of a fixed window.)
        if re.search(rb"<!\s*(DOCTYPE|ENTITY)", data.replace(b"\x00", b"") if b"\x00" in data else data, re.I):
            raise ValueError(f"{name} contains a DTD; refusing to parse it")
        if STRICT_NAMES[0][0] in data[:20000]:
            for strict, usual in STRICT_NAMES:
                data = data.replace(strict, usual)
        try:
            return ET.fromstring(data)
        except ET.ParseError as e:
            raise ValueError(f"damaged .docx file: {name}: {e}") from None


# ---- reading properties: <w:sz w:val="24"/> inside some element -----------------------

def value(element, tag, default=None):
    """w:val of the child with this tag."""
    child = element.find(W + tag) if element is not None else None
    return default if child is None else child.get(W + "val", "true")


def is_on(element, tag):
    """True, False, or None if the property is not given."""
    setting = value(element, tag)
    return None if setting is None else setting not in ("0", "false", "none", "off")


def font_name(run_properties):
    fonts = run_properties.find(W + "rFonts") if run_properties is not None else None
    return fonts.get(W + "ascii") or fonts.get(W + "hAnsi") if fonts is not None else None


def to_int(text, default=0):
    try:
        return int(float(text))
    except (TypeError, ValueError, OverflowError):
        return default
