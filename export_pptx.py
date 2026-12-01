#!/usr/bin/env python3
"""PowerPoint deck from a saved review. Usage:
  render.py ... --out review.md
  export_pptx.py --review review.md --out pipeline-review.pptx
Every section of the review gets a slide, split when it does not fit, so nothing is dropped and nothing is
recomputed. Tables keep their rows; long text runs on to a continuation slide."""
import argparse
import json
import re
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mdparse as M  # noqa: E402

from pptx import Presentation  # noqa: E402
from pptx.dml.color import RGBColor  # noqa: E402
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR  # noqa: E402
from pptx.util import Inches, Pt  # noqa: E402

NAVY, INK, MUTED, TINT, WHITE = RGBColor(0x1B, 0x26, 0x4F), RGBColor(0x22, 0x28, 0x33), RGBColor(0x66, 0x6E, 0x7A), \
    RGBColor(0xE6, 0xEA, 0xF2), RGBColor(0xFF, 0xFF, 0xFF)
W, H = 10.0, 5.625
LEFT, TOP, BOT = 0.5, 1.25, 5.2   # content runs from TOP to BOT
CW = W - 2 * LEFT
FONT = "Calibri"


def runs_into(par, text, size, color=INK, bold=False):
    for t, b, i in M.runs(text):
        r = par.add_run()
        t = re.sub(r"\b(\d+) of (\d+)\b", "\\1\u00a0of\u00a0\\2", t)   # "1 of 14" stays together
        t = re.sub(r"\b(Best|Closed|Most) (Case|Won|Lost|Likely)\b", "\\1\u00a0\\2", t)   # a forecast category stays on one line
        t = re.sub(r"(\d+) (Best\u00a0Case)", "\\1\u00a0\\2", t)   # a count stays with the category it counts
        t = re.sub(r"(\$[\d,.]+[KMB]?) to (\$[\d,.]+)", "\\1\u00a0to\u00a0\\2", t)
        r.text = re.sub(r"(\d{4})-(\d{2})(?:-(\d{2}))?", lambda m_: "\u2011".join(x for x in m_.groups() if x), t)   # a date never breaks at its hyphens
        r.font.size, r.font.name, r.font.color.rgb = Pt(size), FONT, color
        r.font.bold, r.font.italic = bold or b, i


def est_lines(text, width_in, pt):
    per = max(int(width_in * 72 / (pt * 0.46)), 10)
    return max(1, math.ceil(len(M.plain(text)) / per))


def text_height(text, pt, width=CW):
    return est_lines(text, width, pt) * pt * 1.25 / 72 + 0.1


def table_height(head, rows, widths, pt):
    h = 0
    for r in [head] + rows:
        h += max(est_lines(r[j] if j < len(r) else "", widths[j] - 0.15, pt) for j in range(len(head))) * pt * 1.25 / 72 + 0.07
    return h


def col_widths(b):
    """The fitted widths, with a column of figures capped so its numbers stay near their header; the spare goes to the text columns."""
    w = _col_widths(b)
    right = b.get("right") or []
    cap = 1.7
    over = sum(max(w[j] - cap, 0) for j in range(len(w)) if j < len(right) and right[j])
    if over > 0:
        text_cols = [j for j in range(len(w)) if not (j < len(right) and right[j])]
        if text_cols:
            tot = sum(w[j] for j in text_cols)
            for j in range(len(w)):
                if j < len(right) and right[j]:
                    w[j] = min(w[j], cap)
            for j in text_cols:
                w[j] += over * w[j] / tot
    return w


def _col_widths(b):
    """Each column gets the width its longest unbroken figure needs; spare width goes to the wordiest columns."""
    n = len(b["head"])
    longest, need = [], []
    for j in range(n):
        cells = [b["head"][j]] + [r[j] if j < len(r) else "" for r in b["rows"]]
        longest.append(max(len(M.plain(c)) for c in cells))
        word = max(len(w) for c in cells for w in (M.plain(c).split() or [""]))
        need.append(min(max(word, 4) * 0.088 + 0.2, 2.2))
        rng_ = [len(M.plain(c)) for c in cells if re.search(r"\d{4}-\d{2}-\d{2} to \d{4}-\d{2}-\d{2}", M.plain(c))]
        if rng_:   # a "date to date" cell must not wrap inside a date
            need[j] = max(need[j], max(rng_) * 0.088 + 0.2)
    if sum(need) >= CW:
        dated = [j for j in range(n) if any(re.search(r"\d{4}-\d{2}-\d{2}", M.plain(c)) for c in [b["head"][j]] + [r[j] if j < len(r) else "" for r in b["rows"]])]
        keep_ = sum(max(need[j], 11 * 0.088 + 0.25) for j in dated)   # a date column keeps the width its longest date needs
        rest_ = [j for j in range(n) if j not in dated]
        if dated and rest_ and keep_ < CW * 0.6:
            sc = (CW - keep_) / sum(need[j] for j in rest_)
            return [max(need[j], 11 * 0.088 + 0.25) if j in dated else need[j] * sc for j in range(n)]
        return [CW * x / sum(need) for x in need]
    if max(longest) <= 16:   # a short table of figures: even columns read better than one stretched column
        return [CW / n] * n
    spare = CW - sum(need)
    want = [max(l * 0.085 + 0.2 - x, 0) for l, x in zip(longest, need)]
    tot = sum(want) or 1
    return [x + spare * w / tot for x, w in zip(need, want)]


class Deck:
    def __init__(self):
        self.prs = Presentation()
        self.prs.slide_width, self.prs.slide_height = Inches(W), Inches(H)
        self.blank = self.prs.slide_layouts[6]
        self.slide = None
        self.y = TOP
        self.count = 0
        self.footer = None   # set when the review is Provisional: printed at the foot of every slide after the cover

    def new_slide(self, title, caption=None, dark=False):
        s = self.prs.slides.add_slide(self.blank)
        self.count += 1
        if dark:
            bg = s.background.fill; bg.solid(); bg.fore_color.rgb = NAVY
        if caption:
            tb = s.shapes.add_textbox(Inches(LEFT), Inches(0.28), Inches(CW), Inches(0.3))
            tb.text_frame.word_wrap = True
            tb.text_frame.margin_left = tb.text_frame.margin_right = 0
            runs_into(tb.text_frame.paragraphs[0], caption, 12, MUTED)
        tb = s.shapes.add_textbox(Inches(LEFT), Inches(0.5 if caption else 0.4), Inches(CW), Inches(0.7))
        tf = tb.text_frame; tf.word_wrap = True; tf.margin_left = tf.margin_right = 0
        runs_into(tf.paragraphs[0], title, 28 if len(title) <= 34 else 22, WHITE if dark else NAVY, True)
        if self.footer and not dark:
            fb = s.shapes.add_textbox(Inches(W - LEFT - 3.2), Inches(0.1), Inches(3.2), Inches(0.25))
            fb.text_frame.word_wrap = True; fb.text_frame.margin_left = fb.text_frame.margin_right = 0
            runs_into(fb.text_frame.paragraphs[0], self.footer, 10, MUTED)
            fb.text_frame.paragraphs[0].alignment = PP_ALIGN.RIGHT
        self.slide, self.y, self.cap = s, TOP, caption
        self.title_tf, self.names, self.cont = tf, [title.replace(" (continued)", "")], title.endswith("(continued)")
        return s

    def retitle(self, name, first=False):
        """A slide that now holds two sections is named for both, so its title is true. first=True puts the name first, for a section that leads the slide."""
        short = short_name(name)
        if short.lower() in " ".join(short_name(n) for n in self.names).lower():
            return
        if first:
            self.names.insert(0, short)
        else:
            self.names.append(short)
        if self.names[0] == "Other notes" and len(self.names) > 1:   # the placeholder title gives way to the sections the slide really holds
            self.names = self.names[1:]
        parts = [short_name(self.names[0])] + [n[0].lower() + n[1:] if n.split()[0] not in ("Commit",) else n
                                              for n in map(short_name, self.names[1:])]
        title = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
        if self.cont:
            title += " (continued)"
        for p_ in self.title_tf.paragraphs[1:]:
            p_._p.getparent().remove(p_._p)
        for r_ in list(self.title_tf.paragraphs[0].runs):
            r_._r.getparent().remove(r_._r)
        runs_into(self.title_tf.paragraphs[0], title, 28 if len(title) <= 34 else 22, NAVY, True)

    def sub(self, text):
        tb = self.slide.shapes.add_textbox(Inches(LEFT), Inches(self.y + 0.1), Inches(CW), Inches(0.35))
        tb.text_frame.word_wrap = True; tb.text_frame.margin_left = 0
        runs_into(tb.text_frame.paragraphs[0], text, 16, NAVY, True)
        self.y += 0.5

    def room(self, need):
        return self.y + need <= BOT

    def para(self, text, pt=14, bold=False, color=INK):
        tb = self.slide.shapes.add_textbox(Inches(LEFT), Inches(self.y), Inches(CW), Inches(text_height(text, pt)))
        tf = tb.text_frame; tf.word_wrap = True; tf.margin_left = tf.margin_right = 0; tf.margin_top = tf.margin_bottom = Inches(0.03)
        runs_into(tf.paragraphs[0], text, pt, color, bold)
        self.y += text_height(text, pt) + 0.05

    def bullets(self, items, pt=14):
        for it in items:
            lvl = it.startswith("\x01")
            it = it.lstrip("\x01")
            ind = 0.35 if lvl else 0
            tb = self.slide.shapes.add_textbox(Inches(LEFT + ind), Inches(self.y), Inches(CW - ind), Inches(text_height(it, pt, CW - 0.3 - ind)))
            tf = tb.text_frame; tf.word_wrap = True; tf.margin_left = tf.margin_right = 0
            runs_into(tf.paragraphs[0], ("–  " if lvl else "•  ") + it, pt - (1 if lvl else 0))
            self.y += text_height(it, pt, CW - 0.3 - ind)

    def table(self, head, rows, right, widths, pt=12):
        shape = self.slide.shapes.add_table(len(rows) + 1, len(head), Inches(LEFT), Inches(self.y), Inches(CW), Inches(0.3))
        t = shape.table
        for j, w in enumerate(widths):
            t.columns[j].width = Inches(w)
        for i, row in enumerate([head] + rows):
            for j in range(len(head)):
                c = t.cell(i, j)
                c.margin_left = c.margin_right = Inches(0.06); c.margin_top = c.margin_bottom = Inches(0.03)
                c.vertical_anchor = MSO_ANCHOR.MIDDLE
                tf = c.text_frame; tf.word_wrap = True
                v = row[j] if j < len(row) else ""
                runs_into(tf.paragraphs[0], v, pt, NAVY if i == 0 else INK, i == 0)
                if j < len(right) and right[j]:
                    tf.paragraphs[0].alignment = PP_ALIGN.RIGHT
                c.fill.solid(); c.fill.fore_color.rgb = TINT if i == 0 else WHITE
        self.y += table_height(head, rows, widths, pt) + 0.15


def group_height(bl):
    h = 0
    for b in bl:
        if b["t"] == "para":
            h += text_height(b["text"], 14) + 0.05
        elif b["t"] == "bullets":
            h += sum(text_height(i, 14, CW - 0.3) for i in b["items"])
        elif b["t"] == "table":
            h += table_height(b["head"], b["rows"], col_widths(b), 12) + 0.15
    return h


def lead_height(bl):
    """Height of what must stay together at the top of a section: its first paragraph and the header plus two rows of its first table."""
    h = 0
    for b in bl:
        if b["t"] == "para":
            h += text_height(b["text"], 14) + 0.05
        elif b["t"] == "table":
            return h + table_height(b["head"], b["rows"][:2], col_widths(b), 12) + 0.15
        else:
            break
    return h


KEY_FINDINGS = ("Deal-type rules placed", "renew in the name", "set by stage", "create by", "Without them", "mapping changed")


MAIN_ORDER = ("Chance of making the number", "The number", "Where it depends", "Where to spend discussion time",
              "Questions the record cannot answer", "What changed", "How far to trust the Commit call", "Look ahead",
              "Pipeline to create", "Data findings")
APPENDIX = ("Shape of the pipeline", "Trend across saved snapshots", "Themes across deals", "Stage discipline")
ALWAYS_SHOWN = ("Next-period target is", "What changed:", "Read first", "Note:", "Open pipeline:", "Expected assumes", "At the closed-history win rate", "A typical won deal", "About $")
SHORT = {"How far to trust the Commit call": "Commit trust", "Where to spend discussion time": "Discussion",
         "Questions the record cannot answer": "Questions", "Look ahead": "Look ahead", "Pipeline to create": "Pipeline to create", "Trend across saved snapshots": "Trend",
         "Shape of the pipeline": "Pipeline shape", "Themes across deals": "Themes", "Stage discipline": "Stage discipline"}


def short_name(name):
    for k, v in SHORT.items():
        if name.startswith(k):
            return v
    return name


def one_row_line(tb):
    """A one-row table as a line that uses its headers: 'Stage Discovery: 5 deals, $213,000'."""
    head, row = [M.plain(h) for h in tb["head"]], [M.plain(c) for c in tb["rows"][0]]
    if len(head) < 3 or len(head) != len(row):
        return ", ".join(row)
    pairs = list(zip(head, row))
    first = []
    rest = []
    flag_, trait_ = None, None
    for h, c in pairs:
        if h.lower() in ("deals", "deal") or h.lower().startswith("of "):
            if h.lower() in ("deals", "deal"):
                rest.append("%s %s" % (c, "deal" if c.strip() == "1" else "deals"))
        elif c.startswith("$"):
            rest.append(c)
        elif h.lower() in ("share",):
            rest.append("%s of dollars" % c)
        else:
            if h == "Shared trait":
                trait_ = c.replace(": ", " ")
            elif h == "Flag":
                flag_ = c
            else:
                first.append("%s %s" % (h, c))
    lead_ = (("%s (%s)" % (flag_, trait_)) if flag_ and trait_ else (flag_ or trait_ or ""))
    return "%s: %s" % (", ".join(([lead_] if lead_ else []) + first), ", ".join(rest))


def sentences(text):
    t = M.plain(text)
    return [x for x in re.split(r"(?<=[.!?])\s+(?=[A-Z\[$0-9])", t) if x]


def _chance_pair(text):
    ss = sentences(text)
    tail = [s for s in ss[1:] if "would also have to close" in s or "reachable only if" in s]
    return [ss[0]] + (tail[-1:] if tail else ss[1:2])


def headline(text, words=60):
    """The first sentences of a paragraph up to about `words` words (at least one), plus any sentence that says Expected leaves a lane out."""
    out, count = [], 0
    for k, sn in enumerate(sentences(text)):
        keep = (k == 0 or count < words or "leaves out" in sn or "entirely one deal" in sn
                or sn.startswith(("Without it,", "One deal,", "Closing every other open deal", "Expected rests on one deal")) or "without it Expected" in sn)   # the one-deal finding and its figure stay on the slide
        if keep:
            out.append(sn)
            count += len(sn.split())
    return " ".join(out)


def order_key(name):
    for k, p in enumerate(MAIN_ORDER):
        if name.startswith(p):
            return k
    return len(MAIN_ORDER)


def is_appendix(name):
    return name.startswith(APPENDIX)


def plain_notes(bl, rows=False):
    out = []
    for b in bl:
        if b.get("carried") or b.get("pointer"):   # shown on the slide as its own line; not repeated in the notes
            continue
        if b["t"] == "para":
            out.append(M.plain(b["text"]))
        elif b["t"] == "bullets":
            out += ["- " + M.plain(i) for i in b["items"]]
        elif rows and b["t"] == "table" and len(b["rows"]) <= 1:   # a one-row table moved off the slide keeps its row in the notes
            for r in b["rows"]:
                c_ = [M.plain(str(v)) for v in r]
                if len(c_) == 3 and not b["head"][0] and b["head"][1] == "Deals":   # a movement row reads like the slide line: label: N deals ($X)
                    out.append("%s: %s %s (%s)" % (c_[0], c_[1], "deal" if c_[1].strip() == "1" else "deals", c_[2]))
                else:
                    out.append(", ".join(("%s: %s" % (h, v)) if h else v for h, v in zip(b["head"], c_)))
    return out


class Slides(Deck):
    def set_notes(self, lines):
        lines = [x for x in lines if x]
        if lines and self.slide is not None:
            tf = self.slide.notes_slide.notes_text_frame
            tf.text = "\n\n".join(lines)

    def add_notes(self, lines):
        prev = self.slide.notes_slide.notes_text_frame.text if self.slide.has_notes_slide else ""
        self.set_notes(([prev] if prev else []) + lines)

    def items(self, ttl, bl, lead_pt):
        """What a section puts on its slide: (kind, payload, point size). Everything else stays in the speaker notes."""
        out, first_para = [], True
        for k, b in enumerate(bl):
            if b["t"] == "para":
                txt = M.plain(b["text"])
                if txt.startswith("Expected assumes"):
                    mm = re.search(r"across the (\d+) closed .*? deals.*?\(([^,()]+?) history[,)]", txt)   # the win rate and its n stay; the rest is in the notes
                    txt = sentences(txt)[0].rstrip(".") + (" (%s closed deals, %s history)." % (mm.group(1), mm.group(2)) if mm else ".")
                if txt.startswith("How past forecasts landed. For each earlier period"):
                    txt = "How past forecasts landed, one row per period that has ended (the full wording is in the notes):"
                if txt.startswith("Note: no deal in a lane was open on the snapshot"):
                    txt = "Note: nothing in a lane was open on that snapshot, so that row tests nothing."   # the full sentence stays in the notes
                if txt.startswith("Open pipeline:"):
                    txt = " ".join(x for x in sentences(txt) if not x.startswith("Past due means"))   # the definition stays in the notes
                if ttl.startswith("Pipeline to create") and txt.startswith("At the closed-history"):   # the figures a reader acts on stay on the slide; the method sentence goes to the notes
                    txt = " ".join(x for x in sentences(txt) if not x.startswith("This uses the dollar win rate"))
                    shown = txt
                elif txt.startswith(ALWAYS_SHOWN) or re.match(r"The \d+ largest of the", txt) or "cannot tell yet" in txt[:90] or txt.startswith(("Nothing moved", "How past forecasts landed.")) or (ttl.startswith("Trend") and txt.startswith("From ")):   # the reason a check shows n/a stays beside the table
                    shown = txt if len(txt.split()) <= (90 if txt.startswith("Open pipeline:") else 45) else headline(txt, 28)   # the Open pipeline line is relayed whole
                elif first_para:
                    shown = headline(txt, 40 if ttl != "Takeaway" else 45)
                else:
                    shown = None
                if not txt.startswith("What changed:"):   # the carried-over line does not use up the section's own lead line
                    first_para = False
                if shown:
                    out.append(("para", shown, (20 if len(shown.split()) <= 55 else 17) if (ttl == "Takeaway" and k == 0) else 11 if shown.startswith("Open pipeline:") else lead_pt if k == 0 else 13))
            elif b["t"] == "bullets":
                first_para = False
                lv = b.get("levels") or [0] * len(b["items"])
                cap_ = 9 if any(lv) else (5 if ttl.startswith("Assumptions") else 6 if ttl == "Data findings" else 4 if ttl in ("Also worth knowing", "Notes") else 6)
                pairs_ = list(zip(b["items"], lv))
                if ttl in ("Also worth knowing", "Data findings"):   # the findings that change a reading come first, so the cap never drops them
                    norm_ = lambda t_: re.sub(r"[^a-z0-9]", "", t_.lower())
                    pairs_.sort(key=lambda p_: 0 if any(norm_(k_) in norm_(M.plain(p_[0])) for k_ in KEY_FINDINGS) else 1)
                cap_ = max(cap_, 12) if any(lv) else cap_
                shown_ = pairs_[:cap_]
                while any(lv) and shown_ and not shown_[-1][1] and len(pairs_) > len(shown_) and pairs_[len(shown_)][1]:
                    shown_.pop()   # never end the slide on a heading whose deals went to the notes
                cap_ = len(shown_) if len(pairs_) > len(shown_) else cap_
                for it, l_ in shown_:
                    out.append(("bullet", ("\x01" if l_ else "") + ((M.plain(it) if len(M.plain(it)) <= 120 else headline(it, 18)) if ttl.startswith("Assumptions") else headline(it, 30)), 12 if ttl.startswith("Assumptions") else 14))
                if len(b["items"]) > cap_:
                    m_ = len(b["items"]) - cap_
                    out.append(("para", "%d more %s in the speaker notes." % (m_, "is" if m_ == 1 else "are"), 12))
            elif b["t"] == "table":
                first_para = False
                out.append(("table", b, 12))
        if ttl.startswith("Look ahead"):   # the coverage line sits right under the first line, before the tables
            k_ = next((i for i, it in enumerate(out) if it[0] == "para" and it[1].startswith("Next-period target is")), None)
            if k_ is not None and k_ > 1:
                out.insert(1, out.pop(k_))
        return out

    def need(self, its):
        h = 0.5
        for kind, v, pt in its:
            h += (table_height(v["head"], v["rows"], col_widths(v), 12) + 0.15) if kind == "table" else text_height(v, pt, CW - (0.3 if kind == "bullet" else 0))
        return h

    def section(self, ttl, cap, bl, lead_pt=16, share=False):
        """One section: a headline, its tables, and any must-show lines on the slide; the full prose goes to the speaker notes.
        A short section shares the slide before it when it fits."""
        its = self.items(ttl, bl, lead_pt)
        notes = plain_notes(bl)
        tbl_ = [i for i, it in enumerate(its) if it[0] == "table"]
        if ttl.startswith("Look ahead") and len(tbl_) >= 2 and self.need(its) > BOT - TOP + 0.5:   # too much for one slide: the stage mix goes to the notes, the deal list stays
            v_ = its[tbl_[0]][1]
            notes += ["Stage mix:"] + [", ".join(M.plain(str(c_)) for c_ in r_) for r_ in v_["rows"]]
            its[tbl_[0]] = ("para", "The stage mix of these deals is in the speaker notes.", 12)
        if (share and self.slide is not None and self.cap == cap and self.y > TOP + 0.1 and len(its) <= 2 and its[0][0] == "bullet"
                and self.need(its) > BOT - self.y):   # a lone finding with no room beside the slide before: its notes, not a slide of its own
            self.add_notes([ttl] + notes)
            return
        if (share and self.slide is not None and self.cap == cap and self.y > TOP + 0.1 and self.need(its) <= BOT - self.y + (0.5 if ((self.y < 2.6 or self.need(its) <= 1.4) and its[0][0] != "bullet") else 0)):
            self.sub(ttl)
            self.retitle(ttl)
            prev = self.slide.notes_slide.notes_text_frame.text if self.slide.has_notes_slide else ""
            self.set_notes(([prev] if prev else []) + [ttl] + notes)
        else:
            self.new_slide(ttl, cap)
            self.set_notes(notes)
        for kind, v, pt in its:
            if kind == "para":
                if not self.room(text_height(v, pt) - (0.8 if v.startswith(ALWAYS_SHOWN) else 0.3)):   # the estimate runs high; allow a little into the bottom margin
                    self.new_slide(ttl + " (continued)", cap)
                self.para(v, pt)
            elif kind == "bullet":
                if not self.room(text_height(v.lstrip("\x01"), pt, CW - 0.3) - (0.45 if ttl.startswith("Assumptions") else 0.3)):
                    self.new_slide(ttl + " (continued)", cap)
                self.bullets([v], pt)
            else:
                widths, rows = col_widths(v), list(v["rows"])
                while rows:
                    fit = []
                    for r in rows:
                        slack = 0.55 if len(rows) - len(fit) <= 2 else 0   # the height estimate runs high; do not strand two rows
                        if self.y + table_height(v["head"], fit + [r], widths, 12) <= BOT + slack:
                            fit.append(r)
                        else:
                            break
                    if not fit:
                        if self.y > TOP + 0.1:
                            self.new_slide(ttl + " (continued)", cap)
                            continue
                        fit = rows[:1]
                    if ttl.startswith("Look ahead") and rows[len(fit):] and len(fit) >= 3 and v is its[-1][1]:   # a long deal list never makes a slide of its own: the rest goes to the notes
                        left_ = rows[len(fit):]
                        self.table(v["head"], fit, v["right"], widths)
                        self.add_notes(["More deals in this window:"] + [", ".join(M.plain(str(c_)) for c_ in r_) for r_ in left_])
                        if self.room(0.3):
                            self.para("%d more %s in the speaker notes." % (len(left_), "deal is" if len(left_) == 1 else "deals are"), 12, color=MUTED)
                        break
                    self.table(v["head"], fit, v["right"], widths)
                    rows = rows[len(fit):]
                    if rows:
                        self.new_slide(ttl + " (continued)", cap)

    def notes_slide(self, ttl, cap, parts, extra=None):
        """Short sections with no table share one slide: a sub-heading and a headline each, full text in the notes."""
        need = 0.2 + sum(0.5 + text_height(headline((b0["text"] if b0["t"] == "para" else b0["items"][0]), 30), 13)
                         for _, bl in parts for b0 in [next((b for b in bl if b["t"] in ("para", "bullets")), None)] if b0)
        if self.slide is not None and self.cap == cap and self.y > TOP + 0.1 and need <= BOT - self.y:
            allnotes = [self.slide.notes_slide.notes_text_frame.text] if self.slide.has_notes_slide else []
        elif self.slide is not None and len(parts) <= 2 and need <= 1.4:
            n_ = [self.slide.notes_slide.notes_text_frame.text] if self.slide.has_notes_slide else []   # a line or two: speaker notes of the last slide, not a slide of their own
            for name, bl in parts:
                n_ += [name] + plain_notes(bl) + [M.plain(b["text"]) for b in bl if b.get("pointer")]
            self.set_notes(n_ + list(extra or []))
            return
        else:
            self.new_slide(ttl, cap)
            allnotes = []
        for name, bl in parts:
            paras = [b for b in bl if b["t"] in ("para", "bullets")]
            if not paras:
                continue
            pn_ = plain_notes(bl)
            allnotes += (["%s" % name] + pn_) if pn_ else []
            if self.names and name not in self.names:
                self.retitle(name)
            lead = paras[0]
            sh = headline(lead["text"] if lead["t"] == "para" else lead["items"][0], 30)
            if lead.get("pointer") and sh.startswith(name + ": "):
                sh = sh[len(name) + 2:]   # the sub-heading already says the section name
                sh = sh[:1].upper() + sh[1:]
            if not self.room(0.5 + text_height(sh, 13)):
                self.new_slide(ttl + " (continued)", cap)
            self.sub(name)
            self.para(sh, 13)
        self.set_notes(allnotes + list(extra or []))


def compact_changed(g):
    """The What changed section as one short paragraph: its lead sentences and each table row as 'label: N deals ($X)'."""
    parts = []
    for b in g:
        if b["t"] == "para":
            t_ = M.plain(b["text"])
            if t_.startswith("No movement in"):
                continue
            parts.append(t_.rstrip("."))
        elif b["t"] == "table":
            for r_ in b["rows"]:
                c_ = [M.plain(x) for x in r_]
                if len(c_) >= 3:
                    parts.append("%s: %s %s (%s)" % (c_[0], c_[1], "deal" if c_[1].strip() == "1" else "deals", c_[2]))
                else:
                    parts.append(" ".join(c_))
    if any(p_.startswith("Forecast changed:") for p_ in parts):   # the named deal already says it; the count row would repeat it
        parts = [p_ for p_ in parts if not p_.startswith("Forecast category changed:")]
    keep, words = [], 0
    for p_ in parts:
        if not p_ or p_.startswith("Pushes are tracked") or re.match(r"^(Pushed out of|Pulled into) the period: 0 deals", p_):
            continue
        for s_ in sentences(p_ + "."):   # a paragraph may hold several sentences; each is judged on its own
            s_ = s_.rstrip(".")
            if s_.startswith("Pushes are tracked") or re.match(r"^(Pushed out of|Pulled into) the period: 0 deals", s_):
                continue
            w_ = len(s_.split())
            if keep and words + w_ > 30:
                continue
            keep.append(s_)
            words += w_
    return (". ".join(keep) + ".") if keep else ""


def split_groups(blocks):
    lead, groups, cur_name, cur = [], [], None, []
    for b in blocks:
        if b["t"] == "section":
            if cur_name is None:
                lead = cur
            else:
                groups.append((cur_name, cur))
            cur_name, cur = b["text"], []
        else:
            cur.append(b)
    if cur_name is None:
        lead = cur
    else:
        groups.append((cur_name, cur))
    return lead, groups


def build(text, out):
    title, secs = M.quota_sections(M.parse(text))
    d = Slides()
    s = d.new_slide(title or "Pipeline review", dark=True)
    labels = [h for h, _ in secs if h and "(" in h]
    tb = s.shapes.add_textbox(Inches(LEFT), Inches(2.2), Inches(CW), Inches(1.5))
    tb.text_frame.word_wrap = True; tb.text_frame.margin_left = 0
    for k, lab in enumerate(labels[:6]):
        p = tb.text_frame.paragraphs[0] if k == 0 else tb.text_frame.add_paragraph()
        runs_into(p, lab, 16, RGBColor(0xCA, 0xDC, 0xFC))
    appendix, rest = [], []
    for h2, blocks in secs:
        lead, groups = split_groups(blocks)
        if h2 and "(" in h2:   # a quota: its takeaway, then the sections in reading order
            empty = any("No open deals are dated inside the period" in (b.get("text") or "") for _, g in groups for b in g)
            d.section("Takeaway", h2, lead, 16)
            main = sorted([(n, g) for n, g in groups if not is_appendix(n)], key=lambda t: order_key(t[0]))
            side = [(n, g) for n, g in groups if is_appendix(n)]
            if empty:   # nothing is open in the period: keep the number and what looks ahead, move the rest to the appendix
                keep = [(n, g) for n, g in main if n.startswith(("The number", "Look ahead", "Pipeline to create", "Data findings", "What changed"))]
                side += [(n, g) for n, g in main if (n, g) not in keep]
                main = keep
            pending_ = None
            carry_notes_ = None
            pending_notes_ = []
            for n, g in main:
                if pending_ is not None:   # a short "What changed" that had no room before rides at the head of the next slide
                    wc2_ = " ".join(M.plain(b["text"]) for b in pending_ if b["t"] == "para")
                    g = ([{"t": "para", "text": "What changed: " + wc2_, "carried": True}] if wc2_ else []) + [b for b in pending_ if b["t"] != "para"] + g
                    pending_ = None
                    carry_notes_ = pending_notes_
                only_not_shown = (len(g) == 1 and g[0]["t"] == "para" and g[0]["text"].startswith("Not shown"))
                one_row = n.startswith("Where it depends") and sum(len(b["rows"]) for b in g if b["t"] == "table") == 1
                if one_row:   # one deal: the Takeaway already names it, so the table goes to the notes, with a pointer line on the slide
                    d.add_notes([n] + plain_notes(g, True))
                    tb1_ = next(b for b in g if b["t"] == "table")
                    r1_ = [M.plain(c_) for c_ in tb1_["rows"][0]]
                    amt_ = next((c_ for c_ in r1_ if c_.startswith("$")), "")
                    ptr_ = "%s: %s%s is the only deal. The full table is in the speaker notes." % (n, r1_[0], (" (%s)" % amt_) if amt_ else "")
                    if d.slide is not None and d.room(text_height(ptr_, 12) + 0.1):
                        d.para(ptr_, 12, color=MUTED)
                        d.retitle(n)   # the pointer line makes this a second section on the slide, so the title names it
                    continue
                if only_not_shown or (n.startswith("Chance of making") and any(b["t"] == "para" and b["text"].startswith("Not shown") for b in g)):
                    d.add_notes([n] + plain_notes(g))   # withheld: a line in the notes, and one line under the takeaway
                    nsh_ = next((M.plain(b["text"]) for b in g if b["t"] == "para" and b["text"].startswith("Not shown")), None)
                    pair_ = _chance_pair(nsh_) if nsh_ else []
                    if pair_ and pair_[0].startswith("Not shown: "):
                        pair_[0] = pair_[0][len("Not shown: "):]
                    ch_ = ("Chance of making the number is not shown: " + " ".join(pair_)) if pair_ else ""   # why it is withheld, and how much of the rest would also have to close
                    if nsh_ and n.startswith("Chance of making") and d.slide is not None:
                        mm_ = re.search(r"even then (\$[\d,]+) of the other open deals would also have to close", nsh_)
                        short_ = ("Chance of making the number is not shown: the largest open deal is larger than anything %swon in the past year. Even if it closes, %s of the other open deals would also have to close." % ("the team " if "anything the team won" in nsh_ else "", mm_.group(1))) if mm_ else None
                        for cand_ in ((short_, ch_) if (short_ and len(ch_.split()) > 40) else (ch_, short_)):
                            if cand_ and d.room(text_height(cand_, 12) + 0.1):
                                d.para(cand_, 12, color=MUTED)
                                break
                    continue
                if n.startswith("What changed") and g and d.slide is not None:
                    wc_ = compact_changed(g)   # one short paragraph: the dates, what moved, with every table row and the full text in the notes
                    if wc_ and d.room(text_height(wc_, 12) + 0.3):
                        d.sub(n)
                        d.para(wc_, 12)
                        d.retitle(n)   # the slide now holds two sections, so its title names both
                        d.add_notes([n] + plain_notes(g, True))
                        continue
                    if wc_ and (n, g) != main[-1]:   # no room here: it leads the next slide instead
                        pending_ = [{"t": "para", "text": wc_}]
                        pending_notes_ = [n] + plain_notes(g, True)
                        continue
                d.section(n, h2, g,
                          share=empty or not n.startswith(("The number", "Where it depends", "Where to spend")))
                if carry_notes_:
                    d.retitle("What changed", first=True)
                    d.add_notes(carry_notes_)
                    carry_notes_ = None
            appendix.append((h2, side))
        else:
            if not h2 and lead and lead[0]["t"] == "para" and M.plain(lead[0]["text"]).startswith("Provisional."):
                p_ = tb.text_frame.add_paragraph()   # the provisional line goes on the cover, where every reader sees it
                p_.space_before = Pt(14)
                full_ = M.plain(lead[0]["text"])
                short_ = full_
                m_ = re.match(r"Provisional\. (.*?) \((\$[\d,]*\d)", full_)
                if m_:   # a short cover line; the full breakdown stays in the notes
                    short_ = "Provisional. %s (%s) have a blank or unplaced deal type and are left out of every quota by choice, so every figure that depends on a lane leaves them out. The breakdown is in the speaker notes." % (m_.group(1), m_.group(2))
                runs_into(p_, short_, 14, WHITE)
                d.set_notes([full_])
                d.footer = "Provisional review: see the cover slide"
                lead = lead[1:]
                if not lead and not groups:
                    continue
            rest.append((h2, lead, groups))
    rest.sort(key=lambda t: bool(t[0] and t[0].startswith("Assumptions")))   # the assumptions list goes last, after the appendix
    late = [t for t in rest if t[0] and t[0].startswith("Assumptions")]
    rest = [t for t in rest if t not in late]
    for h2, lead, groups in rest:   # By rep, Also worth knowing
        h2 = h2 or "Notes"
        if not groups:
            d.section(h2 or "Notes", None, lead)
            continue
        d.new_slide(h2, None)
        d.set_notes(plain_notes(lead))
        if lead:
            d.para(headline(lead[0]["text"], 30) if lead[0]["t"] == "para" else "", 14)
        for name, g in groups:
            tbls = [b for b in g if b["t"] == "table"]
            need = 0.5 + sum(table_height(b["head"], b["rows"][:2], col_widths(b), 12) + 0.15 for b in tbls[:1])
            for b in g:   # a list of lines needs room for its first few lines, so a heading is never left alone at the foot of a slide
                if b["t"] == "bullets":
                    need += sum(text_height(headline(it_, 30), 13) for it_ in b["items"][:3])
            if not d.room(need):
                if h2.startswith("By rep"):
                    d.new_slide(h2, None)   # a quota's rows on a slide of their own: the title still says By rep, the sub-heading names the quota
                    d.sub(name)
                else:
                    d.new_slide(name, None)   # titled for what it holds, not "(continued)" of an unrelated heading
            else:
                d.sub(name)
            for b in g:
                if b["t"] == "table":
                    widths, rows = col_widths(b), list(b["rows"])
                    while rows:
                        fit = []
                        for r in rows:
                            if d.y + table_height(b["head"], fit + [r], widths, 12) <= BOT + (0.55 if len(rows) - len(fit) <= 3 else 0):
                                fit.append(r)
                            else:
                                break
                        if not fit:
                            if d.y > TOP + 0.1:
                                d.new_slide(h2 + " (continued)", None)
                                continue
                            fit = rows[:1]
                        d.table(b["head"], fit, b["right"], widths)
                        rows = rows[len(fit):]
                        if rows:
                            d.new_slide(h2 + " (continued)", None)
                elif b["t"] in ("para", "bullets"):
                    if b["t"] == "para":
                        lines_ = [b["text"]]
                    else:   # the findings that change a reading first; every line is kept in the notes in full
                        norm2_ = lambda t_: re.sub(r"[^a-z0-9]", "", t_.lower())
                        lines_ = sorted(b["items"], key=lambda t_: 0 if any(norm2_(k_) in norm2_(M.plain(t_)) for k_ in KEY_FINDINGS) else 1)
                    shown_n = 0
                    lv_ = b.get("levels") if b["t"] == "bullets" else None
                    nested_ = bool(lv_ and any(lv_))
                    if nested_:   # a nested list keeps its order, shows up to 9 lines, and never ends on a heading whose deals went to the notes
                        lines_ = list(b["items"])
                        cut_ = min(len(lines_), 9)
                        while 0 < cut_ < len(lines_) and not lv_[cut_ - 1] and lv_[cut_]:
                            cut_ -= 1
                        keep_ids = set(range(cut_))
                    for idx_, t_ in enumerate(lines_):
                        short_ = headline(t_, 30)
                        if (nested_ and idx_ not in keep_ids) or (not nested_ and shown_n >= (6 if b["t"] == "para" else 5)) or not d.room(text_height(short_, 13)):
                            d.add_notes([M.plain(t_)])   # no room: the notes, in full
                            continue
                        if nested_:
                            d.bullets([("\x01" if lv_[idx_] else "") + short_], 13)
                        else:
                            d.para(short_, 13)
                        shown_n += 1
                        if short_ != M.plain(t_):
                            d.add_notes([M.plain(t_)])   # a shortened line: the full text is in the notes
                    if len(lines_) > shown_n and b["t"] != "para":
                        d.para("%d more %s in the speaker notes." % (len(lines_) - shown_n, "is" if len(lines_) - shown_n == 1 else "are"), 12)
    deferred_ = []   # one-row tables moved off the slides: their rows ride in the notes of the slide that carries the pointer line
    if any(side for _, side in appendix):
        for h2, side in appendix:
            if not side:
                continue
            tabled = [(n, g) for n, g in side if any(b["t"] == "table" for b in g)]
            plain = [(n, g) for n, g in side if not any(b["t"] == "table" for b in g)]
            acap = "Appendix: " + h2
            for n, g in tabled:
                if sum(len(b["rows"]) for b in g if b["t"] == "table") <= 1:   # a one-row table: the speaker notes, not a slide
                    deferred_.extend([n] + plain_notes(g, True))
                    tb_ = next((b for b in g if b["t"] == "table"), None)
                    if tb_ and tb_["rows"] and not n.startswith("Shape"):   # any other one-row table: a line on the slide, the table in the notes
                        plain.append((n, [{"t": "para", "pointer": True, "text": "%s: %s. The full table is in the speaker notes." % (n, one_row_line(tb_))}]))
                    if tb_ and tb_["rows"] and n.startswith("Shape"):
                        r_ = [M.plain(c) for c in tb_["rows"][0]]
                        plain.append((n, [{"t": "para", "pointer": True, "text": "%s: one stage only, %s (%s %s, %s). The full table is in the speaker notes." % (n, r_[0], r_[1], "deal" if r_[1].strip() == "1" else "deals", r_[2]) if len(r_) >= 3 else "%s: see the speaker notes." % n}]))
                    continue
                d.section(n, acap, g, share=True)
            if plain:
                d.notes_slide("Other notes", acap, plain, deferred_)
                deferred_ = []
    if deferred_ and d.slide is not None:
        d.add_notes(deferred_)
    for h2, lead, groups in late:
        d.section(h2, None, lead)
    d.prs.save(out)
    return {"path": out, "slides": d.count}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--review", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    text = open(a.review, encoding="utf-8").read()
    if "Not safe to present yet" in text:
        print("The review says it is not safe to present yet (a deal-type question is open). No deck written.", file=sys.stderr)
        return 3
    print(json.dumps(build(text, a.out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
