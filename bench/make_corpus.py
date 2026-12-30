"""Generate structured PDFs with known structure (needs python-docx and LibreOffice).

Each variant removes a cue parsers normally lean on. Writes <name>.pdf + <name>.truth.json.
"""

import json
import pathlib
import random
import subprocess
import sys

from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

W = """subject dose treatment visit screening baseline safety efficacy endpoint assessment investigator
protocol adverse event serious laboratory clinical response tumor plasma concentration placebo randomized
informed consent eligibility criteria analysis population statistical interim cohort follow-up withdrawal
medication concomitant exposure pharmacokinetic sample blood schedule procedure sponsor monitoring data
review board participant study""".split()
F = "the of and in for with to by at on during after before each all will be must should may is are".split()

SECTIONS = [
    ("Protocol Synopsis", []),
    (
        "Introduction",
        [
            ("Background", [("Disease Overview", []), ("Investigational Product", [])]),
            ("Study Rationale", []),
            ("Benefit and Risk Assessment", []),
        ],
    ),
    ("Objectives and Endpoints", [("Primary Objective", []), ("Secondary Objectives", []), ("Exploratory Objectives", [])]),
    (
        "Study Design",
        [
            ("Overall Design", [("Screening Period", []), ("Treatment Period", []), ("Follow-up Period", [])]),
            ("Justification for Dose", []),
            ("End of Study Definition", []),
        ],
    ),
    ("Study Population", [("Inclusion Criteria", []), ("Exclusion Criteria", []), ("Screen Failures", [])]),
    (
        "Study Intervention",
        [
            ("Dosing and Administration", [("Dose Modification", []), ("Missed Doses", [])]),
            ("Blinding", []),
            ("Concomitant Therapy", [("Permitted Medications", []), ("Prohibited Medications", [])]),
        ],
    ),
    (
        "Study Assessments and Procedures",
        [
            ("Efficacy Assessments", []),
            ("Safety Assessments", [("Physical Examinations", []), ("Vital Signs", []), ("Electrocardiograms", [])]),
            ("Adverse Events", [("Reporting Period", []), ("Causality Assessment", [])]),
            ("Pharmacokinetics", []),
        ],
    ),
    (
        "Statistical Considerations",
        [
            ("Sample Size Determination", []),
            ("Analysis Populations", []),
            ("Statistical Analyses", [("Efficacy Analyses", []), ("Interim Analysis", [])]),
        ],
    ),
    ("Ethical and Regulatory Considerations", [("Informed Consent Process", []), ("Data Protection", [])]),
    ("References", []),
]
B = dict
STYLES = {
    # size hierarchy, no numbers
    "size": [B(size=16, bold=True), B(size=13, bold=True), B(size=11, bold=True, italic=True)],
    # every heading is body-sized: only caps / bold / underline / italic differ
    "samesize": [B(size=11, bold=True, caps=True), B(size=11, bold=True), B(size=11, underline=True)],
    # numbered
    "numbered": [B(size=14, bold=True, caps=True), B(size=12, bold=True), B(size=11, bold=True)],
    # ALL levels typographically identical; only the printed contents page tells them apart
    "toconly": [B(size=12, bold=True)] * 3,
    # two columns
    "twocol": [B(size=13, bold=True, color="1F3864"), B(size=11, bold=True, color="1F3864"), B(size=10, italic=True)],
}


def sent(r):
    n = r.randint(9, 22)
    w = [r.choice(W if i % 2 else F) for i in range(n)]
    return " ".join(w).capitalize() + "."


def para(r, k=None):
    return " ".join(sent(r) for _ in range(k or r.randint(3, 6)))


def fmt(run, s):
    run.font.size = Pt(s["size"])
    run.bold = s.get("bold", False)
    run.italic = s.get("italic", False)
    run.underline = s.get("underline", False)
    if s.get("color"):
        run.font.color.rgb = RGBColor.from_string(s["color"])


def rep_header(row):
    e = OxmlElement("w:tblHeader")
    e.set(qn("w:val"), "true")
    row._tr.get_or_add_trPr().append(e)


def field(par, code):
    for t, v in (("begin", None), ("instr", code), ("end", None)):
        r = par.add_run()
        if t == "instr":
            e = OxmlElement("w:instrText")
            e.set(qn("xml:space"), "preserve")
            e.text = v
        else:
            e = OxmlElement("w:fldChar")
            e.set(qn("w:fldCharType"), t)
        r._r.append(e)


def table(doc, r, truth, caption, ncol, nrow, grid=True, spans=False, repeat=True):
    p = doc.add_paragraph()
    ru = p.add_run(caption)
    ru.bold = True
    ru.font.size = Pt(10)
    p.paragraph_format.keep_with_next = True
    hdr = 2 if spans else 1
    t = doc.add_table(rows=nrow + hdr, cols=ncol)
    if grid:
        t.style = "Table Grid"
    g = [[None] * ncol for _ in range(nrow + hdr)]
    if spans:
        a = t.cell(0, 0).merge(t.cell(1, 0))
        a.text = "Procedure"
        g[0][0] = g[1][0] = "Procedure"
        half = 1 + (ncol - 1) // 2
        for lo, hi, nm in ((1, half - 1, "Screening"), (half, ncol - 1, "Treatment Period")):
            c = t.cell(0, lo).merge(t.cell(0, hi))
            c.text = nm
            for j in range(lo, hi + 1):
                g[0][j] = nm
        for j in range(1, ncol):
            t.cell(1, j).text = g[1][j] = f"Visit {j}"
    else:
        for j in range(ncol):
            t.cell(0, j).text = g[0][j] = ["Parameter", "Description", "Timing", "Unit", "Notes"][j % 5]
    for i in range(hdr, nrow + hdr):
        for j in range(ncol):
            if spans:
                v = f"{r.choice(W).capitalize()} {r.choice(W)} {i}" if j == 0 else r.choice(["X", "X", ""])
            else:
                v = (
                    f"{r.choice(W).capitalize()} {i}"
                    if j == 0
                    else " ".join(r.choice(W) for _ in range(r.randint(1, 9 if j == 1 else 3)))
                )
            t.cell(i, j).text = g[i][j] = v
    for row in t.rows:
        for c in row.cells:
            for p in c.paragraphs:
                p.paragraph_format.space_after = Pt(0)
                for ru in p.runs:
                    ru.font.size = Pt(9)
    if repeat:
        for i in range(hdr):
            rep_header(t.rows[i])
    truth["tables"].append(dict(caption=caption, grid=g))
    doc.add_paragraph()


def fit(t, width):
    t.autofit = False
    for c in t.columns:
        c.width = Pt(width)
    for row in t.rows:
        for c in row.cells:
            c.width = Pt(width)


def build(name, out, reps=1, seed=0):
    r = random.Random(seed)
    st = STYLES[name.split("-")[0]]
    numbered = name.startswith("numbered")
    toc = name.startswith("toconly")
    two = name.startswith("twocol")
    d = Document()
    d.styles["Normal"].font.name = "Liberation Serif" if two else "Liberation Sans"
    d.styles["Normal"].font.size = Pt(10 if two else 11)
    truth = dict(headings=[], tables=[], paras=[])
    s = d.sections[0]
    s.header.paragraphs[0].text = "Protocol ABC-123, Version 2.0\tConfidential"
    fp = s.footer.paragraphs[0]
    fp.add_run("Sponsor Confidential Information   Page ")
    field(fp, "PAGE")
    p = d.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    ru = p.add_run("A Randomized Study of Compound X in Adults")
    ru.bold = True
    ru.font.size = Pt(20)
    d.add_paragraph("Sponsor: Example Pharma")
    d.add_paragraph("Date: 01 January 2026")
    truth["title"] = "A Randomized Study of Compound X in Adults"
    flat = []

    def walk(ns, lv, pre):
        for i, (t, ch) in enumerate(ns, 1):
            num = pre + [i]
            flat.append((lv, t, num))
            walk(ch, lv + 1, num)

    walk(SECTIONS, 1, [])
    if toc:
        d.add_page_break()
        d.add_paragraph().add_run("Table of Contents").bold = True
        pg = 3
        for lv, t, _ in flat:
            p = d.add_paragraph()
            p.paragraph_format.left_indent = Pt(14 * (lv - 1))
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.tab_stops.add_tab_stop(Inches(6), 2, 1)
            p.add_run(f"{t}\t{pg}")
            pg += r.random() < 0.5
    if two:
        s2 = d.add_section(WD_SECTION.CONTINUOUS)
        c = s2._sectPr.xpath("./w:cols")[0]
        c.set(qn("w:num"), "2")
        c.set(qn("w:space"), "400")
    else:
        d.add_page_break()
    nt = 0
    for rep in range(reps):
        for k, (lv, t, num) in enumerate(flat):
            if reps > 1:
                t = f"{t} Part {rep + 1}"
                num = [num[0] + rep * len(SECTIONS)] + num[1:]
            sty = st[lv - 1]
            txt = t.upper() if sty.get("caps") else t
            if numbered:
                txt = ".".join(map(str, num)) + (" " if lv > 1 else " ") + txt
            p = d.add_paragraph()
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(4)
            p.paragraph_format.keep_with_next = True
            fmt(p.add_run(txt), sty)
            truth["headings"].append([lv, txt])
            if (
                lv < 3
                and k + 1 < len(flat)
                and flat[k + 1][0] > lv
                and not t.startswith(("Overall", "Dosing"))
                and r.random() < 0.5
            ):
                continue  # stacked headings
            for _ in range(r.randint(1, 3)):
                x = para(r)
                d.add_paragraph(x)
                truth["paras"].append(x)
            if t.startswith(("Inclusion", "Exclusion")):
                for i in range(1, 7):
                    x = sent(r)
                    d.add_paragraph(f"{i}. {x}")
                    truth["paras"].append(x)
            if t.startswith("Secondary"):
                for i in range(4):
                    x = sent(r)
                    d.add_paragraph("\u2022 " + x)
                    truth["paras"].append(x)
            if t.startswith("Dosing"):
                nt += 1
                table(d, r, truth, f"Table {nt}. Dose levels", 3 if two else 4, 6)
                if two:
                    fit(d.tables[-1], 66)
            if t.startswith("Overall Design") and not two:
                nt += 1
                sc = d.add_section(WD_SECTION.NEW_PAGE)
                sc.orientation = WD_ORIENT.LANDSCAPE
                sc.page_width, sc.page_height = sc.page_height, sc.page_width
                table(d, r, truth, f"Table {nt}. Schedule of Activities", 9, 62, spans=True)
                sc = d.add_section(WD_SECTION.NEW_PAGE)
                sc.orientation = WD_ORIENT.PORTRAIT
                sc.page_width, sc.page_height = sc.page_height, sc.page_width
            if t.startswith("Causality") and not two:
                nt += 1
                table(d, r, truth, f"Table {nt}. Listing without repeated header", 4, 45, repeat=False)
            if t.startswith("Analysis Pop") and not two:
                nt += 1
                table(d, r, truth, f"Table {nt}. Borderless summary", 4, 8, grid=False)
    f = out / f"{name}.docx"
    d.save(f)
    subprocess.run(
        [
            "soffice",
            f"-env:UserInstallation=file:///tmp/lo_{name}",
            "--headless",
            "--convert-to",
            'pdf:writer_pdf_Export:{"UseTaggedPDF":{"type":"boolean","value":"false"},"ExportBookmarks":{"type":"boolean","value":"false"}}',
            "--outdir",
            str(out),
            str(f),
        ],
        check=True,
        capture_output=True,
    )
    (out / f"{name}.truth.json").write_text(json.dumps(truth, ensure_ascii=False))


if __name__ == "__main__":
    out = pathlib.Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    from concurrent.futures import ProcessPoolExecutor

    jobs = [("size", 1), ("samesize", 1), ("numbered", 1), ("toconly", 1), ("twocol", 1), ("size-long", 8)]
    with ProcessPoolExecutor(3) as ex:
        list(ex.map(build, [j[0] for j in jobs], [out] * 6, [j[1] for j in jobs], range(6)))
