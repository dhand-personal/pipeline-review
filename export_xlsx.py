#!/usr/bin/env python3
"""Write the pipeline review as an Excel workbook, so the numbers can be changed and re-used.

  export_xlsx.py --normalized normalized.json --quota quota.json --asof 2026-11-03 --mode manager \
      [--owner "Rep Name"] [--movement movement.json] [--criteria criteria.json] [--lookahead] \
      [--snapshots ./pipeline-review-snapshots] --out pipeline-review.xlsx

The workbook runs the same analysis as render.py and then writes it with formulas, not pasted totals:
  Summary       the takeaway per quota and every warning, as text
  Range         per quota: closed so far, floor, expected, upside, maximum, gap and coverage, all formulas
  Win rates     win rates and targets in yellow cells. Change one and Range and Deals recalculate
  Deals         one row per deal with its place in the period, forecast tier and why it is on the list
  Look ahead    the window after the period, when asked for
  By rep        manager mode only, formulas over the Deals tab
  History       one row per saved snapshot, when a snapshot folder is given

Floor, expected and upside follow the same rules as the chat review. Where the chat review withholds a
figure (too little history, forecast category not filled in), the workbook shows n/a until a win rate is typed.
"""
import argparse
import json
import os
import sys
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze as A  # noqa: E402
import history as H  # noqa: E402
import render as R  # noqa: E402
import snapshot as S  # noqa: E402

USD = '"$"#,##0'
PCT = "0.0%"
HEAD = PatternFill("solid", fgColor="1F3A5F")
INPUT = PatternFill("solid", fgColor="FFF2CC")
BAND = PatternFill("solid", fgColor="EEF2F7")
WHITE_BOLD = Font(bold=True, color="FFFFFF")
BOLD = Font(bold=True)
GREY = Font(italic=True, color="555555")

DEAL_COLS = ["Quota", "Deal", "Owner", "Account", "Type", "Stage", "Amount", "Close date", "Status",
             "Period position", "Forecast", "Forecast tier", "Last activity", "Days idle", "Next step",
             "Discussion", "Why it is on the list", "Look-ahead window", "Above largest win", "Expected value",
             "CRM probability", "CRM weighted", "Stage win rate", "At stage rate"]
COL = {name: get_column_letter(i + 1) for i, name in enumerate(DEAL_COLS)}


def hdr(ws, row, values, widths=None):
    for i, v in enumerate(values, start=1):
        c = ws.cell(row=row, column=i, value=v)
        c.fill, c.font = HEAD, WHITE_BOLD
        c.alignment = Alignment(wrap_text=True, vertical="center")
    if widths:
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w


def tier(deal, cfg):
    fc = deal.get("forecast_category")
    if not fc:
        return "Not set"
    if fc in cfg["forecast"]["commit_labels"]:
        return "Commit"
    if fc in cfg["forecast"]["upside_labels"]:
        return "Best Case"
    return "Other"


def position(deal, per, asof):
    if deal["status"] == "won":
        return "Won in period"
    cd = deal.get("close_date")
    if not cd:
        return "No close date"
    if cd < asof:
        return "Past due"
    if cd <= per["end"]:
        return "In period"
    return "After period"


def quota_deals(norm, q, asof, owner):
    per, inc = q["period"], q["includes"]
    out = []
    for d in norm["deals"]:
        if owner and d.get("owner") != owner:
            continue
        if q.get("owner") and d.get("owner") != q["owner"]:
            continue
        if d.get("category") not in inc:
            continue
        if d["status"] == "open":
            out.append(d)
        elif d["status"] == "won" and d.get("closed_date") and per["start"] <= d["closed_date"] <= per["end"]:
            out.append(d)
    return out


def build(norm, qdoc, asof, owner, movement, cfg, criteria, with_lookahead, snap_dir, assumptions=None):
    R.MODE = "rep" if owner else "manager"   # set first: the Range and Win rates wording below depends on it
    res = A.analyze(norm, qdoc, asof, owner, movement, cfg, criteria, with_lookahead, snap_dir if snap_dir and os.path.isdir(snap_dir) else None)
    wb = Workbook()
    ws_sum, ws_rng, ws_as, ws_deals = wb.active, wb.create_sheet("Range"), wb.create_sheet("Win rates"), wb.create_sheet("Deals")
    ws_sum.title = "Summary"

    # ---- Deals -----------------------------------------------------------------------------------------
    hdr(ws_deals, 1, DEAL_COLS, [30, 44, 20, 26, 11, 22, 13, 12, 9, 14, 14, 12, 12, 9, 34, 12, 54, 12, 14, 14, 13, 13, 13, 13])
    rows = []
    _pv = [float(d["probability"]) for d in norm["deals"] if d.get("probability") not in (None, "")
           and str(d["probability"]).replace(".", "", 1).isdigit()]
    scale_ = 100.0 if _pv and max(_pv) > 1 else 1.0

    def crm_prob(d, scale):
        try:
            return float(d.get("probability")) / scale
        except (TypeError, ValueError):
            return None
    seen_ = {}   # how many quotas each deal sits in, for the note on the Deals tab
    for n in res["quotas"]:
        q = n["quota"]
        disc = {x["deal_id"]: ("Discuss", "; ".join(x.get("reasons") or [])) for x in n["airtime"]["discuss"]} if n.get("airtime") else {}
        for x in (n.get("airtime") or {}).get("confirm", []):
            disc.setdefault(x["deal_id"], ("Confirm", "; ".join(x.get("reasons") or [])))
        la_win = (n.get("lookahead") or {}).get("window")
        for d in quota_deals(norm, q, asof, owner):
            seen_[d["deal_id"]] = seen_.get(d["deal_id"], 0) + 1
            pos = position(d, q["period"], asof)
            in_la = bool(la_win and d["status"] == "open" and d.get("close_date")
                         and la_win["start"] <= d["close_date"] <= la_win["end"])
            tag, why = disc.get(d["deal_id"], ("", ""))
            sd_ = n.get("single_deal")
            if sd_ and sd_.get("name") == d["name"] and pos == "In period" and "of the Expected" not in why:
                why = (why + "; " if why else "") + "carries %d%% of the Expected from open deals" % round(sd_["share_of_expected_open"] * 100)
            bw = (n.get("oversized") or {}).get("biggest_won")
            big = "Yes" if (bw and pos == "In period" and (d.get("amount") or 0) > bw) else ""
            rows.append([q["label"] or q["id"], d["name"], d.get("owner") or "(no owner)", d.get("account"), d["category"],
                         d.get("stage"), d.get("amount"),
                         date.fromisoformat(d["close_date"]) if d.get("close_date") else None, d["status"], pos,
                         d.get("forecast_category"), tier(d, cfg),
                         date.fromisoformat(d["last_activity_date"]) if d.get("last_activity_date") else None,
                         None, d.get("next_step"), tag, why, "Yes" if in_la else "", big, None,
                         crm_prob(d, scale_), None, ((n.get("stage_rates") or {}).get("stages", {}).get(d.get("stage")) or {}).get("rate_dollars"), None])
    last = max(len(rows) + 1, 2)
    for r, vals in enumerate(rows, start=2):
        for c, v in enumerate(vals, start=1):
            ws_deals.cell(row=r, column=c, value=v)
        ws_deals["%s%d" % (COL["Amount"], r)].number_format = USD
        for k in ("Close date", "Last activity"):
            ws_deals["%s%d" % (COL[k], r)].number_format = "yyyy-mm-dd"
        ws_deals["%s%d" % (COL["Days idle"], r)] = '=IF(%s%d="","",Summary!$B$3-%s%d)' % (COL["Last activity"], r, COL["Last activity"], r)
        ws_deals["%s%d" % (COL["Expected value"], r)] = (
            '=IF(OR(%(pp)s%(r)d="In period",%(la)s%(r)d="Yes"),IF(COUNTIFS(\'Win rates\'!$A:$A,%(q)s%(r)d,\'Win rates\'!$B:$B,%(t)s%(r)d,'
            '\'Win rates\'!$C:$C,">=0")=0,"",IF(%(a)s%(r)d="","",%(a)s%(r)d*SUMIFS(\'Win rates\'!$C:$C,\'Win rates\'!$A:$A,%(q)s%(r)d,\'Win rates\'!$B:$B,%(t)s%(r)d))),"")'
            % {"pp": COL["Period position"], "la": COL["Look-ahead window"], "q": COL["Quota"], "t": COL["Type"],
               "a": COL["Amount"], "r": r})
        ws_deals["%s%d" % (COL["Expected value"], r)].number_format = USD
        ws_deals["%s%d" % (COL["CRM weighted"], r)] = '=IF(AND(%s%d="In period",%s%d<>"",%s%d<>""),%s%d*%s%d,"")' % (
            COL["Period position"], r, COL["CRM probability"], r, COL["Amount"], r, COL["Amount"], r, COL["CRM probability"], r)
        ws_deals["%s%d" % (COL["At stage rate"], r)] = '=IF(AND(%s%d="In period",%s%d<>"",%s%d<>""),%s%d*%s%d,"")' % (
            COL["Period position"], r, COL["Stage win rate"], r, COL["Amount"], r, COL["Amount"], r, COL["Stage win rate"], r)
        for k_ in ("CRM weighted", "At stage rate"):
            ws_deals["%s%d" % (COL[k_], r)].number_format = USD
        for k_ in ("CRM probability", "Stage win rate"):
            ws_deals["%s%d" % (COL[k_], r)].number_format = PCT
    ws_deals.freeze_panes = "C2"
    if owner:   # every row names the same rep, so the column only repeats the name; hidden, not removed, so formulas keep their letters
        ws_deals.column_dimensions[COL["Owner"]].hidden = True
    ws_deals.auto_filter.ref = "A1:%s%d" % (get_column_letter(len(DEAL_COLS)), last)

    def rng(name):
        return "Deals!$%s$2:$%s$%d" % (COL[name], COL[name], last)

    # ---- Assumptions -----------------------------------------------------------------------------------
    hdr(ws_as, 1, ["Quota", "Type", "Win rate (dollars)", "Closed deals behind it", "Where it comes from"], [32, 12, 18, 22, 60])
    ar = 2
    as_row = {}
    for n in res["quotas"]:
        q = n["quota"]
        for c in q["includes"]:
            as_row[(q["label"] or q["id"], c)] = ar
            h = (n.get("history") or {}).get(c) or {}
            ws_as.cell(row=ar, column=1, value=q["label"] or q["id"])
            ws_as.cell(row=ar, column=2, value=c)
            rate = ws_as.cell(row=ar, column=3, value=h.get("rate_dollars"))
            rate.number_format, rate.fill = PCT, INPUT
            ws_as.cell(row=ar, column=4, value=h.get("n"))
            if n.get("no_deals_mapped"):   # nothing in this lane to apply a rate to, so no input cell
                rate.fill = PatternFill(fill_type=None)
                ws_as.cell(row=ar, column=5, value="No deal in this book is mapped to this quota, so there is nothing to measure.")
                ar += 1
                continue
            ws_as.cell(row=ar, column=5, value=("Closed history, %s, past %s days" % (h.get("scope"), h.get("window_days"))
                                                if h.get("rate_dollars") is not None
                                                else (h.get("reason") or "Not enough closed history") + ". Type a win rate to get an Expected figure."))
            ar += 1
    ws_as.cell(row=ar + 1, column=1, value="Yellow cells are inputs. Change one and Range, Look ahead (when present) and the Expected value "
                                          "column on Deals recalculate.").font = GREY

    # ---- Range -----------------------------------------------------------------------------------------
    ws_rng.column_dimensions["A"].width = 44
    ws_rng.column_dimensions["B"].width = 18
    ws_rng.column_dimensions["C"].width = 70
    rr, rng_cells = 1, {}
    for n in res["quotas"]:
        q, g, r_ = n["quota"], n["gap"], n["range"]
        label = q["label"] or q["id"]
        ws_rng.cell(row=rr, column=1, value=label).font = Font(bold=True, size=13)
        ws_rng.cell(row=rr, column=2, value="%s to %s" % (q["period"]["start"], q["period"]["end"])).font = GREY
        rr += 1
        hdr(ws_rng, rr, ["", "Amount", "How it is worked out"])
        rr += 1
        qa = '%s,"%s"' % (rng("Quota"), label.replace('"', '""'))
        cells = {}
        if n.get("no_deals_mapped"):
            ws_rng.cell(row=rr, column=1, value="No deal in this book is mapped to this quota, so there is nothing to measure.").font = GREY
            ws_rng.cell(row=rr + 1, column=1, value="Target")
            tcell = ws_rng.cell(row=rr + 1, column=2, value=g.get("target") or "n/a")
            tcell.number_format = USD
            if g.get("target") and q.get("kind") == "retention_pct" and q.get("base"):
                ws_rng.cell(row=rr + 1, column=3, value="From the quota file (%g%% retention on a %s base)" % (q["target_raw"], "${:,.0f}".format(q["base"])))
            rr += 3
            continue

        def put(key, title, formula, basis, fmt=USD, fill=None):
            nonlocal rr
            ws_rng.cell(row=rr, column=1, value=title)
            c = ws_rng.cell(row=rr, column=2, value=formula)
            c.number_format = fmt
            if fill:
                c.fill = fill
            ws_rng.cell(row=rr, column=3, value=basis).alignment = Alignment(wrap_text=True)
            cells[key] = "B%d" % rr
            rr += 1
        tgt = g.get("target")
        put("target", "Target", tgt if tgt else "n/a", "From the quota file" + (
            " (%g%% retention on a %s base)" % (q["target_raw"], "${:,.0f}".format(q["base"])) if tgt and q.get("kind") == "retention_pct" and q.get("base") else
            ("" if tgt else ". A team quota seen by one rep shows no target here")),
            fill=INPUT if tgt else None)
        ob_ = n["open_book"]

        def cnt(x):
            return "%d deal%s. " % (x["count"], "" if x["count"] == 1 else "s")
        put("closed", "Closed so far", "=SUMIFS(%s,%s,%s,\"Won in period\")" % (rng("Amount"), qa, rng("Period position")), "Won in the period")
        put("open", "Open, dated in the period", "=SUMIFS(%s,%s,%s,\"In period\")" % (rng("Amount"), qa, rng("Period position")),
            cnt(ob_["in_period"]) + "Open deals with a close date from today to the end of the period")
        if r_["floor"] is None:
            put("floor", "Floor", "n/a", "Not shown: the forecast category is not filled in on enough open deals")
            put("upside", "Upside", "n/a", "Not shown: the forecast category is not filled in on enough open deals")
        else:
            put("floor", "Floor", "=%s+SUMIFS(%s,%s,%s,\"In period\",%s,\"Commit\")" % (
                cells["closed"], rng("Amount"), qa, rng("Period position"), rng("Forecast tier")), "Closed plus open deals forecast Commit")
            put("upside", "Upside", "=%s+SUMIFS(%s,%s,%s,\"In period\",%s,\"Best Case\")" % (
                cells["floor"], rng("Amount"), qa, rng("Period position"), rng("Forecast tier")), "Floor plus Best Case")
        put("expected", "Expected",
            '=IF(AND(COUNTIFS(%(q)s,"%(l)s",%(p)s,"In period")>0,COUNTIFS(%(q)s,"%(l)s",%(p)s,"In period",%(e)s,"")=COUNTIFS(%(q)s,"%(l)s",%(p)s,"In period")),"n/a",%(c)s+SUMIFS(%(e)s,%(q)s,"%(l)s",%(p)s,"In period"))' % {
                "q": rng("Quota"), "l": label.replace('"', '""'), "p": rng("Period position"), "e": rng("Expected value"),
                "c": cells["closed"]},
            ("No open deals are dated in the period, so Expected is closed so far" if not ob_["in_period"]["count"] else
             "Closed plus open deals at the win rate on the Win rates tab. n/a until a win rate is there"))
        if r_.get("expected_without_oversized") is not None:
            put("exp_ex", "Expected without oversized deals",
                '=IF(ISNUMBER(%(e)s),%(e)s-SUMIFS(%(v)s,%(q)s,"%(l)s",%(p)s,"In period",%(b)s,"Yes"),"n/a")' % {
                    "e": cells["expected"], "v": rng("Expected value"), "q": rng("Quota"), "l": label.replace('"', '""'),
                    "p": rng("Period position"), "b": rng("Above largest win")},
                "Expected, leaving out open deals larger than the biggest deal %s in the past year ($%s)" % ("the team won" if R.MODE == "rep" else "won", "{:,.0f}".format(n["oversized"]["biggest_won"])))
        if r_.get("expected_by_stage") is not None:
            put("exp_stage", "Expected by stage win rate",
                "=%s+SUMIFS(%s,%s,%s,\"In period\")" % (cells["closed"], rng("At stage rate"), qa, rng("Period position")),
                "Closed plus each open deal at the win rate for its stage, from saved snapshots (Stage win rate column on Deals)")
        if r_.get("crm_weighted") is not None:
            put("crm_w", "CRM-weighted pipeline",
                "=%s+SUMIFS(%s,%s,%s,\"In period\")" % (cells["closed"], rng("CRM weighted"), qa, rng("Period position")),
                "Closed plus each open deal at the probability the source system assigns. A comparison, not evidence")
        sl = n.get("slippage") or {}
        if sl.get("available"):
            put("slip", "Slippage rate (from history)", sl["slip_rate_dollars"],
                "Share of in-period dollars open on %s that have since slipped past the period. Yellow: type a different rate to test it"
                % sl["base_asof"], fmt=PCT, fill=INPUT)
            put("exp_slip", "Expected after slippage",
                '=IF(ISNUMBER(%(e)s),%(c)s+(%(e)s-%(c)s)*(1-%(s)s),"n/a")' % {"e": cells["expected"], "c": cells["closed"], "s": cells["slip"]},
                "Expected, with the open dollars cut by the slippage rate")
        ns_rows = []   # 'not shown' rows go after the figures, not between them
        for key_, label_ in (("slippage", "Slippage adjustment"), ("trend", "Trend"), ("stage_rates", "Win rates by stage")):
            blk = n.get(key_)
            if blk is not None and not blk.get("available"):
                ns_rows.append(("ns_" + key_, label_ + " not shown", "n/a", blk.get("reason", "not enough history")))
        sr_ = n.get("stage_rates")
        if sr_ is not None and sr_.get("available") and r_.get("expected_by_stage") is None and sr_.get("missing_stages"):
            ns_rows.append(("ns_exp_stage", "Expected by stage not shown", "n/a",
                "No usable win rate (needs %d closed deals) for: %s" % (sr_["min_resolved"], ", ".join(sr_["missing_stages"]))))
        ch_ = n.get("commit_history")
        if ch_ is not None and not ch_.get("available") and ch_.get("ever_commit"):
            ns_rows.append(("ns_ch", "Commit landing across snapshots not shown", "n/a", ch_.get("reason", "not enough history")))
        put("max", "Maximum", "=%s+%s" % (cells["closed"], cells["open"]), "Closed plus every open deal dated in the period")
        if tgt:
            put("gap", "Gap to target", "=MAX(%s-%s,0)" % (cells["target"], cells["closed"]), "Target minus closed so far")
            put("att", "Share of target closed", "=%s/%s" % (cells["closed"], cells["target"]), "", fmt=PCT)
            put("evt", "Expected minus target", '=IF(ISNUMBER(%s),%s-%s,"n/a")' % (cells["expected"], cells["expected"], cells["target"]),
                "Negative means short of target")
            put("cov", "Open dollars as a multiple of the gap", '=IF(%s>0,%s/%s,"n/a")' % (cells["gap"], cells["open"], cells["gap"]),
                "Under 1.0 means the open deals could not cover the gap even if all closed", fmt='0.00"x"')
        put("pdn", "Past due deals, count", "=COUNTIFS(%s,%s,\"Past due\")" % (qa, rng("Period position")), "Open, close date already passed. Not counted above",
            fmt="0")
        put("pda", "Past due deals, dollars", "=SUMIFS(%s,%s,%s,\"Past due\")" % (rng("Amount"), qa, rng("Period position")),
            "Oldest close date %s" % ob_["past_due"]["oldest_close_date"] if ob_["past_due"].get("oldest_close_date") else "")
        put("nod", "Open, no close date", "=SUMIFS(%s,%s,%s,\"No close date\")" % (rng("Amount"), qa, rng("Period position")),
            cnt(ob_["no_close_date"]) + "Open deals with no close date. Not counted above")
        unc = n["open_book"]["uncategorized_open_not_in_any_quota"]
        if unc["count"]:
            put("unc", "Open, no deal type (%s)" % ("1 deal" if unc["count"] == 1 else "%d deals" % unc["count"]), unc["amount"],
                "In no quota and not on the Deals tab. Typing them in the source brings them in")
        lo_ = n["open_book"].get("left_out_by_choice") or {}
        if lo_.get("count"):
            put("lo", "Open, deal type left out by choice (%s)" % ("1 deal" if lo_["count"] == 1 else "%d deals" % lo_["count"]), lo_["amount"],
                "Excluded from every quota by choice, because their deal type is blank or not placed in a lane. Not on the Deals tab. "
                "Placing the type in the mapping brings them in")
        put("aft", "Open, dated after the period", "=SUMIFS(%s,%s,%s,\"After period\")" % (rng("Amount"), qa, rng("Period position")),
            cnt(ob_["closes_after_period"]).strip())
        for k_, t_, v_, b_ in ns_rows:
            put(k_, t_, v_, b_)
        rng_cells[label] = cells
        rr += 1
    ws_rng.freeze_panes = "A1"

    # ---- Look ahead ------------------------------------------------------------------------------------
    la_quotas = [n for n in res["quotas"] if n.get("lookahead") is not None and not n.get("no_deals_mapped")]
    if la_quotas:
        ws_la = wb.create_sheet("Look ahead")
        hdr(ws_la, 1, ["Quota", "Window start", "Window end", "Open deals", "Open dollars", "Commit dollars", "Best Case dollars",
                       "Next-period target", "Open as share of target", "Expected at win rate",
                       "Win rate used", "Pipeline needed", "Still to create", "Cycle days (what-if)", "Create by"],
            [32, 13, 13, 11, 15, 15, 17, 18, 20, 20, 15, 17, 17, 18, 13])
        for i, n in enumerate(la_quotas, start=2):
            q, la = n["quota"], n["lookahead"]
            label = (q["label"] or q["id"]).replace('"', '""')
            win = '%s,"%s",%s,"Yes"' % (rng("Quota"), label, rng("Look-ahead window"))
            ws_la.cell(row=i, column=1, value=q["label"] or q["id"])
            ws_la.cell(row=i, column=2, value=date.fromisoformat(la["window"]["start"])).number_format = "yyyy-mm-dd"
            ws_la.cell(row=i, column=3, value=date.fromisoformat(la["window"]["end"])).number_format = "yyyy-mm-dd"
            ws_la.cell(row=i, column=4, value="=COUNTIFS(%s)" % win)
            ws_la.cell(row=i, column=5, value="=SUMIFS(%s,%s)" % (rng("Amount"), win)).number_format = USD
            ws_la.cell(row=i, column=6, value='=SUMIFS(%s,%s,%s,"Commit")' % (rng("Amount"), win, rng("Forecast tier"))).number_format = USD
            ws_la.cell(row=i, column=7, value='=SUMIFS(%s,%s,%s,"Best Case")' % (rng("Amount"), win, rng("Forecast tier"))).number_format = USD
            t = ws_la.cell(row=i, column=8, value=la.get("target"))
            t.number_format, t.fill = USD, INPUT
            ws_la.cell(row=i, column=9, value='=IF(ISNUMBER(H%d),E%d/H%d,"n/a")' % (i, i, i)).number_format = PCT
            ws_la.cell(row=i, column=10, value='=IF(D%d=0,"n/a",IF(COUNTIFS(%s,%s,"")>0,"n/a",SUMIFS(%s,%s)))' % (
                i, win, rng("Expected value"), rng("Expected value"), win)).number_format = USD
            cn = la.get("creation_need") or {}
            ar_ = as_row.get((q["label"] or q["id"], q["includes"][0])) if len(q["includes"]) == 1 else None
            if ar_:   # one lane: the rate follows the Win rates tab, so changing it there changes the pipeline needed
                w = ws_la.cell(row=i, column=11, value='=IF(ISNUMBER(\'Win rates\'!$C$%d),\'Win rates\'!$C$%d,"n/a")' % (ar_, ar_))
                w.number_format = PCT
            else:
                w = ws_la.cell(row=i, column=11, value=cn.get("rate"))
                w.number_format, w.fill = PCT, INPUT
            ws_la.cell(row=i, column=12, value='=IF(AND(ISNUMBER(H%d),ISNUMBER(K%d)),H%d/K%d,"n/a")' % (i, i, i, i)).number_format = USD
            ws_la.cell(row=i, column=13, value='=IF(ISNUMBER(L%d),MAX(0,L%d-E%d),"n/a")' % (i, i, i)).number_format = USD
            cd = ws_la.cell(row=i, column=14, value=cn.get("median_cycle_days"))
            cd.fill = INPUT
            ws_la.cell(row=i, column=15, value='=IF(ISNUMBER(N%d),C%d-N%d,"n/a")' % (i, i, i)).number_format = "yyyy-mm-dd"
        ws_la.cell(row=len(la_quotas) + 4, column=1, value="Win rate used is the closed-history dollar win rate. For a quota with one lane it follows the Win rates tab, so change it there; for a quota that mixes lanes it is a yellow input here. Still to create is "
                   "the pipeline needed at that rate less the open dollars already in the window. Cycle days starts at the median days a won deal took from created to closed; change it to see the create-by date for a faster or slower deal.").font = GREY
        ws_la.cell(row=len(la_quotas) + 3, column=1, value="Next-period target is optional. Type one in the yellow cell to see coverage.").font = GREY
        rr_ = len(la_quotas) + 6
        for n in la_quotas:   # a figure that shows n/a above says why here, in the review's words
            cn_ = (n["lookahead"] or {}).get("creation_need") or {}
            if cn_.get("status") == "no_rate" or cn_.get("timing_reason"):
                why_ = cn_["reason"] if cn_.get("status") == "no_rate" else "Create by is not shown: %s" % cn_["timing_reason"]
                ws_la.cell(row=rr_, column=1, value="%s: %s" % (n["quota"]["label"] or n["quota"]["id"], why_)).font = GREY
                rr_ += 1

    # ---- By rep (manager mode) -------------------------------------------------------------------------
    if owner is None:
        ws_rep = wb.create_sheet("By rep")
        ws_rep.column_dimensions["A"].width = 28
        r0 = 1
        ws_rep.cell(row=r0, column=1, value="A coverage view, not a performance ranking.").font = GREY
        r0 += 2
        for n in res["quotas"]:
            q = n["quota"]
            label = q["label"] or q["id"]
            hdr(ws_rep, r0, [label, "Closed", "Open in period", "Commit in period", "Past due deals", "Past due dollars"],
                [28, 14, 16, 18, 15, 17])
            r0 += 1
            st_, en_ = q["period"]["start"], q["period"]["end"]

            def counts(d):   # same rule as the review's By rep: closed in the period, open in the period, or past due
                if d["status"] == "won":
                    return bool(d.get("closed_date")) and st_ <= d["closed_date"] <= min(asof, en_)
                return d["status"] == "open" and bool(d.get("close_date")) and (d["close_date"] < asof or asof <= d["close_date"] <= en_)
            qd_ = [d for d in quota_deals(norm, q, asof, None) if counts(d)]
            def key_(o_):   # the review's order: open dollars in the period, then past due dollars
                mine = [d for d in qd_ if (d.get("owner") or "(no owner)") == o_ and d["status"] == "open"]
                return (-sum(d.get("amount") or 0 for d in mine if d["close_date"] >= asof),
                        -sum(d.get("amount") or 0 for d in mine if d["close_date"] < asof), o_)
            reps = sorted({(d.get("owner") or "(no owner)") for d in qd_}, key=key_)
            if not reps:
                ws_rep.cell(row=r0, column=1, value="No rep has a deal in this quota.").font = GREY
                r0 += 2
                continue
            for rep in reps:
                base = '%s,"%s",%s,"%s"' % (rng("Quota"), label.replace('"', '""'), rng("Owner"), rep.replace('"', '""'))
                ws_rep.cell(row=r0, column=1, value=rep)
                ws_rep.cell(row=r0, column=2, value='=SUMIFS(%s,%s,%s,"Won in period")' % (rng("Amount"), base, rng("Period position"))).number_format = USD
                ws_rep.cell(row=r0, column=3, value='=SUMIFS(%s,%s,%s,"In period")' % (rng("Amount"), base, rng("Period position"))).number_format = USD
                ws_rep.cell(row=r0, column=4, value='=SUMIFS(%s,%s,%s,"In period",%s,"Commit")' % (
                    rng("Amount"), base, rng("Period position"), rng("Forecast tier"))).number_format = USD
                ws_rep.cell(row=r0, column=5, value='=COUNTIFS(%s,%s,"Past due")' % (base, rng("Period position")))
                ws_rep.cell(row=r0, column=6, value='=SUMIFS(%s,%s,%s,"Past due")' % (rng("Amount"), base, rng("Period position"))).number_format = USD
                if rep == "(no owner)":   # same as the review: a deal with no owner has no closed or Commit figure to show
                    ws_rep.cell(row=r0, column=2, value="n/a")
                    ws_rep.cell(row=r0, column=4, value="n/a")
                r0 += 1
            r0 += 1

    # ---- History ---------------------------------------------------------------------------------------
    if snap_dir and os.path.isdir(snap_dir):
        dates = S.list_snaps(snap_dir)
        ws_h = wb.create_sheet("History")
        hdr(ws_h, 1, ["Snapshot date", "Quota", "Closed so far", "Floor", "Expected", "Upside", "Open in period",
                      "Past due deals"], [14, 32, 15, 15, 15, 15, 17, 15])
        hr = 2
        cur_hash_ = (norm.get("meta") or {}).get("mapping_hash")
        for dt, snap_deals in H.load_all(snap_dir, asof, norm["deals"], cur_hash_):   # same lane reading as the review's Trend table
            sres = A.analyze({"deals": list(snap_deals.values()), "meta": norm.get("meta")}, qdoc, dt, owner, None, cfg)
            for n in sres["quotas"]:
                if n.get("no_deals_mapped"):   # the review says there is nothing to measure for this quota, so no row of zeros here
                    continue
                q, r_, ob = n["quota"], n["range"], n["open_book"]
                vals = [date.fromisoformat(dt), q["label"] or q["id"], r_["closed_so_far"], r_["floor"], r_["expected"],
                        r_["upside"], ob["in_period"]["amount"], ob["past_due"]["count"]]
                for c, v in enumerate(vals, start=1):
                    cell = ws_h.cell(row=hr, column=c, value=("n/a" if v is None else v))
                    if c == 1:
                        cell.number_format = "yyyy-mm-dd"
                    elif c in (3, 4, 5, 6, 7):
                        cell.number_format = USD
                hr += 1
        hr += 1
        for n in res["quotas"]:
            tk = n.get("track_record")
            if tk is None or n["open_book"]["in_period"]["count"] == 0:   # a quota with nothing open in the period collapses in the review, so it does here
                continue
            ws_h.cell(row=hr, column=1, value="Forecast track record: %s" % (n["quota"]["label"] or n["quota"]["id"])).font = BOLD
            hr += 1
            if not tk["available"]:
                ws_h.cell(row=hr, column=1, value="Not shown: %s" % tk["reason"]).font = GREY
                hr += 2
                continue
            for c_, h_ in enumerate(["Period", "Snapshot", "Floor", "Expected", "Upside", "Closed", "Closed vs Expected"], start=1):
                ws_h.cell(row=hr, column=c_, value=h_).font = BOLD
            hr += 1
            for x in tk["rows"]:
                vals = ["%s to %s" % (x["period"]["start"], x["period"]["end"]), x["snapshot"], x["floor"], x["expected"], x["upside"],
                        x["actual"], x["expected_miss_pct"]]
                for c_, v in enumerate(vals, start=1):
                    cell = ws_h.cell(row=hr, column=c_, value=("n/a" if v is None else v))
                    if c_ in (3, 4, 5, 6):
                        cell.number_format = USD
                    if c_ == 7 and v is not None:
                        cell.number_format = "0%"
                hr += 1
            for x in tk["rows"]:
                if x.get("nothing_open"):
                    ws_h.cell(row=hr, column=1, value="No deal in a lane was open on the snapshot for %s to %s, so Expected equals what had closed and the row tests nothing. Deals left out of the lanes under today's mapping are not counted." % (x["period"]["start"], x["period"]["end"])).font = GREY
                    hr += 1
            hr += 1
        if len(dates) < cfg.get('trend', {}).get('min_snapshots', 3):
            ws_h.cell(row=hr + 1, column=1, value="Trend needs %d or more saved snapshots; this folder has %d." % (cfg.get("trend", {}).get("min_snapshots", 3), len(dates))).font = GREY
        if any(isinstance(n_.get("range", {}).get("expected"), (int, float)) and isinstance(n_.get("range", {}).get("upside"), (int, float))
               and n_["range"]["expected"] > n_["range"]["upside"] for n_ in res["quotas"]):
            ws_h.cell(row=hr + 2, column=1, value="Expected can exceed Upside: Expected counts open deals with no forecast category at the win rate, "
                                                  "while Upside counts only Commit and Best Case.").font = GREY
        ws_h.cell(row=hr + 3, column=1, value="Each History row is rebuilt from that day's saved snapshot, with deal types read under today's mapping, as in the review's Trend table. A snapshot keeps one record per deal id, so a "
                                              "duplicate id in the source is counted once here and may differ from Range.").font = GREY
        ws_h.freeze_panes = "A2"

    # ---- Summary ---------------------------------------------------------------------------------------
    ws_sum.column_dimensions["A"].width = 44
    ws_sum.column_dimensions["B"].width = 110
    ws_sum["A1"] = "Pipeline review"
    ws_sum["A1"].font = Font(bold=True, size=15)
    ws_sum["A2"] = "Scope"
    ws_sum["B2"] = ("%s" % owner) if owner else "Team roll-up"
    ws_sum["A3"] = "As of"
    ws_sum["B3"] = date.fromisoformat(asof)
    ws_sum["B3"].number_format = "yyyy-mm-dd"
    ws_sum["B3"].alignment = Alignment(horizontal="left")
    prov = R.provisional_note(res)
    if prov:
        ws_sum["A4"] = "Provisional"
        ws_sum["A4"].font = BOLD
        ws_sum["B4"] = prov.replace("**", "")
        ws_sum["B4"].alignment = Alignment(wrap_text=True, vertical="top")
    r = 5
    for n in res["quotas"]:
        q = n["quota"]
        ws_sum.cell(row=r, column=1, value=q["label"] or q["id"]).font = BOLD
        c = ws_sum.cell(row=r, column=2, value=("No deal in this book is mapped to %s, so there is nothing to measure for this quota."
                                               % "/".join(q["includes"])) if n.get("no_deals_mapped") else R.takeaway(n))
        c.alignment = Alignment(wrap_text=True, vertical="top")
        r += 1
        cells = rng_cells.get(q["label"] or q["id"], {})
        if cells:
            ws_sum.cell(row=r, column=1, value="Closed / Expected / Target")
            ws_sum.cell(row=r, column=2,
                        value='=TEXT(Range!%s,"$#,##0")&" closed   |   expected "&IF(ISNUMBER(Range!%s),TEXT(Range!%s,"$#,##0"),"n/a")&"   |   target "&IF(ISNUMBER(Range!%s),TEXT(Range!%s,"$#,##0"),"n/a")' % (
                            cells["closed"], cells["expected"], cells["expected"], cells["target"], cells["target"]))
            r += 1
        cl = [x for x in R.chance_lines(n) if x and not x.startswith("**")]
        if cl:
            ws_sum.cell(row=r, column=1, value="Chance of making the number")
            ws_sum.cell(row=r, column=2, value=" ".join(cl)).alignment = Alignment(wrap_text=True, vertical="top")
            r += 1
        if R.defaulted_note(n):
            ws_sum.cell(row=r, column=1, value="Note")
            ws_sum.cell(row=r, column=2, value=R.defaulted_note(n)).alignment = Alignment(wrap_text=True, vertical="top")
            r += 1
        for w in [w for w in n["warnings"] if not w.startswith("STOP AND ASK")
                  and not (n.get("book_flag") and w.startswith("Book-level finding"))]:   # same filter as the review
            ws_sum.cell(row=r, column=1, value="Note")
            c = ws_sum.cell(row=r, column=2, value="\u2022 " + w)
            c.alignment = Alignment(wrap_text=True, vertical="top")
            r += 1
        r += 1
    if res["warnings"]:
        ws_sum.cell(row=r, column=1, value="Also worth knowing").font = BOLD
        r += 1
        for w in res["warnings"]:
            c = ws_sum.cell(row=r, column=2, value="\u2022 " + w)
            c.alignment = Alignment(wrap_text=True, vertical="top")
            r += 1
    r += 1
    ws_sum.cell(row=r, column=1, value="How to use this").font = BOLD
    ws_sum.cell(row=r, column=2, value="Yellow cells on Win rates and Range are inputs (and Look ahead when that tab is present). " + ("The Range tab (and the By rep tab) and " if owner is None else "The Range tab and ") + ""
                                       "the Expected value column of Deals are formulas and recalculate. A blank Expected value on Deals means the deal's lane has no win rate (see Win rates) or the deal has no amount; blank is not zero. The takeaway text above is fixed at export time and does not change when you edit an input. The Deals tab is a flat table, "
                                       "so filters and pivots work. It holds open deals plus deals won inside the period (Stage shows Closed Won); open deals left out of every quota (their Type is blank or not placed) are not on it, and the Range tab says how many. " + ("%d deals count toward more than one quota and appear once for each (see the Quota column), so filter to one quota before you total. " % sum(1 for v_ in seen_.values() if v_ > 1) if any(v_ > 1 for v_ in seen_.values()) else "") + "Floor, expected and upside follow the same rules as the chat review.").alignment = Alignment(wrap_text=True, vertical="top")
    if assumptions:   # the one-shot defaults, listed last so the workbook carries what the run assumed
        r += 2
        ws_sum.cell(row=r, column=1, value="Assumptions I made").font = BOLD
        for line in R.rank_assumptions([x.strip() for x in assumptions.splitlines()
                                        if x.strip() and not x.strip().strip("*#: ").lower().startswith("assumptions i made")]):
            r += 1
            c = ws_sum.cell(row=r, column=2, value="\u2022 " + line.lstrip("-* ").strip())
            c.alignment = Alignment(wrap_text=True, vertical="top")
    for row_ in ws_sum.iter_rows(min_col=1, max_col=1):
        for c_ in row_:
            if c_.value is not None:
                c_.alignment = Alignment(vertical="top", wrap_text=True)
    return wb, res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--normalized", required=True)
    ap.add_argument("--quota", required=True)
    ap.add_argument("--asof", required=True)
    ap.add_argument("--mode", choices=["rep", "manager"], required=True)
    ap.add_argument("--owner")
    ap.add_argument("--movement")
    ap.add_argument("--criteria")
    ap.add_argument("--lookahead", action="store_true")
    ap.add_argument("--offer-criteria", action="store_true", help="accepted so the flags match render.py; the workbook has no offer line")
    ap.add_argument("--snapshots")
    ap.add_argument("--assumptions", help="text file of the assumptions made; added to the bottom of Summary")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.mode == "rep" and not a.owner:
        print("rep mode needs --owner", file=sys.stderr)
        return 2
    norm = json.load(open(a.normalized, encoding="utf-8"))
    qdoc = json.load(open(a.quota, encoding="utf-8"))
    mv = json.load(open(a.movement, encoding="utf-8")) if a.movement else None
    crit = json.load(open(a.criteria, encoding="utf-8")) if a.criteria else None
    cfg = A.cfg_load()
    owner = a.owner if a.mode == "rep" else None
    pre = A.analyze(norm, qdoc, a.asof, owner, mv, cfg, crit, a.lookahead)
    if R.has_stop(pre["quotas"]):
        print("A deal-type question is still open, so no workbook was written. Answer it first (see the review page).",
              file=sys.stderr)
        return 3
    asm = open(a.assumptions, encoding="utf-8").read() if a.assumptions else None
    wb, res = build(norm, qdoc, a.asof, owner, mv, cfg, crit, a.lookahead, a.snapshots, asm)
    for ws_ in wb.worksheets:   # print each sheet one page wide, landscape
        ws_.page_setup.orientation = "landscape"
        ws_.page_setup.fitToWidth, ws_.page_setup.fitToHeight = 1, 0
        ws_.sheet_properties.pageSetUpPr.fitToPage = True
    wb.save(a.out)
    print(json.dumps({"path": a.out, "sheets": wb.sheetnames, "quotas": len(res["quotas"])}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
