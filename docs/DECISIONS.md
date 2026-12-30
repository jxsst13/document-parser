# Design decisions

Each entry gives the choice, what was rejected, the evidence, and the weak point. Entries marked **Judgement** rest on
reasoning and not on a measurement.

## 1. Rules and evidence instead of ML models

- **Rejected:** layout models (Docling and similar), or an LLM per page.
- **Evidence:** the target was 150 pages in under a minute, four documents at once within 2 GB, no GPU. This takes 3 s and
  50 MB for 154 pages. A digital PDF already states exact positions, fonts and lines; a model guesses them back from pixels.
- **Compared:** Docling 2.159 and PyMuPDF (`pymupdf4llm` 2.3) were run afterwards on the same files, see "Compared with Docling and PyMuPDF" below.
  Docling reads some forms and title pages better, but needs about 100 times the time and more than 50 times the memory.
- **Weak point:** scanned pages give nothing, and unusual layouts need a rule where a model might generalise.

## 2. PDFium (`pypdfium2`) instead of PyMuPDF

- **Rejected:** PyMuPDF, whose licence is AGPL or commercial, which matters inside a company product. pdfplumber and pdfminer.six
  are pure Python and generally slower (**Judgement**, not benchmarked).
- **Evidence:** PDFium is permissively licensed, is what Chrome uses, and gives characters, lines, fills and tags.
- **Weak point:** it is not thread-safe, so parallel work needs processes. Everything above raw characters had to be written here.

## 3. Heading levels from several kinds of evidence

- **Choice:** section numbers, bookmarks, the indentation of the printed contents page, accessibility tags and typography are combined.
  Styles learn their level from headings that have firmer evidence.
- **Rejected:** ranking by font size alone, which fails when all levels look the same, and trusting numbers alone, which fails without them.
- **Evidence:** on the same six unseen documents, right level is 95.3% with numbers, 93.6% with the numbers erased, and
  74.4% when the contents page is hidden as well. The contents page is what carries unnumbered documents.
- **Weak point:** exactly that last case.

## 4. Section numbers chosen as a sequence

- **Choice:** find the best increasing chain through all numbered lines, rather than judge each line.
- **Evidence:** list items, doses and cross-references look like section numbers one by one but break the order. A test covers a
  wrong early number being outvoted.
- **Weak point:** two documents bound in one file, each starting at 1, are handled only in simple cases.

## 5. Tables from drawn lines first, aligned text second

- **Choice:** build the grid from lines and shading, then fall back to columns of aligned text. Join tables across pages when columns match.
- **Evidence:** all generated tables are exact (6,592 of 6,592 cells in the long file). On real, randomly picked tables checked by
  eye, 7 of 12 were fully right; the general causes were fixed; a fresh pick then gave 9 of 12, with small flaws in the other three.
- **Weak point:** 24 tables is a small sample. Dense sideways schedules and forms are the worst cases.

## 6. One process per document, with limits

- **Choice:** `parse_many` starts a fresh process per file, with a timeout and an address-space limit, and gets JSON back.
- **Rejected:** threads (PDFium is not thread-safe), a reused pool (memory creeps up and one crash hurts others), and
  pickle (a compromised child could run code in the parent).
- **Evidence:** 95 real documents, four at a time, none failed; about 260 MB at most for all processes together.
- **Weak point:** about a tenth of a second to start each process (**Judgement**), and the memory limit works on Linux only.

## 7. One model, several formats, JSON as the master

- **Choice:** everything is rendered from one document tree. Conversion starts from JSON.
- **Rejected:** Markdown as the master, which cannot hold pages, positions, merged cells or confidence.
- **Choice within Markdown:** simple tables as pipes, merged cells as HTML, because pipes cannot express them.
- **Judgement:** chunks are cut at section borders and carry their section path. No retrieval test was run, since search was out of scope.

## 8. Word files read directly from their XML

- **Rejected:** converting to PDF with LibreOffice, which is heavy and throws away Word's own heading levels; `python-docx`, which
  hides numbering, text boxes and tracked changes.
- **Weak point:** page numbers are not known in a Word file. It was tested mostly on generated files, not on a set of real ones.

## 9. Redactions are respected

- **Choice:** text under a black box is left out even when the file still contains it, and a warning lists the pages.
- **Judgement:** a tool that feeds search should not reveal what the author meant to hide.

## 10. Say so when the text cannot be trusted

- **Choice:** warnings for scanned pages, unreadable fonts and cut-off pages. Symbol fonts are translated, since "≥" read as "³" changes a criterion.
- **Weak point:** a font whose map is wrong but yields ordinary letters is not noticed.

## 11. Links: a missing one is better than a wrong one

- **Choice:** clickable links win. A printed reference is linked only when exactly one section has the number and the words around it do
  not name another document ("Section 5 of the Investigator Brochure", "ICH E6, Section 8").
- **Choice:** when a clickable link shows a section number, the number picks the heading. Many files aim links only at the top of a page
  or slightly too high, and going by position alone picked a neighbouring heading in some cases.
- **Evidence:** in 95 documents, 2,917 clickable links between sections, 2,666 printed references and 373 web addresses were kept. Only 41 of the 95 have
  any clickable internal link, so printed references matter. In a read-through of about 100 printed references, four kinds of mistake
  were found and three fixed; the fourth is a wrong number in the source document.
- **Choice:** only `http`, `https` and `mailto` addresses are kept, and at most 400 links per paragraph, so that a hostile file cannot inject scripts or cost minutes.
- **Weak point:** Word links were tested on generated files only.

## How it was tested

- 95 public study protocols from ClinicalTrials.gov, in four groups. Research papers came later, see below.
  Later groups were first run unseen, and those first numbers are the ones reported.
  After the last group's first run, fixes were made with some of those files in view: a contents page with two number columns,
  names on a cover page, small "References" headings, a font wrongly decoded, line-by-line shading.
  Its totals moved by at most 0.2 points.
- "Numbers erased" means the test removes section numbers from every page before parsing. Bookmarks and accessibility tags
  are hidden from the parser in every heading test, because the bookmarks are the answer key. In normal use they help.
- Reference headings are the bookmarks inside the PDFs. Some bookmarks are sentences, so "found" is a lower bound. Extra
  headings that are not bookmarked are not counted against the result; bold labels are the usual cause.
- Two documents that never had numbers were checked by hand: 28 of 36 headings found on the first run, 32 after the fixes.
- 270 automated tests, 91% line coverage, on Python 3.9, 3.12 and 3.13.

### Research papers

79 arXiv papers from many fields and years, taken from arXiv's public bucket. 40 were used to find and fix problems. The other 39 were
run once, after the last fix; 27 of them have enough bookmarks to score (488 headings).

| Unseen papers | found | right level | right parent |
| --- | --- | --- | --- |
| Before the fixes | 69.3% | 100.0% | 98.2% |
| After | 92.0% | 98.7% | 97.3% |
| Numbers erased, before | 59.6% | 89.3% | 83.5% |
| Numbers erased, after | 70.1% | 91.8% | 85.7% |

What the first 40 showed, each now fixed with a test:

- One paper stopped the parser (a caption beside the words of an ignored figure).
- Pages with a full-width abstract above two columns were read straight across. Columns are now also looked for in part of a page.
- Headings numbered I., A., 1) were missed. They are accepted when they form a sequence, as section numbers are.
- Titles that run into their paragraph ("2.1. Design. The study ...") were missed. They need a number that fits and different lettering.
- Text cropped out of a figure is invisible on the page but was in the output. It is now left out, with a warning.
- Two ruled tables on one page could be merged or repeated.

medRxiv papers have no bookmarks, so the headings on the website's version of each paper were the reference. 19 papers were used to find and
fix problems (12 could be scored: 274 headings, found 84.7% before and 95.6% after). A second set of 14 was run once afterwards; 12 could be scored:

| Unseen medRxiv papers, 468 headings | found | right level | right parent |
| --- | --- | --- | --- |
| Before the fixes | 69.2% | 95.1% | 95.7% |
| After | 71.4% | 96.7% | 97.3% |

The gain on unseen papers is small, because what they miss is different: labels that open a paragraph, and headings printed as plain text.
Accepting those would turn ordinary short lines into headings. What was fixed:

- Fonts without a real name ("CIDFont+F3"): bold and italic are now read from the embedded font file.
- Line numbers on pages with only a few lines were left in the text.
- Numbers of a reference list could be taken for line numbers and lost. This was also wrong in one of the study protocols.
- Tables without any ruled lines, with numbers set to the right, were broken into pieces and their values scrambled.
- When main sections and sub-sections look exactly the same, Introduction, Methods, Results and Discussion are placed above the others. This is the
  one rule that relies on English words. It applies only when at least three of the four are there, and only if numbers, bookmarks and contents page say nothing.

Not solved: the arrangement of formulas. That needs a model that reads the page as an image, which this library does without.

## Compared with Docling and PyMuPDF

Same machine, 4 cores, no GPU, OCR off, Docling with its heading hierarchy option on (it is off by default).

One document of 154 pages, each tool alone:

| | time | peak memory |
| --- | --- | --- |
| This library | 3 s | 59 MB |
| PyMuPDF | 26 s | 384 MB |
| Docling | 306 s, plus 9 s to load its models | 3.4 GB |

Headings, six documents, 475 headings, bookmarks removed from the files. "Level" and "parent" are shares of the headings found.
Every tool may start at any level; the shift that suits it best is used.

| | found | right level | right parent |
| --- | --- | --- | --- |
| Section numbers as published: this library | 98.3% | 94.6% | 92.5% |
| PyMuPDF | 97.7% | 56.9% | 21.1% |
| Docling | 98.3% | 89.3% | 78.8% |
| Numbers erased from the pages: this library | 98.3% | 78.2% | 79.0% |
| PyMuPDF | 96.6% | 57.3% | 21.4% |
| Docling | 96.2% | 53.6% | 42.0% |

Nine research papers that were not used while building (every third of the 27 above; 146 pages, 124 headings, bookmarks removed, numbers as published):

| | found | right level | right parent | time | peak memory |
| --- | --- | --- | --- | --- | --- |
| This library | 95.2% | 99.2% | 95.8% | 9 s | 47 MB |
| PyMuPDF | 87.9% | 73.4% | 16.5% | 62 s | 434 MB |
| Docling | 87.1% | 90.7% | 89.8% | 209 s | 2.8 GB |

- Docling marks the place of each formula and leaves it out unless its formula model is switched on, which was not tried.
- The numbers for the six documents favour this library a little: some of its fixes were made with these files in view.
- Here the numbers were blanked in the PDF itself, which leaves odd gaps in front of the titles on the contents page. That is why
  the result is lower than the 93.6% above, where they were removed after reading.

### Twenty protocols nobody had seen

90 protocols were drawn at random from ClinicalTrials.gov, one per sponsor, none used before. The first 20 with at least 8 usable bookmarks
(1,349 pages, 1,909 headings) are for headings. This library was not changed between the draw and the run.

| | found | right level | right parent |
| --- | --- | --- | --- |
| Section numbers as published: this library | 90.1% | 91.6% | 89.2% |
| PyMuPDF | 87.9% | 67.6% | 43.9% |
| Docling | 89.9% | 84.2% | 66.6% |
| Numbers erased, 7 files (421 headings): this library | 87.9% | 97.6% | 79.7% |
| PyMuPDF | 86.5% | 70.1% | 36.3% |
| Docling | 86.5% | 54.1% | 14.0% |

- One file (NCT02752685) has bookmarks that put almost every heading at one level. Without it: 96%, 73% and 89% at the right level, 95%, 48% and 72% under
  the right parent, for this library, PyMuPDF and Docling.
- **Corrected:** the rows without numbers first covered every second file, 10 in all, and gave 78.3%, 81.8% and 52.6% at the right level.
  The test had left some section numbers in the pages of three of them (NCT05105087, NCT06174649, NCT04547140), so those three are left out here.
  The runs are the same ones. With the numbers fully erased, this library alone was run on all ten again: 91.7% before the rules below, 96.6% with them.
- Protocols with bookmarks may be better made than the rest.

### Levels without section numbers, three draws

Some contents pages indent unevenly: the indent shifts from one page to the next or where chapter 10 begins, or a second indent holds few
entries. Rules for these cases were written with draws 1 and 2 in view. Draw 3 was made and scored after them, once. "Before" is the version without the rules.
Numbers and bookmarks are erased from the PDFs.

| | headings | right level, before | right level, after | right parent, before | after |
| --- | --- | --- | --- | --- | --- |
| Draw 1, 20 files | 1,909 | 91.3% | 95.2% | 85.0% | 87.2% |
| Draw 2, 20 files | 1,854 | 85.7% | 89.4% | 83.2% | 85.4% |
| Draw 3, 16 files | 2,445 | 72.7% | 72.7% | 70.7% | 70.7% |
| Draw 3, numbers as published | 2,445 | 93.0% | 93.0% | 91.5% | 91.5% |

- **The rules changed nothing on the unseen draw.** They repair particular contents pages, which were not in it; they did no harm there either.
- Draw 3 is lower because in three of its files every title stands at one indent once the number is gone, and the headings share one style.
  Nothing in such a file states a level. A document written without numbers would normally be indented, so erasing is harsher than real life.
- One file of draw 3 is a filled-in form whose bold labels are its headings; without bookmarks none of its 44 are found.
- A 17th file stopped the parser: a circled digit in the margin was read as a line number. Fixed, with a test. It is not in the table.
- PyMuPDF and Docling were not run on draws 2 and 3.

Tables: 19 schedules of activities on 18 pages, from documents drawn at random among the 35 of the 90 that have one, always the page with the most marks. The marks were written down
from pictures of the pages before any tool was run: 1,057 marks in 301 rows. Each tool got the single page.

| | marks in the right row and column | column headings in place |
| --- | --- | --- |
| This library, first run | 1,055 of 1,057 | 148 of 158 |
| This library, after two fixes these tables led to | 1,057 | 158 |
| PyMuPDF | 1,055 | 158 |
| Docling | 1,057 | 158 |

So on a drawn schedule on one page there is nothing to choose between the three. Tables over several pages were not scored; only this library joins them.

### Seven difficult pages

Seven pages that this library gets wrong, judged by eye. The others got the single page, this library the whole document:

| page | closest to the original |
| --- | --- |
| NCT04838912 p. 5, italic sub-headings | Docling; this library misses one |
| NCT01371656 p. 38, form with tick boxes | Docling; this library loses the boxes |
| NCT03992170 p. 1, title table | Docling and PyMuPDF; this library splits the title and stops early |
| NCT01480180 p. 16, dense sideways schedule | this library; the others scramble it |
| NCT04478981 p. 18, sideways side label | this library, slightly |
| NCT04145518 p. 18, flow diagram | none; all lose the flow |
| NCT04877990 p. 166, table over two pages with footnote letters | mixed; the others place the letters right, this library joins the pages |

## Security

- Two independent reviews, by a separate Claude session that had not written the code. The first, of the first version, found 25 problems, 3 of them critical.
  Each was fixed with a test, or is listed as a limit. The second, of the whole library after it was reorganised, found 23, all fixed:
  - 5 critical, all lost text: a number alone on the last line of a page, a numbered heading at the top of each page ("Visit 2"), the numbers in
    the first column of a table, small tables inside a loosely drawn one, and Markdown signs in the text that hid what followed.
  - 7 high, among them: text under a black area was still in the output when it was printed sideways or the area was a thick line; a small file
    with a huge merged cell could fill the memory of the calling process; form values and some Word equations were missing.
  - 11 smaller ones, such as damaged pages that stopped the whole file.
  - After the fixes all 215 PDFs and 247 Word files were compared with the version before: what changed is mostly text that had been lost. Heading scores are the same.
- `pip-audit`: no known vulnerabilities in the dependency. `bandit`: nothing high; one medium, about Word XML. Files with a DTD, which such attacks need, are refused.
- Page, cell, image and archive sizes are capped. Use `parse_many` for files from strangers.
