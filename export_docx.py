#!/usr/bin/env python3
"""Word brief from a saved review. Usage:
  render.py ... --out review.md
  export_docx.py --review review.md --out pipeline-review.docx
The document holds the same text and tables as the chat review, in the same order. It computes nothing."""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mdparse as M  # noqa: E402

from docx import Document  # noqa: E402
from docx.enum.table import WD_TABLE_ALIGNMENT  # noqa: E402
from docx.enum.text import WD_ALIGN_PARAGRAPH  # noqa: E402
from docx.oxml import OxmlElement  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402
from docx.shared import Inches, Pt, RGBColor  # noqa: E402

NAVY = RGBColor(0x1F, 0x2A, 0x44)
GREY = RGBColor(0x5A, 0x63, 0x70)


def shade(cell, hex_):
    tcPr = cell._tc.get_or_add_tcPr()
    el = OxmlElement("w:shd")
    el.set(qn("w:val"), "clear"); el.set(qn("w:color"), "auto"); el.set(qn("w:fill"), hex_)
    tcPr.append(el)


DATE_RE = re.compile(r"(\d{4}-\d{2}(?:-\d{2})?)")


def add_text_nobreak(r, t):
    """Write text into a run, with the hyphens of a date as non-breaking hyphens so a date never splits across lines."""
    t = re.sub(r"(\d{4}-\d{2}-\d{2}) to (\d{4}-\d{2}-\d{2})", "\\1\u00a0to\u00a0\\2", t)   # a date range stays on one line
    t = re.sub(r"(\d{4}-\d{2}(?:-\d{2})?) (\(?\$)", "\\1\u00a0\\2", t)   # a date or month stays on the line of the amount that follows it
    t = re.sub(r"(\$[\d,.]+[KMB]?) to (\$[\d,.]+)", "\\1\u00a0to\u00a0\\2", t)   # an amount range stays on one line
    t = re.sub(r"\b(Best|Closed|Most) (Case|Won|Lost|Likely)\b", "\\1\u00a0\\2", t)
    t = re.sub(r"(\d+) (Best\u00a0Case)", "\\1\u00a0\\2", t)   # a count stays with the category it counts ("0 Best Case")
    t = re.sub(r"\b(\d+) of (\d+)\b", "\\1\u00a0of\u00a0\\2", t)   # "0 of 33" stays together
    for k, chunk in enumerate(DATE_RE.split(t)):
        if k % 2 == 0:
            if chunk:
                r.add_text(chunk)
            continue
        for m, piece in enumerate(chunk.split("-")):
            if m:
                r._r.append(OxmlElement("w:noBreakHyphen"))
            r.add_text(piece)


def add_runs(par, text, size=None, color=None):
    for t, b, i in M.runs(text):
        r = par.add_run()
        add_text_nobreak(r, t)
        r.bold, r.italic = b, i
        if size:
            r.font.size = Pt(size)
        if color:
            r.font.color.rgb = color


def table(doc, b):
    cols = len(b["head"])
    t = doc.add_table(rows=1, cols=cols)
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for j, h in enumerate(b["head"]):
        c = t.rows[0].cells[j]
        c.text = ""
        add_runs(c.paragraphs[0], h, 9)
        for r in c.paragraphs[0].runs:
            r.bold = True
        shade(c, "E4E8EF")
        if j < len(b["right"]) and b["right"][j]:
            c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    for row in b["rows"]:
        cells = t.add_row().cells
        for j in range(cols):
            v = row[j] if j < len(row) else ""
            cells[j].text = ""
            add_runs(cells[j].paragraphs[0], v, 9)
    # column widths follow the content, so a deal name is not squeezed into a narrow column beside a wide one
    weights = []
    for j in range(cols):
        longest = max([len(b["head"][j])] + [len(r[j]) for r in b["rows"] if j < len(r)])
        is_num = j < len(b["right"]) and b["right"][j]
        weights.append(min(max(longest, 6), 60 if cols <= 4 else 44 if cols == 5 else 32) + (7 if cols >= 6 and longest <= 14 else 4))   # the longest value plus padding; long text is capped
    if cols >= 5 and not (b["right"] and b["right"][-1]):   # a long explanation in the last column gets the room it needs, not an equal share
        last_ = max([len(b["head"][-1])] + [len(r[-1]) for r in b["rows"] if len(r) == cols])
        if last_ > 45:
            weights[-1] = min(last_, 90) * 2.4 + 4
            weights[1:-1] = [min(w_, 9) for w_ in weights[1:-1]]   # the middle columns hold short values: names of owners, stages, dates, amounts
            first_ = max([len(b["head"][0])] + [len(r[0]) for r in b["rows"] if r])
            if not (b["right"] and b["right"][0]) and first_ > 18:
                weights[0] = max(weights[0], min(first_, 40) * 3.2)   # a long deal name in the first column is not squeezed beside the explanation
    total_w = 6.7
    t.autofit = False
    def unbreakable(j):   # the longest piece of a column that Word cannot wrap: a figure, a date, a date range
        cells_ = [b["head"][j]] + [r[j] for r in b["rows"] if j < len(r)]
        longest_ = 0
        for c_ in cells_:
            t_ = re.sub(r"(\d{4}-\d{2}-\d{2}) to (\d{4}-\d{2}-\d{2})", r"\1~to~\2", M.plain(c_))
            t_ = re.sub(r"\b(\d+) of (\d+)\b", r"\1~of~\2", t_)
            t_ = t_.replace("/", "/ ")   # Word wraps a long stage name at the slash
            longest_ = max([longest_] + [len(w_) for w_ in t_.split()])
        return longest_
    mins = [unbreakable(j) * 0.073 + 0.2 for j in range(cols)]   # 9 pt characters plus the cell margins
    if sum(mins) > total_w:
        mins = [x * total_w / sum(mins) for x in mins]
    spare_ = total_w - sum(mins)
    widths_ = [Inches(mins[j] + spare_ * weights[j] / sum(weights)) for j in range(cols)]
    for j in range(cols):
        t.columns[j].width = widths_[j]   # the grid, which LibreOffice and Word follow
        for row in t.rows:
            row.cells[j].width = widths_[j]
            if j < len(b["right"]) and b["right"][j]:   # every body row, not only the last
                row.cells[j].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    lay = OxmlElement("w:tblLayout"); lay.set(qn("w:type"), "fixed"); t._tbl.tblPr.append(lay)
    for row in t.rows:   # never split one row across two pages
        cs = OxmlElement("w:cantSplit"); cs.set(qn("w:val"), "true"); row._tr.get_or_add_trPr().append(cs)
    if len(t.rows) <= 9:   # a short table stays on one page
        for row in t.rows[:-1]:
            for c in row.cells:
                for p_ in c.paragraphs:
                    p_.paragraph_format.keep_with_next = True
    # repeat the header row across pages
    trPr = t.rows[0]._tr.get_or_add_trPr()
    h = OxmlElement("w:tblHeader"); h.set(qn("w:val"), "true"); trPr.append(h)
    doc.add_paragraph()


def build(text, out):
    title, secs = M.quota_sections(M.parse(text))
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Inches(8.5), Inches(11)
    sec.left_margin = sec.right_margin = Inches(0.9)
    sec.top_margin = sec.bottom_margin = Inches(0.9)
    base = doc.styles["Normal"]
    base.font.name, base.font.size = "Calibri", Pt(10.5)
    for name, size in (("Heading 1", 16), ("Heading 2", 12)):
        st = doc.styles[name]
        st.font.name, st.font.size, st.font.color.rgb, st.font.bold = "Calibri", Pt(size), NAVY, True
    p = doc.add_paragraph()
    add_runs(p, title or "Pipeline review", 20, NAVY)
    for r in p.runs:
        r.bold = True
    n_tables = 0
    first_para_done = set()
    for h2, blocks in secs:
        if h2:
            hd1_ = doc.add_heading("", level=1)
            add_runs(hd1_, h2)
            hd1_.paragraph_format.keep_with_next = True
        for idx, b in enumerate(blocks):
            if b["t"] == "section":
                hd_ = doc.add_heading("", level=2)
                add_runs(hd_, b["text"])
                hd_.paragraph_format.keep_with_next = True
            elif b["t"] == "para":
                par = doc.add_paragraph()
                lead = h2 and "(" in h2 and h2 not in first_para_done and not any(x["t"] == "para" for x in blocks[:idx])
                if lead:  # the takeaway, first under each quota: set apart
                    first_para_done.add(h2)
                    par.paragraph_format.left_indent = Inches(0.15)
                    pPr = par._p.get_or_add_pPr()
                    bd = OxmlElement("w:pBdr"); left = OxmlElement("w:left")
                    for k, v in (("val", "single"), ("sz", "18"), ("space", "6"), ("color", "1F2A44")):
                        left.set(qn("w:" + k), v)
                    bd.append(left); pPr.append(bd)
                    add_runs(par, b["text"], 11.5)
                else:
                    add_runs(par, b["text"])
                par.paragraph_format.space_after = Pt(6)
                nxt = blocks[idx + 1]["t"] if idx + 1 < len(blocks) else None
                if nxt in ("table", "bullets") or b["text"].rstrip().endswith(":") or (lead and nxt == "section"):   # a quota heading and its takeaway stay with the section after them
                    par.paragraph_format.keep_with_next = True
            elif b["t"] == "bullets":
                lv = b.get("levels") or [0] * len(b["items"])
                for k_, (it, l_) in enumerate(zip(b["items"], lv)):
                    par = doc.add_paragraph(style="List Bullet 2" if l_ else "List Bullet")
                    add_runs(par, it)
                    if not l_ and k_ + 1 < len(lv) and lv[k_ + 1]:   # a group heading stays with its first deal
                        par.paragraph_format.keep_with_next = True
                    if h2 and h2.startswith("Assumptions") and k_ < 3:   # the heading never sits at the foot of a page with one or two bullets
                        par.paragraph_format.keep_with_next = True
            elif b["t"] == "table":
                table(doc, b); n_tables += 1
    foot = doc.sections[0].footer.paragraphs[0]
    foot.text = "Pipeline review. Figures are as of the date in the title."
    for r in foot.runs:
        r.font.size, r.font.color.rgb = Pt(8), GREY
    doc.save(out)
    return {"path": out, "sections": len(secs), "tables": n_tables}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--review", required=True, help="markdown saved by render.py --out")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    text = open(a.review, encoding="utf-8").read()
    if "Not safe to present yet" in text:
        print("The review says it is not safe to present yet (a deal-type question is open). No document written.", file=sys.stderr)
        return 3
    import json
    print(json.dumps(build(text, a.out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
