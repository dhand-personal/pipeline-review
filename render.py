#!/usr/bin/env python3
"""Render the pipeline review as markdown for chat (and as the source for a Word brief).

  render.py --normalized n.json --quota quota.json --asof 2026-11-03 --mode rep --owner "Rep Name" [--movement m.json]
  render.py --normalized n.json --quota quota.json --asof 2026-11-03 --mode manager [--movement m.json]

It writes sentences only from fields in the analysis. It never adds a judgment the numbers do not carry.
Layout and wording rules are in references/output-templates.md.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze as A  # noqa: E402


def usd(x):
    if x is None:
        return "n/a"
    return ("-" if x < 0 and round(x) != 0 else "") + "${:,.0f}".format(abs(x))


def pct(x):
    return "n/a" if x is None else "%d%%" % int(100 * x + 0.5 + 1e-9)   # half up, from the unrounded ratio


def plural(n, one, many=None):
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


def includes0(n):
    inc = n["quota"]["includes"]
    return inc[0] if inc else None


def team_tag(n, cat):
    """In a rep's own view, say when the win rate is the team's because the rep has too little history of their own."""
    h = (n.get("history") or {}).get(cat) or {}
    return ", the team's history" if n.get("rep") and h.get("scope") == "team" else ""


def _takeaway(n):
    """One or two sentences. The first thing a reader sees, so it carries the finding and not the setup."""
    stop = [w for w in n["warnings"] if w.startswith("STOP AND ASK")]
    if stop:
        return "Not safe to present yet. " + stop[0].replace("STOP AND ASK: ", "")
    r, g, ob = n["range"], n["gap"], n["open_book"]
    if not g.get("target"):
        why = ("This is a team quota, so no gap is computed for one rep." if g.get("basis")
               else "No target is on file, so there is no gap to report.")
        return ("Closed so far is %s. The range runs from %s to a ceiling of %s. %s"
                % (usd(r["closed_so_far"]), usd(r["floor"]) if r["floor"] is not None else "an unmeasured floor",
                   usd(r["maximum"]), why))
    w = g.get("what_has_to_be_true") or {}
    qn = n["quota"]
    if qn.get("kind") == "retention_pct" and qn.get("base"):
        first = ("Renewed %s of the %s needed for %s%% retention on a %s base (%s of target) with %s of the period gone." % (
            usd(r["closed_so_far"]), usd(g["target"]), "%g" % qn["target_raw"], usd(qn["base"]),
            "%.0f%%" % g["attainment_pct"], "%d%%" % round(n["period_status"]["pct_elapsed"])))
    else:
        first = "Closed %s of %s (%s) with %s of the period gone." % (
            usd(r["closed_so_far"]), usd(g["target"]), "%.0f%%" % g["attainment_pct"], "%d%%" % round(n["period_status"]["pct_elapsed"]))
    if any(w.startswith("The retention base") for w in n["warnings"]):
        first += " The retention base looks out of line with the renewal dollars in this data, so treat that percentage with care (see Data findings)."
    if g["met"]:
        return first + " The target is met."
    if w.get("note"):
        return first + " " + w["note"]
    need = w.get("win_rate_needed_on_open")
    hist = w.get("historical_win_rate_dollars")
    second = "To hit the target, %s of the %s open and dated in the period has to close" % (
        pct(need), usd(ob["in_period"]["amount"]))
    if hist is not None:
        second += ". Closed history says %s of dollars win (%s closed deals%s)." % (pct(hist), w.get("historical_n"), team_tag(n, includes0(n)))
    else:
        inc = n["quota"]["includes"]
        have = [c for c in inc if (n["history"].get(c) or {}).get("rate_dollars") is not None]
        lack = [c for c in inc if c not in have]
        if have and lack:
            c0 = have[0]
            second += (". Closed history says %s of %s dollars win (%s closed deals%s)."
                       % (pct(n["history"][c0]["rate_dollars"]), c0, n["history"][c0]["n"], team_tag(n, c0)))
        else:
            second += ". There is not enough closed history to say how likely that is."
    return first + " " + second


def takeaway(n):
    out = _takeaway(n)
    sd = n.get("single_deal")
    if sd and not out.startswith("Not safe to present"):
        if n["open_book"]["in_period"]["count"] == 1:
            out += " Expected rests on one deal, %s, which is %s of open dollars." % (sd["name"], usd(sd["amount"]))
        else:
            out += (" One deal, %s (%s), carries %s of the Expected dollars that come from open deals; without it Expected is %s."
                    % (sd["name"], usd(sd["amount"]), pct(sd["share_of_expected_open"]), usd(sd["expected_without"])))
        tgt = (n.get("gap") or {}).get("target")
        mx_wo = n["range"]["maximum"] - (sd["amount"] or 0)
        reach_note = bool(((n.get("gap") or {}).get("what_has_to_be_true") or {}).get("note"))
        if tgt and not (n["gap"].get("met")) and mx_wo < tgt and not reach_note and n["open_book"]["in_period"]["count"] > 1:
            out += (" Closing every other open deal dated in the period reaches only %s of the %s target."
                    % (usd(mx_wo), usd(tgt)))
    lo = n["range"].get("expected_leaves_out")
    if lo and not out.startswith("Not safe to present"):
        det = {x["category"]: x for x in (n["range"].get("expected_leaves_out_detail") or [])}
        parts = []
        for c in lo:
            x = det.get(c) or {}
            sc_ = {"owner": own(n), "team": "team"}.get((n.get("history", {}).get(c) or {}).get("scope"), "")
            parts.append("%s (%s closed %s%s, %s needed)" % (c, x.get("n", 0), "deal" if x.get("n", 0) == 1 else "deals", " in %s history" % sc_ if sc_ else "", x.get("need", "more"))
                         if x.get("need") else c)
        out += " Expected leaves out %s for lack of closed history, so it covers only part of this quota." % " and ".join(parts)
    return out


def range_table(n):
    r = n["range"]
    rows = [("Closed so far", r["closed_so_far"], "Won in the period"),
            ("Floor", r["floor"], "Closed plus open deals forecast Commit"),
            ("Expected", r["expected"], "Closed plus open deals at the closed-history win rate" + (
                ", leaving out %s (no usable history)" % " and ".join(r["expected_leaves_out"]) if r.get("expected_leaves_out") else "")),
            ("Upside", r["upside"], "Floor plus Best Case"),
            ("Maximum", r["maximum"], "Closed plus every open in-period deal")]
    if not n["open_book"]["in_period"]["count"]:
        same = "Equals closed so far: no open deals are dated in the period"
        rows[1], rows[2], rows[3] = ("Floor", r["floor"], same), ("Expected", r["expected"], same), ("Upside", r["upside"], same)
    if n["open_book"]["in_period"]["count"]:
        if r["floor"] is not None and r["floor"] == r["closed_so_far"]:
            rows[1] = ("Floor", r["floor"], "No open deal is forecast Commit, so this equals closed so far")
        if r["upside"] is not None and r["upside"] == r["floor"]:
            rows[3] = ("Upside", r["upside"], "No open deal is forecast Best Case, so this equals the floor")
    if r.get("expected_without_oversized") is not None:
        ov = n["oversized"]
        names = "; ".join("%s (%s)" % (d["name"], usd(d["amount"])) for d in ov["deals"][:3])
        rows.insert(3, ("Expected without oversized deals", r["expected_without_oversized"],
                        "Expected, leaving out %s larger than the biggest deal %s in the past year (%s): %s"
                        % (plural(ov["count"], "open deal"), "the team won" if MODE == "rep" else "won", usd(ov["biggest_won"]), names)))
    sl = n.get("slippage") or {}
    if r.get("expected_after_slippage") is not None:
        at = 4 if r.get("expected_without_oversized") is not None else 3
        rows.insert(at, ("Expected after slippage", r["expected_after_slippage"],
                         "Expected, with the open dollars cut by %s. That is the share of in-period dollars open on %s that have "
                         "since slipped past the period (%d of %d deals that landed, were lost or slipped)"
                         % (pct(sl["slip_rate_dollars"]), sl["base_asof"],
                            sl["counts"]["slipped"], sl["resolved"])))
    ins = next(i for i, row in enumerate(rows) if row[0] == "Upside")
    if r.get("expected_by_stage") is not None:
        rows.insert(ins, ("Expected by stage win rate", r["expected_by_stage"],
                          "Closed plus each open deal at the win rate for its stage, from saved snapshots (see below)"))
        ins += 1
    if r.get("crm_weighted") is not None:
        rows.insert(ins, ("CRM-weighted pipeline", r["crm_weighted"],
                          "Closed plus each open deal at the probability the source system assigns to its stage. A comparison, not evidence"))
    out = ["| | Amount | Basis |", "|---|---:|---|"]
    for a, b, c in rows:
        out.append("| %s | %s | %s |" % (a, usd(b), c if b is not None else "Not enough data, see Data findings"))
    if r["expected"] is not None and r["upside"] is not None and r["expected"] > r["upside"]:
        out += ["", "Expected is above Upside because Expected also counts open deals with no Commit or Best Case call at the "
                    "win rate, while Upside counts only Commit and Best Case."]
    used = r.get("expected_categories")
    h = [(c, v) for c, v in n["history"].items() if v.get("rate_dollars") is not None and (used is None or c in used)]
    if h:
        out.append("")
        lane = {"new": "new-business", "expansion": "expansion", "renewal": "renewal"}
        out.append(" ".join(
            "Expected assumes %s of open %s dollars close. That is the share of dollars won across the %d closed %s deals in the past %s, %d of them won (%s history%s)." % (
                pct(v["rate_dollars"]), lane.get(c, c), v["n"], lane.get(c, c),
                "year" if v.get("window_days") == 365 else "%s days" % v.get("window_days"), v.get("won", 0),
                {"owner": own(n), "team": "team"}.get(v["scope"], v["scope"]),
                ((", used because you have %d closed %s deals of your own and %d are needed" % (v["own_n"], lane.get(c, c), v["need"])) if MODE == "rep" else
                 (", used because %s has %d closed %s deals of their own and %d are needed" % (n["rep"], v["own_n"], lane.get(c, c), v["need"])))
                if n.get("rep") and v["scope"] == "team" and v.get("need") and v.get("own_n") is not None else "") for c, v in h))
    sr = n.get("stage_rates")
    if sr and sr.get("available"):
        have = ["%s %s (%d deals)" % (k, pct(v["rate_dollars"]), v["n"]) for k, v in sr["stages"].items() if v["rate_dollars"] is not None]
        lack = ["%s (%s)" % (k, v["reason"]) for k, v in sr["stages"].items() if v["rate_dollars"] is None]
        out += ["", "Win rate by the stage a deal was in on a saved snapshot since %s (%s), across %s deals, dollar-weighted, counting "
                    "only deals that have since closed (deals still open are not counted). The window is shorter than the "
                    "closed-history rates used elsewhere in this review, so the two are not comparable: %s.%s" % (sr["since"], (n.get("quota") or {}).get("label") or "this quota", own(n) if sr.get("scope") == "owner" else "the team's", "; ".join(have),
                                                                   " Not enough history: " + "; ".join(lack) + "." if lack else "")]
        if r.get("expected_by_stage") is None and sr.get("missing_stages"):
            out += ["Expected by stage is not shown: no usable win rate for " + ", ".join(sr["missing_stages"]) + "."]
    tr = n.get("trend")
    not_shown = []
    if n.get("slippage") is not None and not sl.get("available"):
        not_shown.append("the slippage adjustment (%s)" % sl.get("reason", "not enough history"))
    if sr is not None and not sr.get("available"):
        not_shown.append("win rates by stage (%s)" % sr.get("reason") or "not enough history")
    if tr is not None and not tr.get("available"):
        not_shown.append("the trend table (%s)" % tr.get("reason", "not enough history"))
    if not_shown:
        out += ["", "Not shown yet, because there is not enough saved history: " + "; ".join(not_shown) + "."]
    return out


def movement_lines(n):
    mv = n["movement"]
    if not mv["available"]:
        if mv["reason"].startswith("first snapshot"):
            return ["This is the first saved snapshot, so there is nothing to compare yet. Changes show up on the next run."]
        return ["No earlier snapshot to compare against (%s). Changes show up on the next run." % mv["reason"]]
    t = mv["totals"]
    out = ["Since %s (%s). Pushes are tracked since %s." % (mv["since"], plural(mv["days"], "day"),
                                                           mv.get("history_known_since")),
           "", "| | Deals | Dollars |", "|---|---:|---:|"]
    quiet = []
    for label, key in (("New to the book", "new_open"), ("Won", "won"), ("Lost", "lost"), ("Advanced a stage", "advanced"),
                       ("Moved back a stage", "regressed"), ("Close date pushed later", "pushed"),
                       ("Amount raised", "amount_up"), ("Amount cut", "amount_down"),
                       ("Close date pulled earlier", "pulled_in"), ("Forecast category changed", "forecast_changed"),
                       ("Reopened", "reopened"), ("Deal type changed", "category_changed"),
                       ("Stage changed, no stage order to say forward or back", "stage_changed_unordered"),
                       ("Missing from this data, outcome unknown", "gone_unverified")):
        if t[key]["count"]:
            out.append("| %s | %d | %s |" % (label, t[key]["count"], usd(t[key]["amount"])))
        elif key not in ("stage_changed_unordered", "gone_unverified"):
            quiet.append(label.lower())
    if len(out) == 4:
        out = out[:2]
        out.append("Nothing moved in this scope.")
    elif False:
        pass
    elif quiet:
        out += ["", "No movement in: " + ", ".join(quiet) + "."]
    names = []

    def more(key, shown):
        extra = t[key]["count"] - shown
        return " and %d more" % extra if extra > 0 else ""

    for label, key, amt in (("Won", "won", "amount"), ("Lost", "lost", "prev_amount"), ("New", "new_open", "amount"),
                            ("Pushed later", "pushed", "amount"), ("Moved back", "regressed", "amount"),
                            ("Missing from this data", "gone_unverified", "amount")):
        rows_ = (mv.get("top_movers") or {}).get(key) or []
        if rows_:
            names.append("%s: %s%s." % (label, "; ".join("%s (%s)" % (r["name"], usd(r.get(amt))) for r in rows_[:3]),
                                        more(key, len(rows_[:3]))))
    fch = (mv.get("top_movers") or {}).get("forecast_changed") or []
    if fch:
        names.append("Forecast changed: %s%s." % ("; ".join(
            "%s (%s to %s)" % (r["name"], r.get("from_forecast") or "no category", r.get("to_forecast") or "no category")
            for r in fch[:3]), more("forecast_changed", len(fch[:3]))))
    if names:
        out += [""] + names
    po, pi = mv["pushed_out_of_period"], mv["pulled_into_period"]
    moved_ = []   # only what moved: a zero line says nothing
    if po["count"]:
        moved_.append("Pushed out of the period: %s (%s)." % (plural(po["count"], "deal"), usd(po["amount"])))
    if pi["count"]:
        moved_.append("Pulled into the period: %s (%s)." % (plural(pi["count"], "deal"), usd(pi["amount"])))
    if moved_:
        out += ["", " ".join(moved_)]
    rp = mv["repeat_pushers"]
    if rp:
        out.append("Pushed more than once since tracking began: " + ", ".join(
            "%s (%s, %dx)" % (r["name"], usd(r["amount"]), r["push_count"]) for r in rp[:5]) + ".")
    return out


def concentration_lines(n):
    c = n["concentration"]
    if not c["deals"]:
        return ["No open deals are dated inside the period."]
    s = c["shares"]
    lead = ("%s open in the period, %s. The largest is %s of that" % (plural(c["deals"], "deal"), usd(c["open_in_period"]), pct(s["top_1"]["share"]))
            if c["deals"] > 3 else "%s open in the period, %s" % (plural(c["deals"], "deal"), usd(c["open_in_period"])))
    cover = ("" if c["deals_needed_to_cover_gap"] is None else ". %s would have to close to cover the gap"
             % plural(c["deals_needed_to_cover_gap"], "deal").capitalize())
    out = ["%s%s%s." % (lead, " and the top three are %s" % pct(s["top_3"]["share"]) if c["deals"] > 3 else "", cover)]
    said = ((n["gap"].get("what_has_to_be_true") or {}).get("note") or "").startswith("Even if")
    for wmsg in c["warnings"]:
        if not (said and wmsg.startswith("Even if every open deal")):
            out.append(wmsg)
    show_ev = any(d["expected_impact"] is not None for d in c["top_deals"])
    out += ["", "| Deal | Owner | Stage | Close | Amount |%s" % (" Expected value |" if show_ev else ""),
            "|---|---|---|---|---:|%s" % ("---:|" if show_ev else "")]
    for d in c["top_deals"]:
        out.append("| %s | %s | %s | %s | %s |%s" % (d["name"], d["owner"], d["stage"], d["close_date"], usd(d["amount"]),
                                                    (" %s |" % (usd(d["expected_impact"]) if d["expected_impact"] is not None else "n/a, no win rate for its lane")) if show_ev else ""))
    if len(c["top_deals"]) < c["deals"]:
        out += ["", "The %d largest of the %s are shown." % (len(c["top_deals"]), plural(c["deals"], "open deal"))]
    return out


def reliability_lines(n):
    rl = n["reliability"]
    c = rl["commit"]
    out = []
    pdc = n["open_book"]["past_due"]["commit"]
    if not c["count"]:
        out.append("Nothing dated in this period is forecast Commit, so there is no Commit call to check.")
        if pdc["count"]:
            out.append("%s past due %s still marked Commit (%s). This check does not cover %s."
                       % (pdc["count"], "deal is" if pdc["count"] == 1 else "deals are", usd(pdc["amount"]),
                          "it" if pdc["count"] == 1 else "them"))
    else:
        hw = c.get("historical_win_rate_dollars")
        out.append("%s forecast Commit, %s, which is %s of open dollars in the period.%s" % (
            plural(c["count"], "deal"), usd(c["amount"]), pct(c["share_of_open_dollars"]),
            ""))
        out += ["", "| Check on the Commit deals | Deals that fail it |", "|---|---:|"]
        unknown_ = []
        names = {"early_stage": "In an early stage", "no_next_step": "No next step recorded",
                 "stale_activity": "No activity in the last %d days" % A.cfg_load()["reliability"]["stale_activity_days"], "repeat_pushed": "Pushed more than once"}
        for k, ck in rl["checks"].items():
            res = ("%d of %d (%s)" % (ck["failing"], ck["of"], usd(ck["amount"])) if ck["measurable"] else "n/a")
            if not ck["measurable"]:
                unknown_.append("%s: cannot tell yet, %s." % (names.get(k, k), ck["reason"]))
            out.append("| %s | %s |" % (names.get(k, k), res))
        for u_ in unknown_:   # a blank line between them, so each reason is its own paragraph on the deck
            out += ["", u_]
        if n.get("forecast_by_stage"):
            out += ["", "Forecast category follows the stage in this data (see the warning), so these checks partly restate the stage."]
    sl = rl["slippage"]
    if sl and sl["commit_then"]["count"]:
        o = sl["outcomes"]
        out += ["", "Commit as of %s (every close date, past due included): %s, %s. Since then: %s." % (
            sl["since"], plural(sl["commit_then"]["count"], "deal"), usd(sl["commit_then"]["amount"]),
            ", ".join("%s %d" % (k.replace("_", " "), v["count"]) for k, v in sorted(o.items())))]
        if sl["landed_rate_dollars"] is not None:
            out.append("%s of last time's Commit dollars that reached their close date have closed won (%d deals)."
                       % (pct(sl["landed_rate_dollars"]), sl["due"]["count"]))
        elif not (n.get("commit_history") or {}).get("available"):
            out.append("No landing rate shown: " + sl["reason"] + ".")
        if sl.get("stale_in_prev_snapshot"):
            out.append("%s closed before the %s snapshot but %s open in it, so that snapshot was taken from out-of-date "
                       "data. Treat last time's comparison with care."
                       % (plural(sl["stale_in_prev_snapshot"], "Commit deal"), sl["since"],
                          "was" if sl["stale_in_prev_snapshot"] == 1 else "were"))
    elif sl is None:
        out += ["", "Tracking how much of Commit actually closes needs two snapshots, so it starts with the next run."]
    ch = n.get("commit_history")
    if ch and ch["available"]:
        k, dl = ch["counts"], ch["dollars"]
        out += ["", "Across every saved snapshot since %s, %d deals marked Commit have reached their close date: %d won (%s), "
                    "%d lost (%s), %d still open and past due (%s). %s of those Commit dollars closed won."
                % (ch["since"], ch["n"], k["won"], usd(dl["won"]), k["lost"], usd(dl["lost"]), k["past_due"], usd(dl["past_due"]),
                   pct(ch["landed_rate_dollars"]))]
    elif ch and ch["ever_commit"]:
        out += ["", "Commit landing across saved snapshots is not shown: " + ch["reason"] + "."]
    tk = n.get("track_record")
    if tk and tk["available"]:
        out += ["", "How past forecasts landed. For each earlier period that has ended, the forecast on a snapshot near its end "
                    "against what closed:", "", "| Period | Snapshot | Floor | Expected | Upside | Closed | Closed vs Expected |",
                "|---|---|---:|---:|---:|---:|---:|"]
        for x in tk["rows"]:
            miss = x["expected_miss_pct"]
            out.append("| %s to %s | %s (%dd before end) | %s | %s | %s | %s | %s |" % (
                x["period"]["start"], x["period"]["end"], x["snapshot"], x["days_before_end"], usd(x["floor"]), usd(x["expected"]),
                usd(x["upside"]), usd(x["actual"]), "n/a" if miss is None else "%+d%%" % round(100 * miss)))
        no_open = [x for x in tk["rows"] if x.get("nothing_open")]
        if no_open:
            out += ["", "Note: no deal in a lane was open on the snapshot for %s (deals left out under today's mapping are not counted), so that row tests nothing."
                        % " or ".join("%s to %s" % (x["period"]["start"], x["period"]["end"]) for x in no_open)]
        if tk.get("bias_shown"):
            avg = tk["average_miss_pct"]
            out += ["", "Across %d periods, closed business came in %d%% %s Expected on average. That is observed history, not a "
                        "correction applied to today's figures." % (tk["n_periods"], abs(round(100 * avg)), "above" if avg >= 0 else "below")]
        else:
            out += ["", "Not enough periods yet to say whether Expected runs high or low: " + tk["bias_reason"] + "."]
    elif tk is not None:
        out += ["", "How past forecasts landed is not shown: " + tk["reason"] + "."]
    if c["count"]:
        out += ["", "These checks look at the deal records. They do not say whether the Commit call is right."]
    return out


def airtime_lines(n):
    at = n["airtime"]
    if not at["criteria"]:
        return ["No open deals are dated inside the period."]
    cr = at["criteria"]
    out = ["Each deal below is %s or more, is uncertain on the data (the last column says why), and can still be "
           "changed. The threshold is %s. Ranked by dollars." % (usd(cr["big_enough_is"]), cr["big_enough_basis"]), ""]
    if at["discuss"]:
        out += ["| Deal | Owner | Stage | Close | Amount | Why it is on the list |", "|---|---|---|---|---:|---|"]
        for r in at["discuss"]:
            sd_ = n.get("single_deal")
            why_ = list(r["reasons"]) + (["carries %s of the Expected from open deals" % pct(sd_["share_of_expected_open"])]
                                         if sd_ and sd_["name"] == r["name"] else [])
            out.append("| %s | %s | %s | %s | %s | %s |" % (r["name"], r["owner"], r["stage"], r["close_date"],
                                                           usd(r["amount"]), "; ".join(why_) or "n/a"))
        out.append("")
        out.append("%s %s of open dollars in the period." % (
            "Together the deals above are" if len(at["discuss"]) > 1 else "The deal above is", pct(at["discuss_share_of_open"])))
        if at.get("beyond_limit"):
            out.append("%s more (%s) also qualify and are not shown, to keep the list short."
                       % (plural(at["beyond_limit"]["count"], "deal"), usd(at["beyond_limit"]["amount"])))
    else:
        out.append("No deal is both big enough and carrying a warning sign.")
    if at["confirm"]:
        out += ["", "Confirm in one line each, no discussion: " + ", ".join(
            "%s (%s)" % (r["name"], usd(r["amount"])) for r in at["confirm"][:5]) + "."]
    ho = n.get("handoff") or []
    if ho:
        out += ["", "**Questions the record cannot answer, for each deal above**", "",
                "| Deal | Account | Questions |", "|---|---|---|"]
        out += ["| %s | %s | %s |" % (h["name"], h.get("account") or "n/a", " ".join(h["questions"])) for h in ho]
        if not any(h.get("account") for h in ho):   # the CRM has no account field: drop the empty column
            out[-len(ho) - 2:] = ["| Deal | Questions |", "|---|---|"] + [
                "| %s | %s |" % (h["name"], " ".join(h["questions"])) for h in ho]
        out += ["", "To answer them, run deal-review on each deal (%s). It pulls the calls, emails and notes through "
                    "unified-communication first. Do the largest deal first."
                % (("rep mode, for %s deals" % ("your own" if MODE == "rep" else n["rep"] + "'s own")) if n.get("rep") else "manager mode to inspect someone else's deal, rep mode for your own")]
    sk = at["skipped"]
    if sk["count"]:
        why = {"below the size threshold": "under the %s size threshold" % usd(at["criteria"]["big_enough_is"]),
               "not uncertain on the data": "nothing in the data to question"}
        rs = sorted(sk["reasons"].items())
        if len(rs) == 1:
            out += ["", "Skipped: %s, %s, %s." % (plural(sk["count"], "deal"), usd(sk["amount"]), why.get(rs[0][0], rs[0][0]))]
        else:
            out += ["", "Skipped: %s, %s. %s." % (plural(sk["count"], "deal"), usd(sk["amount"]),
                                                  "; ".join("%d %s" % (v, why.get(k, k)) for k, v in rs))]
    return out


def shape_lines(n):
    sh = n["shape"]
    if not sh["deals"]:
        return ["No open deals are dated inside the period."]
    out = ["| Stage | Deals | Dollars | Share |", "|---|---:|---:|---:|"]
    for r in sh["stages"]:
        out.append("| %s | %d | %s | %s |" % (r["stage"], r["count"], usd(r["amount"]), pct(r["share"])))
    out.append("")
    ls = sh.get("late_stage")
    if ls:
        cov = "" if ls["coverage_of_remaining"] is None else " Those late-stage dollars equal about %s of the remaining gap, before any win rate is applied." % pct(ls["coverage_of_remaining"])
        out.append("%s of open dollars in the period (%s) are at the halfway stage or later.%s"
                   % (pct(ls["share"]), usd(ls["amount"]), cov))
    tm = sh["timing"]
    lw = tm["last_window"]
    out.append("By close month: " + ", ".join("%s %s (%s)" % (r["month"], usd(r["amount"]), pct(r["share"]))
                                              for r in tm["by_month"]) + ".")
    out.append("%s of open dollars are dated in the last %d days of the period%s." % (
        pct(lw["share"]), lw["days"], ", so the quarter is back-loaded" if tm["back_loaded"] else ""))
    sz = sh["size"]
    if sz["measurable"]:
        lg = sz["larger_than_any_won"]
        zn_ = sz.get("median_open_zero") or 0
        zero_note = (" The median includes %s with a zero amount." % plural(zn_, "open deal")) if zn_ else ""
        out.append("Median open deal %s (%s with an amount) against a median won deal of %s (n=%d%s).%s %s (%s) %s above the largest deal %swon in "
                   "the last %d days (%s)." % (usd(sz["median_open"]), plural(sz.get("median_open_n") or 0, "deal"), usd(sz["median_won"]), sz["won_n"], (", %s won deals in this quota's lanes, past %d days" % (("the team's" if n.get("rep") else "the"), sz["window_days"]) ), zero_note,
                                               plural(lg["count"], "open deal"), usd(lg["amount"]),
                                               "is" if lg["count"] == 1 else "are", "the team " if n.get("rep") else "", sz["window_days"],
                                               usd(sz["largest_won"])))
    else:
        out.append("Not enough closed deals to compare deal size (%s). Median open deal is %s.%s" % (
            sz["reason"], usd(sz["median_open"]), (" It includes %s with a zero amount." % plural(sz["median_open_zero"], "open deal")) if sz.get("median_open_zero") else ""))
    ag = sh["age"]
    if ag["measurable"]:
        o = ag["older_than_multiple"]
        out.append("%s won deal took %d days from creation to close. %s (%s) %s more than %sx that old." % (
            "The team's median" if MODE == "rep" else "Median", ag["median_won_cycle_days"], plural(o["count"], "open deal"), usd(o["amount"]),
            "is" if o["count"] == 1 else "are", "%g" % ag["multiple"]))
    else:
        out.append("Deal age is not compared: %s." % ag["reason"])
    out += sh["notes"]
    return out


def themes_lines(n):
    th = n["themes"]
    if not n["shape"]["deals"]:
        return ["No open deals are dated inside the period."]
    out = []
    if th["flag_clusters"]:
        out += ["Warning signs that show up together:", "", "| Flag | Shared trait | Deals | Of flagged | Dollars |", "|---|---|---:|---:|---:|"]
        for r in th["flag_clusters"]:
            out.append("| %s | %s: %s | %d | %d | %s |" % (r["flag"], r["attribute"], r["value"], r["deals"],
                                                          r["of_flagged"], usd(r["amount"])))
        out.append("")
    else:
        out += ["No pattern stands out by lead source, stage or close month." if MODE == "rep" else "No pattern stands out by lead source, stage, close month or owner.", ""]
    lr = th["lost_reasons"]
    if lr["measurable"]:
        out.append("Why %sdeals were lost in the last year (n=%d, reason filled on %d):" % ("the team's " if MODE == "rep" else "", lr["lost_n"], lr["with_reason"]))
        out += ["", "| Reason | Deals | Share |", "|---|---:|---:|"]
        out += ["| %s | %d | %s |" % (r["reason"], r["count"], pct(r["share"])) for r in lr["top"]]
        out.append("")
    else:
        out += ["Lost reasons not shown%s: %s." % (" (the team's lost deals)" if MODE == "rep" else "", lr["reason"]), ""]
    w = th["win_rate_by_source"]
    if w["measurable"]:
        out += ["Win rate by lead source, from the team's closed deals in the past year (%s overall, %d deals). Sources with "
                "fewer than %d closed deals are left out. A gap here is a correlation, not proof of cause." % (pct(w["overall_rate_dollars"]),
                                                                                    w["overall_n"], w["min_n"]),
                "", "| Source | Closed deals | Win rate | Against overall |", "|---|---:|---:|---:|"]
        out += ["| %s | %d | %s | %+d pts |" % (r["source"], r["n"], pct(r["rate_dollars"]), r["vs_overall_points"] or 0)
                for r in w["rows"]]
        out.append("")
    else:
        out += ["Win rate by lead source not shown%s: %s." % (" (the team's closed deals)" if MODE == "rep" else "", w["reason"]), ""]
    out.append(th["text_themes"])
    return out


def discipline_lines(n, offer=False):
    sd = n["stage_discipline"]
    if not sd["configured"]:
        return [sd["note"] + (" " + sd["offer"] if offer else "")]
    out = []
    scored = [c for c in sd["checks"] if c["status"] == "scored"]
    if scored:
        out += ["| Stage the deal has passed | Criterion | Deals past it | Failing | Dollars |", "|---|---|---:|---:|---:|"]
        for c in scored:
            out.append("| %s | %s | %d | %d | %s |" % (c["stage"], c["text"], c["deals_past"], c["failing"], usd(c["amount"])))
        out.append("")
        seen, ex = set(), []
        for e in sorted((e for c in scored for e in c["examples"]), key=lambda e: -(e["amount"] or 0)):
            if e["deal_id"] not in seen:
                seen.add(e["deal_id"])
                ex.append(e)
        ex = ex[:5]
        if ex:
            out.append("Largest deals failing a criterion: " + ", ".join("%s (%s)" % (e["name"], usd(e["amount"])) for e in ex) + ".")
    else:
        out.append("No criterion could be scored on this data.")
    for c in sd["checks"]:
        if c["status"] == "field_not_maintained":
            out.append("Not scored: %s (%s). The field is filled on %s of the %s that have passed %s, so it is not being "
                       "maintained and no deal is flagged for it." % (c["text"], c["field"], pct(c["population"]),
                                                                       plural(c["deals_past"], "deal"), c["stage"]))
        elif c["status"] == "no_deals_past":
            out.append("Not scored: %s. No open in-period deal has passed %s." % (c["text"], c["stage"]))
    if sd["not_testable"]:
        out += ["", "Criteria with no field to test, so not scored here (use deal-review on the deals chosen for "
                    "discussion): " + "; ".join("%s: %s" % (x["stage"], x["text"]) for x in sd["not_testable"]) + "."]
    if sd["stages_without_criteria"]:
        out += ["", "No criteria defined for: " + ", ".join(sd["stages_without_criteria"]) + "."]
    gaps = sd.get("gaps") or []
    if gaps:
        g = gaps[0]
        line = "Thinnest spot: %s (%s), failing on %d of the %d deals that have passed %s (%s of them, %s)." % (
            g["text"], g["stage"], g["failing"], g["deals_past"], g["stage"], pct(g["share"]), usd(g["amount"]))
        if len(gaps) > 1:
            line += " Next: " + "; ".join("%s (%s)" % (x["text"], pct(x["share"])) for x in gaps[1:3]) + "."
        mg = sd.get("multi_gap") or {}
        if mg.get("count"):
            line += " %s fail two or more criteria (%s)." % (plural(mg["count"], "deal"), usd(mg["amount"]))
        out += ["", line + " These are record gaps, not a read on the customer."]
    out += ["", "Each criterion is checked on deals that sit in a later stage, because they have passed it. A deal's own "
                "current stage is not checked."]
    out += sd["warnings"]
    return out


def trend_lines(n):
    t = n.get("trend")
    if not t or not t["available"]:
        return []
    rows = t["rows"]
    out = ["| Snapshot | Closed | Open in period | Commit | Expected |", "|---|---:|---:|---:|---:|"]
    for x in rows:
        out.append("| %s | %s | %s | %s | %s |" % ("%s to %s" % (x["asof"], x["through"]) if x.get("through") else x["asof"], usd(x["closed"]), usd(x["open_in_period"]),
                                                    "n/a" if x["commit"] is None else usd(x["commit"]),
                                                    "n/a" if x["expected"] is None else usd(x["expected"])))
    a, b = rows[0], rows[-1]
    out += ["", "Each row's Expected uses the closed-history win rate as it stood on that date, so it moves with the rate "
                "as well as with the deals."]
    inside = lambda c: any(x["asof"] <= c <= (x.get("through") or x["asof"]) and x.get("through") for x in rows)   # a date already inside a row's range label is not listed again
    folded = [c for c in (t.get("collapsed") or []) if not inside(c)]
    if t.get("collapsed"):
        out += ["Where several snapshots show the same figures and deal counts, one row stands for them (the first date, or a range of dates)." +
                ((" Snapshots folded into a row above: " + ", ".join(folded) + ".") if folded else "")]
    if t.get("earlier_omitted"):
        out += ["%s older than the first row %s not shown: the table keeps the most recent rows only." % (plural(t["earlier_omitted"], "snapshot"), "is" if t["earlier_omitted"] == 1 else "are")]
    out += ["", "From %s to %s, open dollars in the period went from %s to %s and closed from %s to %s. Each row is that "
                "snapshot's own book, so a deal that left the period shows as a drop in open dollars."
            % (a["asof"], b.get("through") or b["asof"], usd(a["open_in_period"]), usd(b["open_in_period"]), usd(a["closed"]), usd(b["closed"]))]
    return out


def defaulted_note(n):
    df = n.get("defaulted") or {}
    if not df.get("count"):
        return None
    return ("Note: %s (%s) had no deal type and %s counted as %s by the default set for untyped deals. That moves them between "
            "quotas, so confirm it. Details are in the findings at the end of this review."
            % (plural(df["count"], "deal"), usd(df["amount"]), "was" if df["count"] == 1 else "were", "/".join(df["as"])))


def chance_pct(x, step=5):
    if x < 0.025:
        return "under 5%"
    if x > 0.975:
        return "over 95%"
    return "%d%%" % (step * round(100 * x / step))


def chance_lines(n):
    c = n.get("chance")
    if not c:
        return []
    out = ["**Chance of making the number**", ""]
    if c["status"] == "withheld":
        reason = c["reason"]
        m_ = re.search(r"Closing every other open deal dated in the period would reach (\$[\d,]+) of the (\$[\d,]+) target\. ", reason)
        if m_:
            try:
                said = ("reaches only %s of the %s target" % (m_.group(1), m_.group(2))) in takeaway(n)   # the takeaway already says it
            except (KeyError, TypeError):
                said = False
            if said:
                reason = reason.replace(m_.group(0), "")
        if MODE == "rep":
            reason = reason.replace("larger than anything won in the past year", "larger than anything the team won in the past year")
        return out + ["Not shown: %s." % reason]
    lo, hi = chance_pct(c["low"]), chance_pct(c["high"])
    lane = {"new": "new-business", "expansion": "expansion", "renewal": "renewal"}
    bands = "; ".join("%s %s on %d closed deals, likely range %s to %s" % (
        lane.get(k, k), pct(b["rate"]), b["n"], pct(b["low"]), pct(b["high"])) for k, b in sorted(c["bands"].items()))
    head = (lo[0].upper() + lo[1:] + "." if lo[0] in "uo" else "About %s." % lo) if lo == hi else ("From %s to %s, and about %s at the history rate." % (lo, hi, chance_pct(c["mid"])) if chance_pct(c["mid"]) not in (lo, hi) else "From %s to %s, with %s the likeliest." % (lo, hi, chance_pct(c["mid"])))
    out.append("%s This is a model estimate, not a forecast." % head)
    out.append("It assumes each of the %d open deals dated in the period closes independently at its lane's closed-history dollar "
               "win rate (%s). The low and high ends use that rate's likely range. It ignores stage, forecast category and timing, "
               "and it has not been checked against past results." % (c["open_deals"], bands))
    if c.get("no_amount_deals"):
        out.append("%s dated in the period %s no amount, or a zero amount, and %s left out." % (
            plural(c["no_amount_deals"], "deal"), "has" if c["no_amount_deals"] == 1 else "have", "is" if c["no_amount_deals"] == 1 else "are"))
    if c.get("left_out"):
        lo_ = c["left_out"]
        out.append("It leaves out %s larger than anything %swon in the past year (%s), because there is no win rate to borrow for a deal that size. "
                   "The estimate is the chance of making the number without %s." % (
                       plural(len(lo_), "open deal"), "the team " if MODE == "rep" else "", ", ".join("%s, %s" % (x["name"], usd(x["amount"])) for x in lo_[:3]),
                       "it" if len(lo_) == 1 else "them"))
    if c.get("single_deal"):
        out.append("Most of this is one deal: %s is %s of Expected, so the estimate is mostly the chance that deal closes." % (
            c["single_deal"]["name"], pct(c["single_deal"]["share"])))
    return out


def quota_section(n, level="##", offer=False, first=True):
    q = n["quota"]
    ob = n["open_book"]
    if n.get("no_deals_mapped") and not any(w.startswith("STOP AND ASK") for w in n["warnings"]):
        tgt = n["gap"].get("target")
        return (["%s %s (%s to %s)" % (level, q["label"] or q["id"], q["period"]["start"], q["period"]["end"]), "",
                 "No deal in this book is mapped to %s, so there is nothing to measure for this quota.%s"
                 % ("/".join(q["includes"]), "" if not tgt else " The target on file is %s%s." % (usd(tgt), (" (%g%% retention on a %s base)" % (q["target_raw"], usd(q["base"]))
                                                                        if q.get("kind") == "retention_pct" and q.get("base") else "")))
                 + ("" if (q.get("next_target") or q.get("kind") == "retention_pct") else " No next-period target is set for this quota, so no look-ahead is shown for it.")]
                + (["", "**Data findings**", ""] + ["- " + w for w in n["warnings"]] if n["warnings"] else []))
    lines = ["%s %s (%s to %s)" % (level, q["label"] or q["id"], q["period"]["start"], q["period"]["end"]), "",
             takeaway(n)]
    if n.get("book_flag"):
        pd_ = ob["past_due"]
        total_open = (ob["in_period"]["count"] + pd_["count"] + ob["closes_after_period"]["count"]
                      + ob["no_close_date"]["count"])
        lines += ["", "Read first: %d of %s in this quota's lanes (%s of open dollars) %s past due, so close dates in this book "
                      "are out of date. The rest of this review counts only the %s dated from %s to the end of the period. Correcting the "
                      "close dates in the CRM comes first, and crm-deal-updater can do that once you approve each change."
                  % (pd_["count"], plural(total_open, "open deal"), pct(pd_["share_of_open_dollars"]),
                     "is" if pd_["count"] == 1 else "are",
                     plural(ob["in_period"]["count"], "deal"), n["asof"])]
    if defaulted_note(n):
        lines += ["", defaulted_note(n)]
    if chance_lines(n):
        lines += [""] + chance_lines(n)
    lines += ["", "**The number**", ""] + range_table(n)
    pdl = ob["past_due"]
    pd_txt = plural(pdl["count"], "deal") + " past due"
    if pdl["count"]:
        pd_txt += " (%s, oldest dated %s" % (usd(pdl["amount"]), pdl["oldest_close_date"])
        if pdl["commit"]["count"] or pdl["best_case"]["count"]:
            pd_txt += "; of these, %d marked Commit and %d Best Case" % (pdl["commit"]["count"], pdl["best_case"]["count"])
        pd_txt += ")"
    else:
        pd_txt += " ($0)"
    ca = ob["closes_after_period"]
    sent = ["Open pipeline: %s in %s dated from %s to the end of the period." % (
        usd(ob["in_period"]["amount"]), plural(ob["in_period"]["count"], "deal"), n["asof"])]
    if pdl["count"]:
        extra = ""
        if pdl["commit"]["count"] or pdl["best_case"]["count"]:
            extra = "; of these past-due deals, %d marked Commit and %d Best Case" % (pdl["commit"]["count"], pdl["best_case"]["count"])
        sent.append("%s (%s) %s past due and not counted, the oldest dated %s%s." % (
            plural(pdl["count"], "other deal"), usd(pdl["amount"]), "is" if pdl["count"] == 1 else "are",
            pdl["oldest_close_date"], extra))
        sent.append("Past due means a close date before %s, even when it falls inside the period." % n["asof"])
    sent.append("Nothing is dated after the period." if not ca["count"] else
                "%s (%s) %s dated after the period." % (plural(ca["count"], "deal"), usd(ca["amount"]),
                                                        "is" if ca["count"] == 1 else "are"))
    lines += ["", " ".join(sent)]
    left_out = []
    if ob["no_close_date"]["count"]:
        left_out.append("%s with no close date (%s)" % (plural(ob["no_close_date"]["count"], "deal"),
                                                        usd(ob["no_close_date"]["amount"])))
    unc = ob["uncategorized_open_not_in_any_quota"]
    if unc["count"]:
        left_out.append("%s with no deal type, so in no quota (%s)" % (plural(unc["count"], "deal"), usd(unc["amount"])))
    lo = ob.get("left_out_by_choice") or {}
    if lo.get("count"):
        left_out.append("%s whose deal type is not placed in any lane, left out by choice (%s)" % (plural(lo["count"], "deal"), usd(lo["amount"])))
    if left_out:
        lines[-1] += " Also left out: " + "; ".join(left_out) + "."
    lines += ["", "**What changed**", ""] + movement_lines(n)
    tl = trend_lines(n)
    if tl:
        lines += ["", "**Trend across saved snapshots**", ""] + tl
    if not ob["in_period"]["count"]:
        lines += ["", "No open deals are dated inside the period, so there is no pipeline shape, dependence, discussion list, "
                      "theme or Commit check to show for this quota."]
    else:
        lines += ["", "**Shape of the pipeline**", ""] + shape_lines(n)
        lines += ["", "**Where it depends**", ""] + concentration_lines(n)
        lines += ["", "**Where to spend discussion time**", ""] + airtime_lines(n)
        lines += ["", "**Themes across deals**", ""] + themes_lines(n)
        if n["stage_discipline"]["configured"] or first:
            lines += ["", "**Stage discipline**", ""] + discipline_lines(n, offer)
        lines += ["", "**How far to trust the Commit call**", ""] + reliability_lines(n)
    if n.get("lookahead") is not None:
        lines += ["", "**Look ahead: %s to %s**" % (n["lookahead"]["window"]["start"], n["lookahead"]["window"]["end"]),
                  ""] + lookahead_lines(n)
    warns = [w for w in n["warnings"] if not (n.get("book_flag") and w.startswith("Book-level finding"))]
    if warns:
        lines += ["", "**Data findings**", ""] + ["- " + w for w in warns]
    return lines


def creation_lines(n):
    cn = n["lookahead"].get("creation_need")
    if not cn:
        return []
    out = ["", "**Pipeline to create for the next period**", ""]
    if cn["status"] == "no_rate":
        return out + ["Not shown: %s." % cn["reason"]]
    rb = cn.get("rate_basis") or []
    lane_n = {"new": "new-business", "expansion": "expansion", "renewal": "renewal"}
    basis = ""
    if rb:
        basis = " (%s)" % "; ".join("%s: %s closed deals, %s history" % (lane_n.get(x["lane"], x["lane"]), x["n"],
                                    {"owner": own(n), "team": "team"}.get(x["scope"], x["scope"] or "team")) for x in rb)
    out.append("At the closed-history win rate of %s%s, a %s target takes about %s of open pipeline. %s is open and dated in the "
               "window." % (pct(cn["rate"]), basis, usd(cn["target"]), usd(cn["pipeline_needed"]), usd(cn["in_book"])))
    if cn.get("lane_mix"):
        out.append("Nothing open is dated in the window, so the lanes in that rate are weighted by %s." % cn["lane_mix"])
    sk_ = n.get("renew_skew") or {}
    hit_ = [(x["lane"], sk_[x["lane"]]) for x in rb if x["lane"] in sk_]
    if hit_:
        out.append("Caution: %s, so this rate describes renewals more than %s (see Data findings)." % (
            "; ".join("%d of the %d closed %s deals behind it carry \"renew\" in the name" % (a_[0], a_[1], lane_n.get(l_, l_)) for l_, a_ in hit_),
            "/".join(lane_n.get(l_, l_) for l_, _ in hit_)))
    if cn["status"] == "covered":
        out.append("That already covers it at the historical rate. The question is whether the open deals will behave like "
                   "the deals that set that rate.")
        return out
    sz = ""
    if cn.get("deals_at_median_size"):
        sz = " That is at least %d deals at the median won size of %s." % (cn["deals_at_median_size"], usd(cn["median_won_size"]))
    elif cn.get("median_reason"):
        sz = " The number of deals at the median won size is not shown: %s." % cn["median_reason"]
    out.append("About %s of new pipeline still has to be created.%s" % (usd(cn["to_create"]), sz))
    fast = ""
    if cn.get("fast_cycle_days") is not None and cn.get("fast_create_by") and cn["fast_create_by"] != cn.get("create_by"):
        fast = (" The quickest quarter of won deals (%d in all) closed within %d days, so a fast deal created as late as %s "
                "could still land." % (cn["cycle_n"], cn["fast_cycle_days"], cn["fast_create_by"]))
    if cn.get("timing") == "ok":
        out.append("A typical won deal takes a median %d days, so pipeline has to be created by %s to close in the "
                   "window. That is %d full weeks, or about %s a week%s." % (
                       cn["median_cycle_days"], cn["create_by"], cn["weeks_left"], usd(cn["per_week"]),
                       "" if not cn.get("deals_per_week") else " (about %s deals a week, from the %d deals above)" % ("%g" % cn["deals_per_week"], cn["deals_at_median_size"])) + fast)
    elif cn.get("timing") == "too_late":
        out.append("A typical won deal takes a median %d days, and the cutoff to create pipeline that could close in "
                   "the window was %s. Typical new pipeline will mostly land in the period after, so the window depends on what is "
                   "already open and on moving deals forward.%s" % (cn["median_cycle_days"], cn["create_by"], fast))
    elif cn.get("timing") is None and cn.get("timing_reason"):
        out.append("Timing is not shown: %s." % cn["timing_reason"])
    out.append("This uses the dollar win rate on closed deals, not stage position, and assumes new pipeline converts at the same rate.")
    return out


def lookahead_lines(n):
    out_ = _lookahead_lines(n)
    q_ = n.get("quota") or {}
    if q_.get("kind") == "retention_pct" and not n["lookahead"].get("target"):
        out_ = out_ + ["", "A retention quota takes no next-period target, so no coverage or pipeline-to-create figure is shown for the window."]
    return out_


def _lookahead_lines(n):
    la = n["lookahead"]
    if not la["count"]:
        msg = ["No open deals are dated in this window yet."]
        if la.get("target"):
            msg.append("Against a next-period target of %s, that is no coverage yet." % usd(la["target"]))
        return msg + creation_lines(n)
    shown_ = ("" if len(la["top_deals"]) >= la["count"] else " The %d largest are listed below." % len(la["top_deals"]))
    out = ["%s open and dated in the window (%s).%s" % (plural(la["count"], "deal"), usd(la["amount"]), shown_), ""]
    out += ["| Stage | Deals | Dollars | Share |", "|---|---:|---:|---:|"]
    out += ["| %s | %d | %s | %s |" % (r["stage"], r["count"], usd(r["amount"]), pct(r["share"])) for r in la["stages"]]
    out.append("")
    f = la["forecast"]
    if f["measurable"]:
        out.append("Forecast category: Commit %s (%s), Best Case %s (%s), all other categories or not set %s (%s)." % (
            plural(f["commit"]["count"], "deal"), usd(f["commit"]["amount"]), plural(f["best_case"]["count"], "deal"),
            usd(f["best_case"]["amount"]), plural(f["other_or_unset"]["count"], "deal"), usd(f["other_or_unset"]["amount"])))
    else:
        out.append("Forecast category is filled on %s of these deals, so it is not used here." % pct(f["populated"]))
    ls = la.get("late_stage")
    if ls:
        out.append("%s of these dollars (%s) are at the halfway stage or later." % (pct(ls["share"]), usd(ls["amount"])))
    out += ["", "| Deal | Owner | Stage | Close | Amount | Forecast |", "|---|---|---|---|---:|---|"]
    out += ["| %s | %s | %s | %s | %s | %s |" % (d["name"], d["owner"], d["stage"], d["close_date"], usd(d["amount"]),
                                                  d.get("forecast") or "not set") for d in la["top_deals"]]
    out.append("")
    if la.get("target"):
        hist = ("" if la["expected_at_history_rate"] is None else " At the closed-history win rate they would deliver about %s."
                % usd(la["expected_at_history_rate"]))
        if la["coverage"] < 1:
            out.append("Next-period target is %s. The %s open so far is %s of it, so even if all of it closed the target would be "
                       "short.%s" % (usd(la["target"]), usd(la["amount"]), pct(la["coverage"]), hist))
        else:
            out.append("Next-period target is %s. The %s open so far is %.1f times that, so about %s of it has to close.%s"
                       % (usd(la["target"]), usd(la["amount"]), la["coverage"], pct(la["win_rate_needed"]), hist))
    else:
        out.append("No coverage against a next-period target is shown for this view." if n.get("gap", {}).get("basis")
                   else "No next-period target is on file, so no coverage is computed.")
    if la["expected_at_history_rate"] is None and la["expected_missing_history"]:
        out.append("Expected is not shown: not enough closed history for %s." % ", ".join(la["expected_missing_history"]))
    elif la["expected_at_history_rate"] is not None and not la.get("target"):
        out.append("At the closed-history win rate these deals would deliver about %s." % usd(la["expected_at_history_rate"]))
    return out + creation_lines(n)


def provisional_note(res):
    p = (res or {}).get("provisional")
    if not p:
        return None
    one = p["count"] == 1
    parts = []
    if p.get("in_period"):
        parts.append("%s, %s, %s dated from today to the end of a quota period" % (plural(p["in_period"], "deal"), usd(p["in_period_amount"]), "is" if p["in_period"] == 1 else "are"))
    if p.get("past_due_in_period"):
        parts.append("%s, %s, %s past due but dated inside the current period" % (plural(p["past_due_in_period"], "deal"), usd(p["past_due_in_period_amount"]), "is" if p["past_due_in_period"] == 1 else "are"))
    if p.get("past_due_before_period"):
        parts.append("%s, %s, %s past due and dated before the period" % (plural(p["past_due_before_period"], "deal"), usd(p["past_due_before_period_amount"]), "is" if p["past_due_before_period"] == 1 else "are"))
    rest = (p["count"] - p.get("in_period", 0) - p.get("past_due_in_period", 0) - p.get("past_due_before_period", 0))
    if rest > 0 and parts:
        parts.append("%d %s dated after the quota period or %s no close date" % (rest, "is" if rest == 1 else "are", "has" if rest == 1 else "have"))
    if len(parts) == 1 and p.get("past_due_before_period") == p["count"]:
        parts = ["all past due and dated before the period"]
    inp = ((", " if parts[0].startswith("all ") else ", of which ") + "; ".join(parts)) if parts else ""
    book = "" if MODE == "rep" else ((" The whole book has %d such deals." % p["book_count"]) if p.get("book_count") and p["book_count"] != p["count"] else "")
    tt = p.get("top_type")
    if tt:
        book = (" %d of them %s." % (tt["count"], ("have a blank Type" if not tt["label"] else 'carry the Type "%s"' % tt["label"]))) + book
    return ("**Provisional.** %s (%s%s) %s a blank or unplaced deal type and %s excluded from every quota by choice. Every figure that depends on a lane "
            "leaves %s out, and closed deals with the same types are missing from the win rates. The review stays provisional until "
            "someone says what those types mean and the mapping is updated.%s%s"
            % (plural(p["count"], "open deal"), usd(p["amount"]), inp, "has" if one else "have", "is" if one else "are", "it" if one else "them", book,
               ((" The 20%% test that leaves them out counts the whole team's book (%d of %d open deals), not only yours." % (p["book_count"], p["book_open"]))
                if MODE == "rep" and p.get("book_count") and p.get("book_open") else
                (" The 20% test that leaves them out counts the whole team's book, not only yours." if MODE == "rep" else ""))))


def book_line(res):
    f = (res or {}).get("book_facts")
    if not f or not f["open_count"]:
        return None
    s = "Open book: %s (%s)." % (plural(f["open_count"], "open deal"), usd(f["open_amount"]))
    if f["past_due_count"]:
        s += " %d of them (%s of open dollars) are past due, the oldest dated %s, so close dates in this book are out of date." % (
            f["past_due_count"], pct(f["past_due_amount"] / f["open_amount"]) if f["open_amount"] else "0%", f["oldest"])
    return s


def stop_page(quotas, header, book_warnings, res=None):
    """When a deal-type question is open, one short page: the question once, the targets, and nothing computed."""
    stop = next(w for n in quotas for w in n["warnings"] if w.startswith("STOP AND ASK"))
    out = [header, "", "**Not safe to present yet.** " + stop.replace("STOP AND ASK: ", ""), ""] + (
        [book_line(res), ""] if book_line(res) else []) + [
           "Pick one for those deals: count them as new business, count them as expansion, count them as renewal, or leave them out of "
           "every number. No range, gap or forecast call is shown until this is answered, because every lane depends on it.", "",
           "**Targets on file**", ""]
    for n in quotas:
        q, g = n["quota"], n["gap"]
        tgt = g.get("target")
        extra = ""
        if q.get("kind") == "retention_pct" and q.get("base"):
            extra = " (%g%% retention on a %s base)" % (q["target_raw"], usd(q["base"]))
        out.append("- %s (%s to %s): %s%s" % (q["label"] or q["id"], q["period"]["start"], q["period"]["end"],
                                              usd(tgt) if tgt else "no target on file", extra))
    rest = [w for w in book_warnings if not w.startswith("STOP AND ASK")]
    seen = set(rest)
    for n in quotas:
        for w in n["warnings"]:
            if ("still forecast Commit" in w or "no amount" in w or w.startswith("No deal in this book")) and w not in seen:
                seen.add(w)
                rest.append(w)
    if rest:
        out += ["", "**Also worth knowing**", ""] + ["- " + w for w in rest]
    return "\n".join(out)


def has_stop(quotas):
    return any(w.startswith("STOP AND ASK") for n in quotas for w in n["warnings"])


ASSUMPTION_RANKS = (   # what moves the dollars comes first: left-out deals, provisional, deal type, type rules, name rules, quota and basis, a lane no quota covers, then the setup choices
    (r"left out|leave out|leaves? out|leaving out|leaves them out|\bleft [^.;]{0,60}\bout\b|excluded|exclude|provisional|blank or unplaced|cannot place|could ?n[o']t (be )?placed?|not placed|unplaced|deal type|deal-type|blank type|no usable type", 0),
    (r"\btype rules?\b|preset|existing business|existingbusiness|\bmoves? (open )?deals|placed (open )?deals", 1),
    (r"name rules?|renew-named|renewal-named|name containing|named renew|follow their type|deal-name", 1.5),
    (r"quota|target|basis|retention", 2),
    (r"mode|manager|rep view|rep review|own book|rep's own|\b(your|his|her) own\b|own deals|built on|roll-?up|my team|team view|team review", 3),
    (r"stage order|stage_map|stages|probability", 4),
    (r"forecast field|forecast category", 5),
    (r"owner", 6),
    (r"snapshot", 7),
    (r"look-ahead|lookahead|criteria|offer", 8),
)
LANE_NO_QUOTA = r"(no|without)( \w+){0,2} quota|lane no quota|outside every (gap|quota)|no quota covers|quota covers|no deals? (is |are )?mapped|no deals? maps?|no deals? [^.;]{0,40}\bmapped|nothing (is |to be )?measure|not measured"
LEFT_OUT = r"left out|leave out|leaves? out|leaving out|\bleft [^.;]{0,60}\bout\b|excluded|exclude"
STRONG_OUT = r"left out|leaves? [^.;]{0,25}\bout\b|leaving [^.;]{0,25}\bout\b|excluded from"   # says the deals are left out, wherever in the line it does so
SUB_RANKS = ((LEFT_OUT, 0), (r"provisional", 1), (r"deal type|deal-type|unplaced|blank|could ?n[o']t (be )?placed?|not placed", 2))


def lead_clause(line):
    t = line.strip().lstrip("-*+ ").lower()
    return t.split(":", 1)[0] if ":" in t[:50] else t[:70]


def _earliest(patterns, text):
    """The index of the pattern whose match comes first in the text (ties go to the earlier pattern), or None."""
    best = None
    for k, (pat, val) in enumerate(patterns):
        m = re.search(pat, text)
        if m and (best is None or (m.start(), k) < best[0]):
            best = ((m.start(), k), val)
    return None if best is None else best[1]


def sub_rank(line):
    """Left out, then provisional, then the Type that could not be placed. A line that says deals are left out or excluded counts as the
    left-out line even when it also names a blank Type; a line that leads with 'provisional' is the provisional line."""
    t = line.strip().lstrip("-*+ ").lower()
    lead = lead_clause(line)
    if re.search(r"provisional", lead[:40]) and not re.match(r"(left out|excluded)", lead):
        return 1
    if re.search(LEFT_OUT, t):
        return 0
    v = _earliest(SUB_RANKS_PAIRS, lead)
    return len(SUB_RANKS) if v is None else v


SUB_RANKS_PAIRS = tuple((p, k) for k, (p, _) in enumerate(SUB_RANKS))


def assumption_rank(line):
    """A single rank from the meaning of the line: its lead clause (the label before a colon, else its first words) decides, by the
    pattern that appears first; the whole line is the fallback. The rank of a rule line follows its kind, not the lane it names."""
    t = line.strip().lstrip("-*+ ").lower()
    lead = lead_clause(line)
    says_out = re.search(LEFT_OUT, lead) or re.search(STRONG_OUT, t) or re.search(r"provisional", lead[:60])   # a left-out or provisional line that also says "in no quota" is still that line
    if ":" not in t[:50] and (re.search(STRONG_OUT, t) or re.search(r"provisional", lead[:60])) and not re.search(r"\b(type|name) rules?\b|deal-name rule", lead):
        return 0   # no label to go by: a line that says deals are left out, or that the review is provisional, is that line wherever it says so
    if not says_out and (re.search(LANE_NO_QUOTA, lead) or re.search(LANE_NO_QUOTA, t)):   # a line that leads with the deals left out is that line, even when it ends "so they sit in no quota"; # a lane with no quota or no deals ranks as such even when the line also names the quota
        return 2.5
    for text in (lead, t):
        if re.search(r"\b(type|name) rules?\b|deal-name rule", lead_clause(line)) and text is lead:   # a rule line ranks by its kind, after the deal type lines
            return 1.5 if re.search(r"name rule|deal-name", lead) else 1
        v = _earliest(tuple((pat, rank) for pat, rank in ASSUMPTION_RANKS), text)
        if v is not None:
            return v
    return len(ASSUMPTION_RANKS)


def rank_assumptions(lines):
    """Most important first, keeping the original order within a rank."""
    return sorted(lines, key=lambda x: (assumption_rank(x), sub_rank(x) if assumption_rank(x) == 0 else 0))


MODE = "manager"   # set by render_rep / render_manager, so wording names the rep in a manager run and says "your" in a rep run


def own(n):
    return "your own" if MODE == "rep" else "%s's own" % (n.get("rep") or "the rep")


def drop_owner_column(lines, owner):
    """In a rep's own review every deal row names the same owner, so that column only repeats the rep's name."""
    out, i = [], 0
    split = lambda ln: [c.strip() for c in ln.strip().strip("|").split("|")]
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("|") and "Owner" in split(ln) and i + 1 < len(lines) and lines[i + 1].startswith("|---"):
            j = i + 2
            while j < len(lines) and lines[j].startswith("|"):
                j += 1
            k = split(ln).index("Owner")
            rows = [split(x) for x in lines[i + 2:j]]
            if rows and all(len(x) > k and x[k] == owner for x in rows):
                for blk in lines[i:j]:
                    cells = blk.strip().strip("|").split("|")
                    del cells[k]
                    out.append("|" + "|".join(cells) + "|")
                i = j
                continue
        out.append(ln)
        i += 1
    return out


def render_rep(res, offer=False):
    global MODE
    MODE = "rep"
    if has_stop(res["quotas"]):
        return stop_page(res["quotas"], "# Pipeline review: %s, as of %s" % (res["owner"], res["asof"]), res["warnings"], res)
    out = ["# Pipeline review: %s, as of %s" % (res["owner"], res["asof"])]
    if provisional_note(res):
        out += ["", provisional_note(res)]
    for i, n in enumerate(res["quotas"]):
        out += [""] + quota_section(n, offer=offer, first=(i == 0))
    tail_at = len(out)   # book-wide blocks follow, under their own heading
    if res["warnings"]:
        out += ["", "**Also worth knowing**", ""] + ["- " + w for w in res["warnings"]]
    first, listed = [], set()
    for n in res["quotas"]:
        top = [r for r in n["airtime"]["discuss"] if r["deal_id"] not in listed][:3]
        listed.update(r["deal_id"] for r in top)
        if top:
            first.append("- %s" % (n["quota"]["label"] or n["quota"]["id"]))
            first += ["  - %s (%s): %s" % (r["name"], usd(r["amount"]), "; ".join(r["reasons"][:2]) or "see the table above")
                      for r in top]
    pdc, seen_pd = [], set()
    for n in res["quotas"]:
        for r in (n["open_book"]["past_due"]["commit"].get("deals") or [])[:3]:
            if r["deal_id"] not in seen_pd:
                seen_pd.add(r["deal_id"]); pdc.append((n["quota"]["label"] or n["quota"]["id"], r))
    if pdc:
        first += ["- Past due and still forecast Commit (not counted in the range)"]
        first += ["  - %s (%s, %s): closed or slipped? Update the close date or stage" % (r["name"], usd(r["amount"]), lab)
                  for lab, r in pdc]
    all_pd = set()   # a deal that sits in two quotas (team and own) counts once
    for n in res["quotas"]:
        all_pd.update(n["open_book"]["past_due"].get("ids") or [])
    pd_rest = len(all_pd - seen_pd)
    if pd_rest > 0 and res["quotas"]:
        first += ["- %d other past-due %s still %s: fix the close dates, because past-due deals are not counted in the range"
                  % (pd_rest, "deal" if pd_rest == 1 else "deals", "carries a date before today" if pd_rest == 1 else "carry dates before today")]
    if first:
        out += ["", "**Work first**", "", "From the discussion-time list above, by quota, largest first:"] + first
    out = drop_owner_column(out, res["owner"])
    if len(out) > tail_at and len(res["quotas"]) > 1:
        out[tail_at:tail_at] = ["", "## Across all quotas"]
    if not res["quotas"]:
        out += ["", "No quota applies to this rep in the file supplied, so there is nothing to measure against."]
    return "\n".join(out)


def render_manager(norm, qdoc, asof, movement, cfg, criteria=None, offer=False, with_lookahead=False, snapshots=None):
    global MODE
    MODE = "manager"
    team = A.analyze(norm, qdoc, asof, None, movement, cfg, criteria, with_lookahead, snapshots)
    if has_stop(team["quotas"]):
        return stop_page(team["quotas"], "# Pipeline review: team roll-up, as of %s" % asof, team["warnings"], team)
    out = ["# Pipeline review: team roll-up, as of %s" % asof]
    if provisional_note(team):
        out += ["", provisional_note(team)]
    for i, n in enumerate(team["quotas"]):
        out += [""] + quota_section(n, offer=offer, first=(i == 0))
    owners = sorted({d["owner"] for d in norm["deals"] if d["status"] == "open" and d.get("owner")})
    if team["warnings"]:
        out += ["", "## Also worth knowing", ""] + ["- " + w for w in team["warnings"]]
    reps = []
    for o in owners:
        r = A.analyze(norm, qdoc, asof, o, movement, cfg, criteria)
        reps.append((o, r))
    if reps:
        out += ["", "## By rep", "",
                "Ordered by open dollars dated inside the period. This is a coverage view, not a performance ranking.",
                ""]
        for qn in team["quotas"]:
            qid = qn["quota"]["id"]
            rows = []
            for o, r in reps:
                m_ = next((x for x in r["quotas"] if x["quota"]["id"] == qid), None)
                if m_:
                    rows.append((o, m_))
            rows = [x for x in rows if x[1]["open_book"]["in_period"]["count"] or x[1]["range"]["closed_so_far"]
                    or x[1]["open_book"]["past_due"]["count"]]
            rows.sort(key=lambda x: (-x[1]["open_book"]["in_period"]["amount"], -x[1]["open_book"]["past_due"]["amount"]))
            if not rows:
                out += ["**%s**" % (qn["quota"]["label"] or qid), "", "No rep has a deal in this quota.", ""]
                continue
            out += ["**%s**" % (qn["quota"]["label"] or qid), "",
                    "| Rep | Closed | Open in period | Commit | Past due |", "|---|---:|---:|---:|---:|"]
            for o, m_ in rows:
                pdb = m_["open_book"]["past_due"]
                out.append("| %s | %s | %s | %s | %s |" % (
                    o, usd(m_["range"]["closed_so_far"]), usd(m_["open_book"]["in_period"]["amount"]),
                    usd(m_["reliability"]["commit"]["amount"]),
                    "%s (%s)" % (plural(pdb["count"], "deal"), usd(pdb["amount"]))))
            # deals with no owner are in the roll-up but belong to no rep row, so say so
            inc = qn["quota"]["includes"]
            per = qn["quota"]["period"]
            un = [d for d in norm["deals"] if d.get("owner") is None and d.get("category") in inc]
            un_open = [d for d in un if d["status"] == "open" and d.get("close_date") and asof <= d["close_date"] <= per["end"]]
            un_pd = [d for d in un if d["status"] == "open" and d.get("close_date") and d["close_date"] < asof]
            if un_open or un_pd:
                out.append("| No owner on the deal | n/a | %s | n/a | %s |" % (
                    usd(sum(d.get("amount") or 0 for d in un_open)),
                    "%s (%s)" % (plural(len(un_pd), "deal"), usd(sum(d.get("amount") or 0 for d in un_pd)))))
            out.append("")
        out += ["Each rep's own view is available as a separate run and carries no comparison to peers."]
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--normalized", required=True)
    ap.add_argument("--quota", required=True)
    ap.add_argument("--asof", required=True)
    ap.add_argument("--mode", choices=["rep", "manager"], required=True)
    ap.add_argument("--owner")
    ap.add_argument("--movement")
    ap.add_argument("--criteria")
    ap.add_argument("--offer-criteria", action="store_true",
                    help="add the one-line offer to set up stage criteria (use on a first review only)")
    ap.add_argument("--lookahead", action="store_true",
                    help="add a look-ahead section for the window after each quota period")
    ap.add_argument("--snapshots", help="folder of saved snapshots, for the trend, slippage and Commit history checks")
    ap.add_argument("--assumptions", help="text file of the assumptions made; appended to the saved review as 'Assumptions I made'")
    ap.add_argument("--out")
    ap.add_argument("--first-pass", action="store_true", help="mark this render as the working pass for the assumptions list: it prints a DRAFT banner and must not be sent")
    ap.add_argument("--chat-out", help="also write the chat reply: the Assumptions list first, then the review (needs --assumptions)")
    a = ap.parse_args(argv)
    if a.mode == "rep" and not a.owner:
        print("rep mode needs --owner", file=sys.stderr)
        return 2
    norm = json.load(open(a.normalized, encoding="utf-8"))
    qdoc = json.load(open(a.quota, encoding="utf-8"))
    mv = json.load(open(a.movement, encoding="utf-8")) if a.movement else None
    cfg = A.cfg_load()
    crit = json.load(open(a.criteria, encoding="utf-8")) if a.criteria else None
    if a.mode == "rep":
        text = render_rep(A.analyze(norm, qdoc, a.asof, a.owner, mv, cfg, crit, a.lookahead, a.snapshots), a.offer_criteria)
    else:
        text = render_manager(norm, qdoc, a.asof, mv, cfg, crit, a.offer_criteria, a.lookahead, a.snapshots)
    saved = text
    body = ""
    if a.assumptions:
        body = "\n".join(l for l in open(a.assumptions, encoding="utf-8").read().splitlines()
                         if not l.strip().strip("*#: ").lower().startswith("assumptions i made")).strip()
        for l_ in body.splitlines():
            if len(l_.strip()) > 120:
                print("Assumption line is %d characters, over the 120 limit; shorten it so it reads as one line: %s..." % (len(l_.strip()), l_.strip()[:50]), file=sys.stderr)
        body = "\n".join(rank_assumptions([("- " + l.strip()) if not l.lstrip().startswith(("- ", "* ", "+ ")) else l for l in body.splitlines() if l.strip()]))
        if body:
            saved = text + "\n\n## Assumptions I made\n\n" + body
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(saved + "\n")
    if a.chat_out:
        with open(a.chat_out, "w", encoding="utf-8") as fh:
            fh.write(("**Assumptions I made**\n\n" + body + "\n\n" if body else "") + text + "\n")
    print(("DRAFT: not for sending. This pass is only for working out the assumptions list; send the --assumptions version.\n\n" if a.first_pass else "") + text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
