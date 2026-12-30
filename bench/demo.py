"""Build the demo page: original PDF pages beside what the library makes of them.

usage: demo.py PDF_DIR OUT_DIR
Every pane on the right is the unedited output of parse(); only the remarks are written by hand.
"""

import html
import os
import re
import subprocess
import sys

from markdown_it import MarkdownIt

from document_parser import parse

# file, page, heading, remark, heading filter for the outline (page range)
RIGHT = [
    (
        "NCT02665689",
        17,
        "Numbered headings, three levels deep",
        "Every heading sits at the level its number states, and the list items stay a list rather than becoming headings.",
        (17, 23),
    ),
    (
        "NCT04838912",
        10,
        "No section numbers, no bookmarks, no contents page",
        "All the evidence is typography: bold for the top level, italic for the one beneath. One slip: two of the four dates under Timeline become sub-headings, and the other two do not.",
        (4, 13),
    ),
    (
        "NCT02665689",
        24,
        "A visit schedule with merged and shaded cells",
        "Merged cells keep their spans and every x stays in its month. The coloured rows are one row each, although the PDF paints them line by line.",
        None,
    ),
    (
        "NCT04877990",
        166,
        "A table that continues on the next page",
        "The two halves are joined, so an agent gets all 20 rows as one table with its caption. One flaw: the raised footnote letters a, b and c land in front of their text.",
        None,
    ),
    (
        "NCT03636477",
        176,
        "Redactions inside a table",
        "Blacked-out words stay out, even when the PDF still holds them underneath, and a warning lists the pages. Paragraphs within a cell are joined into one.",
        None,
    ),
]
WRONG = [
    (
        "NCT04838912",
        5,
        "A heading missed, because only italics mark it",
        "“Study population” is a sub-heading beside “Visitation”, but comes out as a paragraph. The PDF tags the second as a heading and not the first.",
        (4, 13),
    ),
    (
        "NCT04145518",
        18,
        "A flow diagram, and chapter numbers",
        "The recruitment table is right. The diagram’s words are kept but their order is lost, so export the picture instead. “Chapter” and its title become two headings, and the large 5 is dropped.",
        None,
    ),
    (
        "NCT01371656",
        38,
        "A form with empty tick boxes",
        "The Right and Left columns lose their boxes, and “Right Left” is taken for a heading. The PDF does not say which character the boxes are.",
        None,
    ),
    (
        "NCT01480180",
        16,
        "A dense table printed sideways",
        "The marks are in the right rows, but the head of the table is broken up: “2w prior to visit 2a” is spread over three rows, and visit 7 loses its place.",
        None,
    ),
]


def page_markdown(doc, n):
    parts = re.split(r"<!-- page (\d+) -->\n*", doc.to_markdown(page_markers=True))
    return dict(zip(map(int, parts[1::2]), parts[2::2]))[n].strip()


def outline(doc, span, page):
    rows = [s for s in doc.walk() if span[0] <= s.page <= span[1]]
    return (
        "<ul class=outline>"
        + "".join(
            f"<li style='--l:{s.level - 1}'{' class=here' if s.page == page else ''}>{html.escape(s.title)}<small>{s.page}</small></li>"
            for s in rows
        )
        + "</ul>"
    )


def case(k, src, out, docs):
    f, n, title, note, span = k
    d = docs.get(f) or docs.setdefault(f, parse(os.path.join(src, f + ".pdf")))
    img = f"{f}-{n}"
    subprocess.run(
        [
            "pdftoppm",
            "-r",
            "110",
            "-f",
            str(n),
            "-l",
            str(n),
            "-jpeg",
            "-jpegopt",
            "quality=78",
            "-singlefile",
            os.path.join(src, f + ".pdf"),
            os.path.join(out, img),
        ],
        check=True,
    )
    md = page_markdown(d, n)
    shown = MarkdownIt("commonmark", {"html": True}).enable("table").render(md)
    shown = re.sub(r"<(/?)h([1-6])>", lambda m: f"<{m[1]}h{min(6, int(m[2]) + 2)}>", shown)
    shown = re.sub(r"<table>", "<div class=scroll><table>", shown).replace("</table>", "</table></div>")
    side = f"<details><summary>Outline of pages {span[0]} to {span[1]}</summary>{outline(d, span, n)}</details>" if span else ""
    return f"""<article><header><h3>{html.escape(title)}</h3><p>{html.escape(note)}</p></header>
<div class=pair><figure><figcaption>{f}, page {n} of the PDF</figcaption><img src="{img}.jpg" alt="Page {n} of protocol {f}" loading=lazy></figure>
<div class=out><div class=cap>Output for this page</div>{side}<div class=md>{shown}</div>
<details><summary>Show the Markdown itself</summary><pre>{html.escape(md)}</pre></details></div></div></article>"""


if __name__ == "__main__":
    src, out = sys.argv[1:3]
    os.makedirs(out, exist_ok=True)
    docs = {}
    page = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo.html"), encoding="utf-8").read()
    for name, cases in (("RIGHT", RIGHT), ("WRONG", WRONG)):
        page = page.replace(f"<!--{name}-->", "\n".join(case(k, src, out, docs) for k in cases))
    open(os.path.join(out, "index.html"), "w", encoding="utf-8").write(page)
