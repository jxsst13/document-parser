# document-parser

Turns PDF and Word files into Markdown, JSON, YAML or search chunks, keeping the **heading hierarchy**, the
**tables** (merged cells, tables that run over several pages), the **links** between sections and the **images** (optional). No GPU, no ML models,
no OCR. One dependency: [`pypdfium2`](https://pypi.org/project/pypdfium2/).

Why it works the way it does, with the measurements, is in [docs/DECISIONS.md](docs/DECISIONS.md).

```python
from document_parser import parse, to_json, to_yaml, to_chunks

doc = parse("report.pdf")                 # or .docx, or bytes; images="ignore" | "reference" | "extract"
doc.to_markdown()
print(doc.outline())
doc.find("Data sources").path             # ['3 METHODS', '3.1 Data Sources']
doc.tables[0].grid                        # list of rows; pages, caption and merged cells are there too
doc.warnings                              # scanned pages, redactions, unreadable fonts
```

Several documents at once, each in its own process with a time and memory limit:

```python
from document_parser import ParseError, parse_many

if __name__ == "__main__":                # needed in scripts: workers are started with "spawn"
    for path, doc in parse_many(paths, workers=4):
        if isinstance(doc, ParseError):
            print(path, doc)
```

Use `parse_many` for files you do not trust, even for one file (`workers=1`): `parse` has no time or memory limit. A file that cannot be read raises `ValueError`; a PDF with a few damaged pages is read without them, with a warning.

## Command line

```
document-parser *.pdf -o out -f md,json,yaml,jsonl,outline -j 4
document-parser out/report.json -o out -f yaml,jsonl       # convert without parsing again
```

| Format | For |
| --- | --- |
| `md` | reading, grep, LLM context. Real heading depth; tables with merged cells are written as HTML |
| `json` | the full structure. Every other format can be made from it |
| `yaml` | the same content as JSON |
| `jsonl` | one chunk per line for search or RAG, cut at section borders, each with its section path and pages |
| `outline` | contents list with Markdown line ranges, so that an agent can open only the part it needs |

Convert from JSON, not from Markdown: Markdown cannot hold pages, positions or evidence. Superscripts read from a saved
JSON file come out as `^x` instead of `<sup>x</sup>`.

## Links and cross-references

"see Section 7.1.3" becomes `[Section 7.1.3](#713-follow-up)`, which leads to that heading in the Markdown. Clickable links in
the file are kept, web addresses too, and references that are only printed ("Section 7.1.3", "Appendix 2", "Table 4-1") are linked when exactly one
section fits. References to other documents are left alone. `--no-links` or `to_markdown(links=False)` leaves the markup out.

In JSON each paragraph, list item and cell has `links` (`text`, `section` or `url`, and `source`: `link` for clickable, `text` for printed),
and each section has the `id` they point to. Each search chunk has its `section_id` and `refs`, the sections and addresses it mentions:

```json
{"section_id": "42-results", "text": "... see Section 7.1.3 ...",
 "refs": [{"text": "Section 7.1.3", "section_id": "713-follow-up", "path": ["7 ...", "7.1 ...", "7.1.3 Follow-up"]}]}
```

## Measured

On public PDFs of two kinds, study protocols (ClinicalTrials.gov) and research papers (arXiv, medRxiv), on 4 cores. Other kinds may score differently.

| | |
| --- | --- |
| One document, 154 pages | 3 s, 50 MB |
| 4 large documents at once, 1,033 pages | 6 s, about 260 MB for all processes together |
| 95 study protocols, 7,453 pages, 4 at a time | 41 s, none failed |
| 39 research papers, 778 pages, 4 at a time | 12 s, 190 MB, none failed |

Headings, first run on documents never used while building (reference: the bookmarks in the PDF, which
are hidden from the parser here, as are accessibility tags; in normal use both help):

| Study protocols, ClinicalTrials.gov | found | right level | right parent |
| --- | --- | --- | --- |
| Section numbers as published (6 files, 475 headings) | 97.7% | 95.3% | 93.1% |
| Same files, numbers erased, contents page available | 98.3% | 93.6% | 91.0% |
| Same files, numbers erased, contents page hidden too | 96.2% | 74.4% | 72.4% |
| Files with few or no numbers (3 files, 92 bookmarks) | 69.6% | 60.9% | 57.8% |

The last group is small, and its bookmarks include sentences and tick boxes that are not headings.

| arXiv papers (27 files, 488 headings) | found | right level | right parent |
| --- | --- | --- | --- |
| As published | 92.0% | 98.7% | 97.3% |
| Numbers erased | 70.1% | 91.8% | 85.7% |

| medRxiv papers (12 files, 468 headings) | found | right level | right parent |
| --- | --- | --- | --- |
| As published | 71.4% | 96.7% | 97.3% |
| Without one unusual paper (296 headings) | 84.8% | 97.6% | 98.0% |

The reference for medRxiv is the list of headings on the website's version of each paper. One paper has 172 headings there, many of them
labels that open a paragraph ("Estimated Cost: $500K ..."), and accounts for 89 of the 134 missed ones. Many of the others are printed as plain
text, with no mark that they are headings.

Level and parent are shares of the headings that were found.

## Compared with Docling and PyMuPDF

All three read digital PDFs into Markdown and JSON, on your own machine. Measured in December 2026 with Docling 2.159 (heading hierarchy
option on) and PyMuPDF 2.3, on 4 cores without a GPU, OCR off:

| | This library | PyMuPDF | Docling |
| --- | --- | --- | --- |
| Time, 154 pages | **3 s** | 26 s | 306 s |
| Peak memory | **59 MB** | 384 MB | 3.4 GB |
| Headings found | 98% | 98% | 98% |
| Right heading level | **95%** | 57% | 89% |
| Right level, section numbers erased | **78%** | 57% | 54% |
| Right parent section | **93%** | 21% | 79% |
| Links kept in the Markdown, one 41-page file | **22** | 2 | 0 |
| Closest to the original, of 7 pages chosen because this library gets them wrong | 2 | 1, shared | **3**, one shared |
| Scanned pages (OCR) | no | yes | yes |
| Input | PDF, DOCX | PDF, e-books, images; Office with a paid add-on | PDF, Office, HTML, images, audio and many more |
| Licence | MIT | AGPL or commercial | MIT |

Headings are from 6 documents with 475 headings, and some fixes here were made with those files in view. On the other 2 of the 7 pages no tool was clearly best.

On study protocols drawn at random from ClinicalTrials.gov, one per sponsor, none seen before. This library was frozen before the first run:

| | This library | PyMuPDF | Docling |
| --- | --- | --- | --- |
| Headings found, 20 files, 1,909 headings | **90%** | 88% | **90%** |
| Right heading level | **92%** | 68% | 84% |
| Right parent section | **89%** | 44% | 67% |
| Right level, section numbers erased, 7 files, 421 headings | **98%** | 70% | 54% |
| Right parent, section numbers erased, same 7 files | **80%** | 36% | 14% |
| Schedule tables: marks in the right row and column, 19 tables, 1,057 marks | 99.8% | 99.8% | **100%** |
| Schedule tables: column headings in place, 158 columns | 94% | **100%** | **100%** |

Without section numbers the result depends on the document. On two later draws of 20 and 16 protocols, numbers erased, this library gave the
right level to 86% and 73% of the headings it found; rules added since bring the first of these to 89% and leave the second at 73%. It is lowest where
the contents page has no indents left and all headings look alike.

The two tables whose headings this library had left outside, and the two marks it had missed, are fixed since; with the fix it gets all of them.

On 9 research papers (146 pages, 124 headings) that were not used while building:

| | This library | PyMuPDF | Docling |
| --- | --- | --- | --- |
| Time | **9 s** | 62 s | 209 s |
| Headings found | **95%** | 88% | 87% |
| Right heading level | **99%** | 73% | 91% |
| Right parent section | **96%** | 17% | 90% |

| | Strengths | Weaknesses |
| --- | --- | --- |
| **This library** | Section hierarchy, also without numbers. Cross-references become links. Tables joined across pages. Small and fast enough to run many at once. Warns about scanned, redacted and unreadable pages | No OCR. PDF and Word only. Loses tick boxes in some forms, misses some headings marked only by italics, can split tables on title pages. Formulas come out as loose symbols. New, and tested on two kinds of documents only |
| **PyMuPDF** | Mature and widely used. OCR. Also edits, renders, merges and redacts PDFs. | Many headings come out at the wrong level. Scrambled the dense sideways table we tried. AGPL needs a commercial licence for closed products |
| **Docling** | Best on forms, title pages and italic sub-headings. OCR, formulas, charts. By far the most formats. Integrates with LangChain, LlamaIndex and others | Slow without a GPU, and one large file can pass 3 GB. Installs several GB with its models. Heading levels are flat unless the hierarchy option is on. Scrambled the dense sideways table we tried |

**Which to choose.** This library for many long, structured digital documents where the section tree matters and memory is tight. Docling for scans,
forms, formulas or other file types. PyMuPDF for changing PDFs as well as reading them, if its licence suits you.

How this was measured, page by page, is in [docs/DECISIONS.md](docs/DECISIONS.md#compared-with-docling-and-pymupdf). Features of the other two are from
their own documentation: [Docling](https://docling-project.github.io/docling/), [PyMuPDF](https://github.com/pymupdf/PyMuPDF).

## Known limits

- Without numbers, contents page or bookmarks, headings that all look alike cannot be given levels. The same holds if the contents
  page lists every title at one indent.
- A dash at the start of a line is taken for a list item only if the line before it ends early, ends a sentence, or is an item too.
- Bold labels are sometimes taken for sub-headings, and a heading set as plain text can be missed.
- Formulas: the symbols are kept but not their arrangement, and some come out wrong. Extract the page as an image if the formula matters.
- Small raised or lowered symbols inside a sentence can split it. Labels on the axes of drawn charts can appear as text.
- Flow diagrams: the words are kept, their order and arrows are not. Extract the image.
- Dense sideways tables and forms can have broken headers. Raised footnote marks can land before their text.
- Paragraphs inside a table cell are joined into one line.
- A printed reference is linked by its number, so a wrong number in the document gives a wrong link. Ranges link their two ends only.
- PDF strikethrough is not detected (it is in Word files, as `~~text~~`).
- Fonts with a scrambled character map cannot be read without OCR; a warning names the pages.
- Old `.doc` files must be saved as `.docx` first.

## Where things are

```
src/document_parser/
  __init__.py    parse() and the public names
  cli.py         the document-parser command
  pool.py        parse_many(): one process per document, with limits
  model.py       Document, Section, Paragraph, Table, Figure, Link ...
  readers/       open a file and turn it into a Document
    pdf.py             PDF, start to end; read this first
      pdf_extract.py     one page as PDFium gives it, made upright (pdf_page.py says what a page holds)
      pdf_text.py        characters to words          pdf_fonts.py     names and styles of fonts
      pdf_graphics.py    lines, boxes, drawings       pdf_figures.py   finding and saving figures
      pdf_blocks.py      lines to paragraphs          pdf_tree.py      paragraphs to sections, captions
    word.py            Word, start to end
      word_file.py       safe access to the archive   word_styles.py   styles and automatic numbering
      word_text.py       text, links, equations       word_tree.py     paragraphs to sections, captions
    symbols.py         characters of the Symbol and Wingdings fonts
  structure/     work out what the text is; used by both readers
    lines.py           words to lines
    columns.py         columns and reading order
    furniture.py       running headers and footers, line numbers
    headings.py        which lines are headings, and their levels
      titles.py          numbers and well-known names    styles.py     comparing how headings look
      contents.py        the printed contents page
    tables/            drawn.py and grids.py: drawn cells; aligned.py: few rules or none; joined.py: over several pages
    links.py           links and printed references
  output/        write a Document
    markdown.py        Markdown, and the outline
    data.py            dict, JSON and YAML, and reading JSON back
    chunks.py          pieces for search
```

A PDF goes through `readers/pdf_extract.py`, then `structure/`, then `output/`; `readers/pdf.py` runs the steps in order.
Import from `document_parser` itself; the modules inside may move.

## Development

```
pip install -e ".[dev]"
pytest                                          # tests/ has the same folders as src/document_parser/
python bench/make_corpus.py corpus/synth && python bench/score.py corpus/synth
python bench/headings_eval.py FILE.pdf ...      # with and without section numbers
python bench/audit.py FILE.pdf ...              # time, memory, and words kept (needs poppler)
python bench/parallel.py 4 FILE.pdf ...         # time and total memory
python bench/demo.py PDF_DIR OUT_DIR            # original pages beside the output (needs poppler, markdown-it-py)
```

## Licence

[MIT](LICENSE). The one dependency, pypdfium2, has its own permissive licences (BSD-3-Clause and Apache-2.0).
