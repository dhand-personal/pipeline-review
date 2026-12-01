#!/usr/bin/env python3
"""Pipeline analysis: the number as a range, concentration, and movement.

  analyze.py --normalized n.json --quota quota.json --asof 2026-11-03 [--owner "Rep Name"]
             [--movement movement.json] [--out analysis.json] [--text]

Reads only what normalize.py, quota.py and snapshot.py produce. Every threshold is in config/thresholds.json.

The range, for one quota, counts only deals whose category the quota includes:
  closed    won deals with a closed date inside the period, up to today
  floor     closed + open deals in the period that the rep forecast as Commit
  expected  closed + open deals in the period x the win rate from this team's own closed history
  upside    floor + open deals forecast Best Case or Likely
  maximum   closed + every open deal in the period (the ceiling if all of it lands)

Open deals dated before today are PAST DUE and are never counted in the range. They are reported beside it.
Open deals dated after the period are reported as closing later. Nothing is silently dropped.
"""
from collections import Counter
import argparse
import json
import math
import random
import os
import sys
from collections import defaultdict
from datetime import date, timedelta
from statistics import median

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import quota as Q  # noqa: E402
import criteria as C  # noqa: E402
import history as H  # noqa: E402


def cfg_load():
    with open(os.path.join(HERE, "..", "config", "thresholds.json"), encoding="utf-8") as fh:
        return json.load(fh)


def stage_bounds(book, cfg):
    """Lowest and highest open-stage order. The configured open stages are used when the normalized file carries
    them; otherwise the stages that hold open deals today."""
    r = cfg.get("_stage_range")
    if r and r[1] > r[0]:
        return r[0], r[1]
    orders = [d["stage_order"] for d in book if d["status"] == "open" and d.get("stage_order") is not None]
    return (min(orders), max(orders)) if orders and max(orders) > min(orders) else None


def pl(n, word):
    return "%d %s" % (n, word if n == 1 else word + "s")


def m(x):
    return 0.0 if x is None else float(x)


def total(ds):
    return round(sum(m(d.get("amount")) for d in ds), 2)


def brief(d):
    return {"deal_id": d["deal_id"], "name": d.get("name"), "owner": d.get("owner"), "stage": d.get("stage"),
            "category": d.get("category"), "amount": d.get("amount"), "close_date": d.get("close_date"),
            "forecast": d.get("forecast_category"), "account": d.get("account")}


# ------------------------------------------------------------------ history
def history_rates(deals, includes, asof, cfg, owner=None):
    """Win rate per category from closed deals in the trailing window. Uses the rep's own history when there
    are enough closed deals, otherwise the team's, and says which. Below the minimum it returns no rate."""
    h = cfg["history"]
    start = (date.fromisoformat(asof) - timedelta(days=h["window_days"])).isoformat()
    out = {}
    for cat in includes:
        def pool(own):
            return [d for d in deals if d["status"] in ("won", "lost") and d.get("category") == cat
                    and d.get("closed_date") and start <= d["closed_date"] <= asof
                    and (own is None or d.get("owner") == own)]
        tries = ([("owner", owner)] if owner else []) + [("team", None)]
        chosen = None
        own_n = len(pool(owner)) if owner else None
        for label, own in tries:
            p = pool(own)
            won = [d for d in p if d["status"] == "won"]
            lost = [d for d in p if d["status"] == "lost"]
            dollars = total(won) + total(lost)
            if len(p) >= h["min_closed_deals"] and dollars > 0:
                chosen = {"scope": label, "n": len(p), "won": len(won), "lost": len(lost), "need": h["min_closed_deals"],
                          "rate_dollars": total(won) / dollars, "rate_count": len(won) / len(p),
                          "window_days": h["window_days"], "own_n": own_n}
                break
        if chosen is None:
            n = len(pool(None))
            chosen = {"scope": None, "n": n, "need": h["min_closed_deals"], "rate_dollars": None, "rate_count": None,
                      "reason": "only %d closed %s %s in %s; need %d"
                                % (n, cat, "deal" if n == 1 else "deals", span(h["window_days"]), h["min_closed_deals"])}
        out[cat] = chosen
    return out


# ------------------------------------------------------------------ the number
def span(days):
    return "the past year" if days == 365 else "the last %d days" % days


def pc100(x):
    """Whole percent, half up, from the unrounded ratio."""
    return int(100 * x + 0.5 + 1e-9) if x >= 0 else -int(-100 * x + 0.5 + 1e-9)


def chance_of_target(in_period, hist, includes, closed_amt, target, rng, single, status, cfg, oversized=()):
    """A model estimate of the chance closed plus won open deals reaches the target. Each open deal dated in the period
    closes independently at its lane's closed-history dollar win rate. The range comes from how uncertain that rate is
    (an 80% interval on the closed deal count), so a thin history gives a wide range. It ignores stage, forecast
    category and timing, and it is not checked against past results. Withheld, with the reason, when an input is
    missing."""
    cc = cfg.get("chance", {})
    if target is None or status["state"] != "in_progress" or closed_amt >= target:
        return None
    deals = [d for d in in_period if (d.get("amount") or 0) > 0]
    no_amount = len(in_period) - len(deals)
    if not deals or closed_amt + sum(d["amount"] for d in deals) < target:
        return None   # nothing open to model, or out of reach even if every deal closed: the takeaway already says so
    # a deal bigger than anything the team has won in the window has no win rate to borrow: the estimate leaves it out
    big_ids = {id(d) for d in oversized}
    left_out = [d for d in deals if id(d) in big_ids]
    deals = [d for d in deals if id(d) not in big_ids]
    if single and left_out and any(single["name"] == d["name"] for d in left_out):
        single = None
    if left_out and closed_amt + sum(d["amount"] for d in deals) < target:
        nm = ", ".join("%s ($%s)" % (d["name"], "{:,.0f}".format(d["amount"])) for d in left_out[:3])
        lo_amt = sum(d["amount"] for d in left_out)
        rest_need = max(target - closed_amt - lo_amt, 0)
        return {"status": "withheld", "reason": "the result depends on %s, which %s larger than anything won in the past year and so %s left out of the estimate. Closing every other open deal dated in the period would reach $%s of the $%s target. The target is reachable only if %s%s, so there is no percentage to give"
                % (nm, "is" if len(left_out) == 1 else "are", "is" if len(left_out) == 1 else "are",
                   "{:,.0f}".format(closed_amt + sum(d["amount"] for d in deals)), "{:,.0f}".format(target),
                   "the deal named above closes" if len(left_out) == 1 else "those deals all close",
                   (", and even then $%s of the other open deals would also have to close" % "{:,.0f}".format(rest_need)) if rest_need
                   else ", and nothing else would then need to close")}
    lanes = sorted({d.get("category") for d in deals})
    lack = [c for c in lanes if (hist.get(c) or {}).get("rate_dollars") is None]
    if rng.get("expected") is None or lack:
        detail = "; ".join("%s has %d closed %s, %s needed" % (c, (hist.get(c) or {}).get("n", 0),
                           "deal" if (hist.get(c) or {}).get("n", 0) == 1 else "deals", (hist.get(c) or {}).get("need", "more"))
                           for c in (lack or includes))
        return {"status": "withheld", "reason": "there is not enough closed history for %s (%s)" % (" or ".join(lack or includes), detail)}
    if len(deals) < cc.get("min_open_deals", 3):
        return {"status": "withheld", "reason": "only %d open deal%s dated in the period%s, too few for a spread" % (
            len(deals), "" if len(deals) == 1 else "s", " besides the one larger than anything won in the past year" if left_out else "")}
    z = cc.get("interval_z", 1.2816)
    bands = {}
    for c in lanes:
        p_, n_ = hist[c]["rate_dollars"], max(hist[c]["n"], 1)
        centre = (p_ + z * z / (2 * n_)) / (1 + z * z / n_)
        half = z * math.sqrt(p_ * (1 - p_) / n_ + z * z / (4 * n_ * n_)) / (1 + z * z / n_)
        bands[c] = {"rate": p_, "low": max(centre - half, 0.0), "high": min(centre + half, 1.0), "n": hist[c]["n"]}
    sims = cc.get("sims", 20000)
    r = random.Random(cc.get("seed", 2026))
    hits = {"low": 0, "mid": 0, "high": 0}
    amts = [d["amount"] for d in deals]
    cats = [d.get("category") for d in deals]
    for _ in range(sims):
        u = [r.random() for _ in deals]
        for k, key in (("low", "low"), ("mid", "rate"), ("high", "high")):
            got = closed_amt + sum(a for a, c, x in zip(amts, cats, u) if x < bands[c][key])
            hits[k] += got >= target
    return {"status": "shown", "low": hits["low"] / sims, "mid": hits["mid"] / sims, "high": hits["high"] / sims,
            "bands": bands, "open_deals": len(deals), "no_amount_deals": no_amount, "sims": sims,
            "left_out": [{"name": d["name"], "amount": d["amount"]} for d in left_out],
            "single_deal": None if not single else {"name": single["name"], "share": single["share_of_expected_open"]}}


def number_for_quota(deals, q, asof, cfg, owner=None, own_quota=True):
    start, end = q["period"]["start"], q["period"]["end"]
    includes = q["includes"]
    scope = [d for d in deals if (owner is None or d.get("owner") == owner)]
    cat_deals = [d for d in scope if d.get("category") in includes]
    uncategorized_open = [d for d in scope if d["status"] == "open" and not d.get("category")
                          and "category_excluded" not in d.get("issues", [])]   # excluded on purpose is a choice, not an open question
    excluded_open = [d for d in scope if d["status"] == "open" and not d.get("category")
                     and "category_excluded" in d.get("issues", [])]
    status = Q.period_status(q, asof)
    warn = []

    closed = [d for d in cat_deals if d["status"] == "won" and d.get("closed_date")
              and start <= d["closed_date"] <= min(asof, end)]
    closed_no_date = [d for d in cat_deals if d["status"] == "won" and not d.get("closed_date")]
    opens = [d for d in cat_deals if d["status"] == "open"]
    in_period = [d for d in opens if d.get("close_date") and asof <= d["close_date"] <= end]
    past_due = [d for d in opens if d.get("close_date") and d["close_date"] < asof]
    later = [d for d in opens if d.get("close_date") and d["close_date"] > end]
    no_date = [d for d in opens if not d.get("close_date")]

    fc = cfg["forecast"]
    commit = [d for d in in_period if d.get("forecast_category") in fc["commit_labels"]]
    upside_only = [d for d in in_period if d.get("forecast_category") in fc["upside_labels"]]
    filled = sum(1 for d in in_period if d.get("forecast_category"))
    fc_pop = round(filled / len(in_period), 6) if in_period else None
    fc_ok = fc_pop is not None and fc_pop >= fc["min_population"]

    hist = history_rates(deals, includes, asof, cfg, owner)
    exp_open, partial, no_hist = 0.0, False, []
    for c in includes:
        c_open = total([d for d in in_period if d.get("category") == c])
        r = hist[c]["rate_dollars"]
        if r is None:
            if c_open:
                partial = True
                no_hist.append({"category": c, "open_in_period": c_open, "reason": hist[c]["reason"],
                                "n": hist[c].get("n"), "need": hist[c].get("need")})
        else:
            exp_open += c_open * r
    closed_amt = total(closed)
    in_period_amt = total(in_period)
    rng = {
        "closed_so_far": closed_amt,
        "floor": round(closed_amt + total(commit), 2) if fc_ok else None,
        "expected": None if (in_period_amt > 0 and all(
            hist[c]["rate_dollars"] is None for c in includes if total([d for d in in_period if d.get("category") == c])))
        else round(closed_amt + exp_open, 2),
        "expected_leaves_out": [x["category"] for x in no_hist],
        "expected_leaves_out_detail": no_hist,
        "expected_categories": [c for c in includes if hist[c]["rate_dollars"] is not None
                                and total([d for d in in_period if d.get("category") == c])],
        "upside": round(closed_amt + total(commit) + total(upside_only), 2) if fc_ok else None,
        "maximum": round(closed_amt + in_period_amt, 2)}
    # oversized: open in-period deals bigger than any deal won in the window, once there are enough wins to say
    won_pool = [d for d in closed_pool(deals, includes, asof, cfg) if d["status"] == "won" and d.get("amount")]
    oversized, biggest_won = [], None
    if len(won_pool) >= cfg["history"].get("outlier_min_won", 5):
        biggest_won = max(d["amount"] for d in won_pool)
        oversized = [d for d in in_period if (d.get("amount") or 0) > biggest_won]
    rng["expected_without_oversized"] = None
    if oversized and rng["expected"] is not None:
        cut = sum((d.get("amount") or 0) * (hist[d.get("category")]["rate_dollars"] or 0) for d in oversized)
        rng["expected_without_oversized"] = round(rng["expected"] - cut, 2)
    # the CRM's own stage probability, as a comparison only
    def prob(d):
        try:
            v = float(d.get("probability"))
        except (TypeError, ValueError):
            return None
        return v
    rng["crm_weighted"] = None
    pfilled = [d for d in in_period if prob(d) is not None]
    if in_period and len(pfilled) / len(in_period) >= fc["min_population"]:
        scale = 100.0 if max(prob(d) for d in pfilled) > 1 else 1.0
        rng["crm_weighted"] = round(closed_amt + sum(m(d.get("amount")) * prob(d) / scale for d in pfilled), 2)
    single = None
    if (len(in_period) == 1 or len(in_period) >= 3) and rng["expected"] is not None and rng["expected"] - closed_amt > 0:
        contrib = sorted((((d.get("amount") or 0) * (hist[d.get("category")]["rate_dollars"] or 0), d) for d in in_period),
                         key=lambda t: t[0])
        top_c, top_d = contrib[-1]
        share = top_c / (rng["expected"] - closed_amt)
        if share >= cfg["concentration"].get("expected_single_deal_share", 0.5):
            single = {"name": top_d["name"], "amount": top_d.get("amount"), "contribution": round(top_c, 2),
                      "share_of_expected_open": round(share, 6),
                      "expected_without": round(rng["expected"] - top_c, 2)}
    if not in_period:
        rng["floor"] = rng["expected"] = rng["upside"] = closed_amt
    if rng["expected"] is None:
        warn.append("Expected is not shown: %s." % "; ".join(
            hist[c]["reason"] for c in includes
            if hist[c].get("reason") and total([d for d in in_period if d.get("category") == c])))
    elif partial:
        warn.append("Expected leaves out %s: not enough closed history." % ", ".join(
            "%s (%s closed %s%s%s)" % (x["category"], hist[x["category"]].get("n", 0), "deal" if hist[x["category"]].get("n", 0) == 1 else "deals",
                                       {"owner": ", your own history", "team": ", team history"}.get(hist[x["category"]].get("scope"), ""),
                                       ", %s needed" % hist[x["category"]]["need"] if hist[x["category"]].get("need") else "")
            for x in no_hist))
    if not fc_ok and in_period:
        warn.append("Floor and upside are not shown: the forecast category is filled on %s of the open deals "
                    "in the period, and they need %d%%." % ("none" if fc_pop is None else "%d%%" % round(fc_pop * 100),
                                                     round(fc["min_population"] * 100)))

    target = None
    gap = {"basis": None}
    if own_quota:
        target = Q.target_dollars(q)
        remaining = round(max(target - closed_amt, 0), 2)
        need_rate = round(remaining / in_period_amt, 4) if in_period_amt > 0 and remaining > 0 else None
        gap = {"target": target, "kind": q.get("kind", "dollars"), "attainment_pct": round(100 * closed_amt / target, 1),
               "remaining": remaining, "met": remaining == 0,
               "expected_vs_target": None if rng["expected"] is None else round(rng["expected"] - target, 2),
               "coverage_open_to_remaining": round(in_period_amt / remaining, 2) if remaining > 0 else None,
               "what_has_to_be_true": {
                   "win_rate_needed_on_open": need_rate,
                   "historical_win_rate_dollars": hist[includes[0]]["rate_dollars"] if len(includes) == 1 else None,
                   "historical_n": hist[includes[0]]["n"] if len(includes) == 1 else None,
                   "reachable_from_current_pipeline": None if need_rate is None and remaining > 0
                   else (remaining == 0 or need_rate <= 1.0),
                   "elapsed_pct": status["pct_elapsed"],
                   "attainment_pct": round(100 * closed_amt / target, 1)}}
        if remaining > 0 and in_period_amt == 0:
            gap["what_has_to_be_true"]["note"] = "No open deals are dated inside the period; the gap needs new pipeline."
        elif need_rate is not None and need_rate > 1.0:
            gap["what_has_to_be_true"]["note"] = ("Even if every open deal dated in the period closed, the target would still be out of reach.")
    else:
        gap = {"basis": "team quota; no personal quota supplied, so no gap is computed for this owner"}

    if status["state"] != "in_progress":
        warn.append("The quota period %s (%s to %s). Confirm this is the period you meant."
                    % ("has not started" if status["state"] == "not_started" else "has ended", start, end))
    opens_amt = total(opens)
    pd_share_dollars = round(total(past_due) / opens_amt, 6) if opens_amt else None
    pd_share_count = round(len(past_due) / len(opens), 3) if opens else None
    book_flag = (pd_share_count is not None and
                 max(pd_share_count, pd_share_dollars or 0) > cfg["book"]["past_due_share_warning"])
    pd_commit = [d for d in past_due if d.get("forecast_category") in fc["commit_labels"]]
    pd_best = [d for d in past_due if d.get("forecast_category") in fc["upside_labels"]]
    pd_oldest = min((d["close_date"] for d in past_due), default=None)
    if book_flag:
        bc = "" if not pd_best else ", and %d %s forecast Best Case" % (len(pd_best), "is" if len(pd_best) == 1 else "are")
        warn.append("Book-level finding: %d of %s (%s of open dollars) %s past due, the oldest dated %s%s. "
                    "Close dates in this book are out of date. %s left out of the range and not "
                    "listed one by one."
                    % (len(past_due), "%d open %s" % (len(opens), "deal" if len(opens) == 1 else "deals"),
                       "%d%%" % pc100((pd_share_dollars or 0)), "is" if len(past_due) == 1 else "are", pd_oldest, bc,
                       "It is" if len(past_due) == 1 else "They are"))
    if pd_commit:
        warn.append("%s: %s past due %s still forecast Commit (%s, oldest close date %s). %s not counted in the range. "
                    "Check whether each one closed or slipped."
                    % (q.get("label") or q["id"], len(pd_commit), "deal is" if len(pd_commit) == 1 else "deals are", "${:,.0f}".format(total(pd_commit)),
                       min(d["close_date"] for d in pd_commit), "It is" if len(pd_commit) == 1 else "They are"))
    no_deals = not any(d.get("category") in includes for d in deals)
    if no_deals:
        warn.append("No deal in this book is mapped to %s. If those deals exist, the deal type or pipeline mapping "
                    "needs a rule for them; the Type list may have no such value." % "/".join(includes))
    # same denominator in every quota: all open deals in scope, whatever lane they sit in
    total_open_incl_uncat = len([d for d in scope if d["status"] == "open"])
    unc_share = len(uncategorized_open) / total_open_incl_uncat if total_open_incl_uncat else 0
    if unc_share >= cfg["book"]["uncategorized_share_stop"]:
        warn.append("STOP AND ASK: %d of %d open %s no usable deal type, so %s in no quota. Ask how "
                    "to treat them before relying on this range."
                    % (len(uncategorized_open), total_open_incl_uncat,
                       "deal has" if total_open_incl_uncat == 1 else "deals have",
                       "it is" if len(uncategorized_open) == 1 else "they are"))
    if q.get("kind") == "retention_pct" and q.get("base") and cat_deals and own_quota:
        seen_amt = total([d for d in cat_deals if d["status"] == "open" or (d["status"] == "won" and d.get("closed_date")
                                                                       and d["closed_date"] >= (date.fromisoformat(asof) - timedelta(days=365)).isoformat())])
        mult = cfg["book"].get("retention_base_multiple", 10)
        if seen_amt and q["base"] > mult * seen_amt:
            warn.append("The retention base (%s) is more than %dx the renewal dollars in this data (%s open or won in the past "
                        "year). The base may be on a different basis, or most renewals are not in this source. The percentage "
                        "against target is not reliable until that is settled." % ("${:,.0f}".format(q["base"]), mult, "${:,.0f}".format(seen_amt)))
    if closed_no_date:
        warn.append("%d won deals have no closed date and were not counted as closed." % len(closed_no_date))
    amt_missing = [d for d in in_period if d.get("amount") is None]
    if amt_missing:
        warn.append("%s in the period %s no amount, so %s no dollars to any figure here until an amount is entered."
                    % (pl(len(amt_missing), "open deal"), "has" if len(amt_missing) == 1 else "have",
                       "it adds" if len(amt_missing) == 1 else "they add"))

    return {
        "quota": {"id": q["id"], "label": q.get("label"), "owner": q.get("owner"), "includes": includes,
                  "period": q["period"], "kind": q.get("kind", "dollars"),
                  "target_raw": q.get("target"), "base": q.get("base")},
        "asof": asof, "rep": owner, "period_status": status, "range": rng, "gap": gap, "history": hist, "book_flag": book_flag,
        "chance": chance_of_target(in_period, hist, includes, closed_amt, target, rng, single, status, cfg, oversized),
        "oversized": {"count": len(oversized), "amount": total(oversized), "biggest_won": biggest_won,
                      "deals": [brief(d) for d in oversized[:5]]},
        "no_deals_mapped": no_deals, "single_deal": single,
        "defaulted": {"count": len([d for d in cat_deals if "category_defaulted" in d.get("issues", [])]),
                      "amount": total([d for d in cat_deals if "category_defaulted" in d.get("issues", [])]),
                      "as": sorted({d["category"] for d in cat_deals if "category_defaulted" in d.get("issues", [])})},
        "open_book": {"in_period": {"count": len(in_period), "amount": in_period_amt},
                      "past_due": {"count": len(past_due), "amount": total(past_due), "ids": [d["deal_id"] for d in past_due],
                                   "oldest_close_date": pd_oldest,
                                   "commit": {"count": len(pd_commit), "amount": total(pd_commit),
                                              "deals": [brief(d) for d in sorted(pd_commit, key=lambda d: -m(d.get("amount")))[:5]]},
                                   "best_case": {"count": len(pd_best), "amount": total(pd_best)},
                                   "commit_or_best_case": sum(1 for d in past_due
                                                              if d.get("forecast_category") in
                                                              fc["commit_labels"] + fc["upside_labels"]),
                                   "share_of_open_dollars": pd_share_dollars, "share_of_open_deals": pd_share_count},
                      "closes_after_period": {"count": len(later), "amount": total(later)},
                      "no_close_date": {"count": len(no_date), "amount": total(no_date)},
                      "uncategorized_open_not_in_any_quota": {"count": len(uncategorized_open),
                                                              "amount": total(uncategorized_open)},
                      "left_out_by_choice": {"count": len(excluded_open), "amount": total(excluded_open)}},
        "forecast_population_in_period": fc_pop,
        "_in_period": in_period, "_opens": opens, "_hist": hist, "_remaining": gap.get("remaining") if own_quota else None,
        "warnings": warn}


# ------------------------------------------------------------------ concentration
def concentration(in_period, remaining, hist, cfg):
    c = cfg["concentration"]
    ds = sorted(in_period, key=lambda d: -m(d.get("amount")))
    amt = total(ds)
    out = {"deals": len(ds), "open_in_period": amt, "warnings": []}
    if len(ds) < c["min_deals"]:
        if ds:
            out["warnings"].append("Only %d open deal%s dated inside the period, so this shows dependence on a few "
                                   "deals, not a pattern." % (len(ds), " is" if len(ds) == 1 else "s are"))
    cum, shares = 0.0, {}
    for n in c["top_n"]:
        top = sum(m(d.get("amount")) for d in ds[:n])
        shares["top_%d" % n] = {"amount": round(top, 2), "share": round(top / amt, 6) if amt else None}
    out["shares"] = shares
    if remaining is None:
        out["deals_needed_to_cover_gap"] = None
    elif remaining == 0:
        out["deals_needed_to_cover_gap"] = 0
    else:
        k = 0
        for d in ds:
            cum += m(d.get("amount"))
            k += 1
            if cum >= remaining:
                break
        out["deals_needed_to_cover_gap"] = k if cum >= remaining else None
        if cum < remaining and ds:
            out["warnings"].append("Even if every open deal in the period closed, the gap is not covered.")
    top = []
    for d in ds[:c["top_n"][-1]]:
        r = (hist.get(d.get("category")) or {}).get("rate_dollars")
        top.append(dict(brief(d), expected_impact=None if r is None else round(m(d.get("amount")) * r, 2)))
    out["top_deals"] = top
    by_owner, by_account = defaultdict(float), defaultdict(float)
    for d in ds:
        by_owner[d.get("owner") or "(no owner)"] += m(d.get("amount"))
        if d.get("account"):
            by_account[d["account"]] += m(d.get("amount"))
    out["by_owner"] = [{"owner": k, "amount": round(v, 2), "share": round(v / amt, 6) if amt else None}
                       for k, v in sorted(by_owner.items(), key=lambda kv: -kv[1])]
    out["by_account"] = [{"account": k, "amount": round(v, 2), "share": round(v / amt, 6) if amt else None}
                         for k, v in sorted(by_account.items(), key=lambda kv: -kv[1])[:5]]
    return out


# ------------------------------------------------------------------ forecast reliability
def reliability(in_period, hist, mv, q, owner, asof, cfg, book):
    """How far the Commit call can be trusted. Two parts: hygiene of the deals called Commit today, and what
    happened to last snapshot's Commit deals. A check that cannot be measured says so; it is never scored green."""
    fc, rc = cfg["forecast"], cfg["reliability"]
    includes = q["includes"]
    commit = [d for d in in_period if d.get("forecast_category") in fc["commit_labels"]]
    open_amt = total(in_period)
    out = {"commit": {"count": len(commit), "amount": total(commit),
                      "share_of_open_dollars": round(total(commit) / open_amt, 6) if open_amt else None},
           "checks": {}, "slippage": None, "warnings": []}
    if len(includes) == 1 and hist.get(includes[0], {}).get("rate_dollars") is not None:
        out["commit"]["historical_win_rate_dollars"] = hist[includes[0]]["rate_dollars"]
        out["commit"]["historical_n"] = hist[includes[0]]["n"]

    def pop(field):
        return round(sum(1 for d in in_period if d.get(field)) / len(in_period), 3) if in_period else None

    def check(name, failing, measurable, why=None):
        ex = sorted(failing, key=lambda d: -m(d.get("amount")))[:rc["example_deals"]]
        out["checks"][name] = {"measurable": measurable, "reason": None if measurable else why,
                               "failing": len(failing) if measurable else None,
                               "amount": total(failing) if measurable else None, "of": len(commit),
                               "examples": [brief(d) for d in ex] if measurable else []}

    sb = stage_bounds(book, cfg)
    if sb:
        lo, hi = sb
        early = [d for d in commit if d.get("stage_order") is not None
                 and (d["stage_order"] - lo) / (hi - lo) < rc["early_stage_position"]]
        check("early_stage", early, True)
    else:
        check("early_stage", [], False, "stage order is not available or the book has one stage")
    for name, field, test in (
            ("no_next_step", "next_step", lambda d: not d.get("next_step")),
            ("stale_activity", "last_activity_date",
             lambda d: not d.get("last_activity_date")
             or (date.fromisoformat(asof) - date.fromisoformat(d["last_activity_date"])).days > rc["stale_activity_days"])):
        p = pop(field)
        if field in (cfg.get("_absent") or []):
            check(name, [], False, "the data has no %s field, so it is not in this data" % field.replace("_", " "))
        elif p is None or p < rc["min_population"]:
            check(name, [], False, "%s is filled on %s of the open deals in the period (need %d%%)"
                  % (field.replace("_", " "), "none" if not p else "%d%%" % pc100(p), pc100(rc["min_population"])))
        else:
            check(name, [d for d in commit if test(d)], True)
    if mv and mv.get("available"):
        repeat = {r["deal_id"] for r in mv.get("pushed", []) if (r.get("push_count") or 0) >= cfg["movement"]["repeat_push_min"]}
        check("repeat_pushed", [d for d in commit if d["deal_id"] in repeat], True)
    else:
        check("repeat_pushed", [], False, "push history is unknown: %s" % ((mv or {}).get("reason") or "no snapshot comparison was supplied").rstrip("."))
    measured = [c for c in out["checks"].values() if c["measurable"]]
    if commit and not measured:
        out["warnings"].append("None of the Commit hygiene checks could be measured on this data.")
    out["commit"]["checks_measured"] = len(measured)
    if mv and mv.get("available"):
        rows = [r for r in mv.get("commit_outcomes", []) if r.get("category") in includes
                and (owner is None or r.get("owner") == owner)]
        by = {}
        for r in rows:
            b = by.setdefault(r["outcome"], {"count": 0, "amount": 0.0})
            b["count"] += 1
            b["amount"] = round(b["amount"] + m(r.get("prev_amount")), 2)
        prev_amt = round(sum(m(r.get("prev_amount")) for r in rows), 2)
        pushed = [r for r in rows if r.get("pushed")]
        sl = {"since": mv["prev_asof"], "commit_then": {"count": len(rows), "amount": prev_amt}, "outcomes": by,
              "pushed_while_commit": {"count": len(pushed), "amount": round(sum(m(r.get("prev_amount")) for r in pushed), 2)},
              "landed_rate_dollars": None}
        # only deals that reached their close date, or closed, can say how Commit landed
        due = [r for r in rows if r["outcome"] in ("won", "lost") or (r.get("prev_close_date") and r["prev_close_date"] <= asof)]
        due_amt = round(sum(m(r.get("prev_amount")) for r in due), 2)
        sl["due"] = {"count": len(due), "amount": due_amt}
        stale = [r for r in rows if r["outcome"] in ("won", "lost") and r.get("closed_date") and r["closed_date"] < mv["prev_asof"]]
        sl["stale_in_prev_snapshot"] = len(stale)
        if len(due) >= rc["min_commit_deals_for_rate"] and due_amt > 0:
            won_due = round(sum(m(r.get("prev_amount")) for r in due if r["outcome"] == "won"), 2)
            sl["landed_rate_dollars"] = round(won_due / due_amt, 6)
        else:
            sl["reason"] = ("only %d of last time's %d Commit deal%s %s reached %s close date or closed; need %d before "
                            "showing a rate" % (len(due), len(rows), "" if len(rows) == 1 else "s", "has" if len(due) == 1 else "have",
                                                 "its" if len(due) == 1 else "their", rc["min_commit_deals_for_rate"]))
        out["slippage"] = sl
    return out


# ------------------------------------------------------------------ airtime triage
def flag_context(in_period, mv, asof, cfg, book, crit_fail=None):
    """Per-deal data flags shared by airtime triage and themes. A flag that depends on a field only exists when
    that field is filled on enough of the open in-period deals."""
    rc, ac, fc = cfg["reliability"], cfg["airtime"], cfg["forecast"]
    sb = stage_bounds(book, cfg)
    pos_ok = sb is not None

    def stage_pos(d):
        if not pos_ok or d.get("stage_order") is None:
            return None
        return (d["stage_order"] - sb[0]) / (sb[1] - sb[0])

    def pop(field):
        return sum(1 for d in in_period if d.get(field)) / len(in_period) if in_period else 0
    ns_ok, act_ok = pop("next_step") >= rc["min_population"], pop("last_activity_date") >= rc["min_population"]
    pushed = {r["deal_id"]: r.get("push_count") or 0 for r in ((mv or {}).get("pushed") or [])}
    today = date.fromisoformat(asof)

    def fx(d):
        pos = stage_pos(d)
        days = (date.fromisoformat(d["close_date"]) - today).days
        commit = d.get("forecast_category") in fc["commit_labels"]
        upside = d.get("forecast_category") in fc["upside_labels"]
        flags = []
        if commit and pos is not None and pos < rc["early_stage_position"]:
            flags.append("Commit in an early stage")
        if ns_ok and not d.get("next_step"):
            flags.append("no next step recorded")
        if act_ok:
            if not d.get("last_activity_date"):
                flags.append("no activity recorded")
            else:
                idle = (today - date.fromisoformat(d["last_activity_date"])).days
                if idle > rc["stale_activity_days"]:
                    flags.append("no activity since %s" % d["last_activity_date"] if idle > 365 else "no activity in %d days" % idle)
        if pushed.get(d["deal_id"], 0) >= cfg["movement"]["repeat_push_min"]:
            flags.append("pushed %d times" % pushed[d["deal_id"]])
        elif d["deal_id"] in pushed:
            flags.append("close date pushed since last snapshot")
        if pos is not None and pos < rc["early_stage_position"] and days <= ac["close_soon_days"] and not commit:
            flags.append("closes in %d days from an early stage" % days)
        miss = (crit_fail or {}).get(d["deal_id"])
        if miss:
            flags.append("fails stage criterion: %s%s" % (miss[0], "" if len(miss) == 1 else " (+%d more)" % (len(miss) - 1)))
        return {"pos": pos, "days": days, "commit": commit, "upside": upside, "flags": flags,
                "late_uncalled": pos is not None and pos >= rc["early_stage_position"] and not commit}
    return fx


def airtime(in_period, hist, mv, q, remaining, asof, cfg, book, crit_fail=None, single=None):
    """Which few deals earn discussion time. A deal is discussed only when it is big enough, uncertain, and
    something a manager or rep can still change. Every deal lands in one tier and carries the reasons, so the list
    can be checked against the data. Ranked by dollars; no deal is ranked by who owns it."""
    fc, rc, ac = cfg["forecast"], cfg["reliability"], cfg["airtime"]
    open_amt = total(in_period)
    out = {"criteria": {}, "discuss": [], "confirm": [], "skipped": {"count": 0, "amount": 0.0, "reasons": {}}}
    if not in_period:
        return out
    base_amt, base_note = open_amt, ""
    top_amt = max((m(d.get("amount")) for d in in_period), default=0)
    dominant = bool(single) and abs(m(single.get("amount")) - top_amt) < 0.005   # the same deal that carries half of Expected
    if open_amt and (top_amt / open_amt >= ac.get("outlier_share_of_open", 0.5) or dominant) and len(in_period) > 1:
        base_amt, base_note = open_amt - top_amt, " (leaving out the largest deal, %d%% of open dollars)" % pc100(top_amt / open_amt)
    open_floor = ac["big_share_of_open"] * base_amt
    if remaining and remaining > 0:
        # the lower of the two, so a gap far larger than the pipeline cannot make every deal look small
        floor_amt = min(ac["big_share_of_gap"] * remaining, open_floor)
        basis = ("the lower of %d%% of the remaining gap and %d%% of open in-period dollars%s"
                 % (pc100(ac["big_share_of_gap"]), pc100(ac["big_share_of_open"]), base_note))
    else:
        floor_amt, basis = open_floor, "%d%% of open in-period dollars%s" % (pc100(ac["big_share_of_open"]), base_note)
    out["criteria"] = {"big_enough_is": round(floor_amt, 2), "big_enough_basis": basis,
                       "min_days_to_close": ac["min_days_to_close"], "max_discuss": ac["max_discuss"]}
    flag_fx = flag_context(in_period, mv, asof, cfg, book, crit_fail)
    for d in in_period:
        f = flag_fx(d)
        pos, days, commit, upside = f["pos"], f["days"], f["commit"], f["upside"]
        flags, late_uncalled = f["flags"], f["late_uncalled"]
        reasons = list(flags)
        if late_uncalled:
            reasons.append("at the halfway stage or later, forecast %s" % (d.get("forecast_category") or "not set"))
        elif upside:
            reasons.append("forecast %s" % d.get("forecast_category"))
        # a Commit deal with no failing measured check is settled: confirm in one line, do not discuss
        uncertain = bool(flags) or late_uncalled or upside
        row = dict(brief(d), reasons=reasons, days_to_close=days,
                   stage_position=None if pos is None else round(pos, 2))
        skip = None
        if m(d.get("amount")) < floor_amt:
            skip = "below the size threshold"
        elif commit and not flags:
            out["confirm"].append(row)
            continue
        elif not uncertain:
            skip = "not uncertain on the data"
        elif days < ac["min_days_to_close"]:
            skip = "closes in under %d days" % ac["min_days_to_close"]
        elif pos is not None and pos < rc["early_stage_position"] and not any(
                f.startswith(("no next", "no activity", "pushed", "close date", "closes in", "fails stage")) for f in flags):
            skip = "early stage with nothing to act on"
        if skip:
            sk = out["skipped"]
            sk["count"] += 1
            sk["amount"] = round(sk["amount"] + m(d.get("amount")), 2)
            sk["reasons"][skip] = sk["reasons"].get(skip, 0) + 1
        else:
            out["discuss"].append(row)
    out["discuss"].sort(key=lambda r: (-m(r.get("amount")), r.get("close_date") or ""))
    out["confirm"].sort(key=lambda r: -m(r.get("amount")))
    extra = out["discuss"][ac["max_discuss"]:]
    out["discuss"] = out["discuss"][:ac["max_discuss"]]
    if extra:
        out["beyond_limit"] = {"count": len(extra), "amount": total(extra)}
    out["discuss_share_of_open"] = round(total(out["discuss"]) / open_amt, 6) if open_amt else None
    return out


# ------------------------------------------------------------------ pipeline shape
def closed_pool(deals, includes, asof, cfg):
    start = (date.fromisoformat(asof) - timedelta(days=cfg["history"]["window_days"])).isoformat()
    return [d for d in deals if d["status"] in ("won", "lost") and d.get("category") in includes
            and d.get("closed_date") and start <= d["closed_date"] <= asof]


def pipeline_shape(in_period, deals, q, remaining, asof, cfg, book, rep=False):
    """What the open pipeline looks like: where it sits in the process, when it is dated, how big, how old.
    Each part is compared with the team's own closed history when there is enough of it."""
    sc, rc, hc = cfg["shape"], cfg["reliability"], cfg["history"]
    includes, end = q["includes"], q["period"]["end"]
    amt = total(in_period)
    out = {"deals": len(in_period), "amount": amt, "stages": [], "timing": None, "size": None, "age": None,
           "notes": []}
    if not in_period:
        return out
    # stage
    sb = stage_bounds(book, cfg)
    by_stage = {}
    for d in in_period:
        k = (d.get("stage_order"), d.get("stage"))
        b = by_stage.setdefault(k, {"stage": d.get("stage"), "order": d.get("stage_order"), "count": 0, "amount": 0.0})
        b["count"] += 1
        b["amount"] = round(b["amount"] + m(d.get("amount")), 2)
    rows = sorted(by_stage.values(), key=lambda r: (r["order"] is None, r["order"] or 0))
    for r in rows:
        r["share"] = round(r["amount"] / amt, 6) if amt else None
    out["stages"] = rows
    if sb:
        lo, hi = sb
        late = [d for d in in_period if d.get("stage_order") is not None
                and (d["stage_order"] - lo) / (hi - lo) >= rc["early_stage_position"]]
        out["late_stage"] = {"count": len(late), "amount": total(late), "share": round(total(late) / amt, 6) if amt else None,
                             "coverage_of_remaining": round(total(late) / remaining, 2) if remaining else None}
    else:
        out["late_stage"] = None
        out["notes"].append("Stage order is not available, so late-stage share is not computed.")
    # timing
    months = {}
    for d in in_period:
        b = months.setdefault(d["close_date"][:7], {"month": d["close_date"][:7], "count": 0, "amount": 0.0})
        b["count"] += 1
        b["amount"] = round(b["amount"] + m(d.get("amount")), 2)
    for b in months.values():
        b["share"] = round(b["amount"] / amt, 6) if amt else None
    cut = (date.fromisoformat(end) - timedelta(days=sc["back_loaded_days"])).isoformat()
    tail = [d for d in in_period if d["close_date"] > cut]
    tail_share = round(total(tail) / amt, 6) if amt else None
    out["timing"] = {"by_month": [months[k] for k in sorted(months)],
                     "last_window": {"days": sc["back_loaded_days"], "count": len(tail), "amount": total(tail),
                                     "share": tail_share},
                     "back_loaded": bool(tail_share is not None and len(in_period) >= sc["min_deals"]
                                         and tail_share >= sc["back_loaded_share"])}
    # size against closed history
    won = [d for d in closed_pool(deals, includes, asof, cfg) if d["status"] == "won" and d.get("amount") is not None]
    sizes = [d["amount"] for d in in_period if d.get("amount") is not None]   # a blank amount is not a zero
    zero_n = sum(1 for d in in_period if d.get("amount") == 0)   # a real zero stays in the median, and the review says so
    if len(won) >= hc["min_closed_deals"]:
        big = max(m(d["amount"]) for d in won)
        over = [d for d in in_period if m(d.get("amount")) > big]
        out["size"] = {"measurable": True, "window_days": hc["window_days"], "won_n": len(won), "median_won": round(median(m(d["amount"]) for d in won), 2),
                       "largest_won": big, "median_open": round(median(sizes), 2) if sizes else None, "median_open_zero": zero_n, "median_open_n": len(sizes),
                       "larger_than_any_won": {"count": len(over), "amount": total(over)}}
    else:
        out["size"] = {"measurable": False, "reason": "only %s in %s; need %d"
                       % (pl(len(won), "won deal"), span(hc["window_days"]), hc["min_closed_deals"]), "median_open": round(median(sizes), 2) if sizes else None, "median_open_zero": zero_n}
    # age against closed cycle
    today = date.fromisoformat(asof)
    cyc = [(date.fromisoformat(d["closed_date"]) - date.fromisoformat(d["created_date"])).days for d in won
           if d.get("created_date") and d.get("closed_date")]
    backwards_share = created_after_close_share(book)
    bk_pairs = [d for d in book if d["status"] == "won" and d.get("created_date") and d.get("closed_date")]
    cyc = [x for x in cyc if x >= 0]
    pop = sum(1 for d in in_period if d.get("created_date")) / len(in_period)
    if backwards_share >= hc.get("max_created_after_close_share", 0.2):
        out["age"] = {"measurable": False,
                      "reason": "the created date is after the close date on %d%% of %s (%d of %d), so deal age cannot be measured"
                                % (round(backwards_share * 100), "the team's won deals" if rep else "won deals", round(backwards_share * len(bk_pairs)), len(bk_pairs))}
    elif len(cyc) >= hc["min_closed_deals"] and pop >= rc["min_population"]:
        med = median(cyc)
        old = [d for d in in_period if d.get("created_date")
               and (today - date.fromisoformat(d["created_date"][:10])).days > sc["age_multiple"] * med]
        out["age"] = {"measurable": True, "median_won_cycle_days": med, "multiple": sc["age_multiple"],
                      "older_than_multiple": {"count": len(old), "amount": total(old)}}
    else:
        out["age"] = {"measurable": False,
                      "reason": ("created date is not filled on enough open deals" if pop < rc["min_population"]
                                 else "only %s with created and closed dates; need %d" % (pl(len(cyc), "won deal"), hc["min_closed_deals"]))}
    return out


# ------------------------------------------------------------------ themes across deals
FLAG_KEYS = (("Commit in an early", "Commit in an early stage"), ("no next step", "No next step recorded"),
             ("no activity", "No recent activity"), ("pushed", "Pushed more than once"),
             ("close date pushed", "Close date pushed since last snapshot"), ("closes in", "Closing soon from an early stage"),
             ("fails stage", "Fails a stage exit criterion"))


def themes(in_period, deals, q, owner, mv, asof, cfg, book, crit_fail=None):
    """Patterns shared across deals, from structured fields only. Association, not cause. Anything in call and
    email content is outside this module and goes through unified-communication."""
    tc = cfg["themes"]
    includes = q["includes"]
    out = {"flag_clusters": [], "lost_reasons": None, "win_rate_by_source": None,
           "text_themes": "This review does not read calls, emails or notes. Pull the history for the deals you plan to "
                          "discuss (the unified-communication skill does that when it is installed)."}
    fx = flag_context(in_period, mv, asof, cfg, book, crit_fail)
    flagged = {}
    for d in in_period:
        for f in fx(d)["flags"]:
            label = next((lab for pre, lab in FLAG_KEYS if f.startswith(pre)), f)
            flagged.setdefault(label, []).append(d)
    attrs = [("source", "Lead source", lambda d: d.get("source")), ("stage", "Stage", lambda d: d.get("stage")),
             ("month", "Close month", lambda d: d["close_date"][:7])]
    if owner is None:
        attrs.append(("owner", "Owner", lambda d: d.get("owner")))
    n_all = len(in_period)
    for label, ds in flagged.items():
        if len(ds) < tc["cluster_min_flagged"]:
            continue
        for key, aname, get in attrs:
            vals = {}
            for d in ds:
                v = get(d)
                if v:
                    vals.setdefault(v, []).append(d)
            for v, grp in vals.items():
                share_f = len(grp) / len(ds)
                share_all = sum(1 for d in in_period if get(d) == v) / n_all
                if len(grp) >= tc["cluster_min_deals"] and share_f >= tc["cluster_share"] \
                        and (share_f / share_all) >= tc["cluster_lift"]:
                    out["flag_clusters"].append({"flag": label, "attribute": aname, "value": v, "deals": len(grp),
                                                 "of_flagged": len(ds), "amount": total(grp),
                                                 "share_of_flagged": round(share_f, 6),
                                                 "share_of_all_in_period": round(share_all, 6)})
    out["flag_clusters"].sort(key=lambda r: -r["amount"])
    out["flag_clusters"] = out["flag_clusters"][:tc["max_clusters"]]
    closed = closed_pool(deals, includes, asof, cfg)
    lost = [d for d in closed if d["status"] == "lost"]
    have = [d for d in lost if d.get("lost_reason")]
    if not any(d.get("lost_reason") for d in book):
        out["lost_reasons"] = {"measurable": False, "reason": "no deal in this data carries a lost reason"}
    elif len(lost) >= tc["min_slice_n"] and len(have) / len(lost) >= cfg["reliability"]["min_population"]:
        by = {}
        for d in have:
            b = by.setdefault(d["lost_reason"], {"reason": d["lost_reason"], "count": 0, "amount": 0.0})
            b["count"] += 1
            b["amount"] = round(b["amount"] + m(d.get("amount")), 2)
        rows = sorted(by.values(), key=lambda r: (-r["count"], -r["amount"]))[:tc["max_reasons"]]
        for r in rows:
            r["share"] = round(r["count"] / len(have), 6)
        out["lost_reasons"] = {"measurable": True, "lost_n": len(lost), "with_reason": len(have), "top": rows}
    else:
        out["lost_reasons"] = {"measurable": False,
                               "reason": (("only %s in %s; need %d" % (pl(len(lost), "lost deal"), span(cfg["history"]["window_days"]), tc["min_slice_n"])
                                           if lost else "no lost deals in %s; need %d" % (span(cfg["history"]["window_days"]), tc["min_slice_n"]))
                                          if len(lost) < tc["min_slice_n"] else
                                          "the lost reason is filled on %d of %d lost deals" % (len(have), len(lost)))}
    if not any(d.get("source") for d in book):
        out["win_rate_by_source"] = {"measurable": False, "reason": "no deal in this data carries a lead source"}
    elif len(closed) >= cfg["history"]["min_closed_deals"]:
        def rate(ds):
            w = total([d for d in ds if d["status"] == "won"])
            t = total(ds)
            return round(w / t, 6) if t else None
        overall = rate(closed)
        groups, small = {}, 0
        for d in closed:
            groups.setdefault(d.get("source"), []).append(d)
        rows = []
        for k, ds in groups.items():
            if k is None or len(ds) < tc["min_slice_n"]:
                small += len(ds) > 0
                continue
            r = rate(ds)
            rows.append({"source": k, "n": len(ds), "rate_dollars": r,
                         "vs_overall_points": None if r is None or overall is None else pc100((r - overall))})
        rows.sort(key=lambda r: (r["vs_overall_points"] is None, -(r["vs_overall_points"] or 0)))
        out["win_rate_by_source"] = {"measurable": bool(rows), "overall_rate_dollars": overall, "overall_n": len(closed),
                                     "rows": rows, "sources_too_small": small,
                                     "min_n": tc["min_slice_n"], "scope": "team"}
        if not rows:
            out["win_rate_by_source"]["reason"] = "no lead source has %d or more closed deals" % tc["min_slice_n"]
    else:
        out["win_rate_by_source"] = {"measurable": False, "reason": "only %s in %s; need %d"
                                     % (pl(len(closed), "closed deal"), span(cfg["history"]["window_days"]), cfg["history"]["min_closed_deals"])}
    return out


# ------------------------------------------------------------------ movement
def movement_for_quota(mv, q, owner, cfg):
    if not mv or not mv.get("available"):
        return {"available": False, "reason": (mv or {}).get("reason", "no snapshot comparison was supplied")}
    includes, end, start = q["includes"], q["period"]["end"], q["period"]["start"]
    mc = cfg["movement"]

    def keep(r):
        return r.get("category") in includes and (owner is None or r.get("owner") == owner)

    def rows(k):
        return [r for r in mv.get(k, []) if keep(r)]

    pushed = rows("pushed")
    out_of = [r for r in pushed if r["from_date"] <= end and r["to_date"] > end]
    pulled = [r for r in rows("pulled_in") if r["from_date"] > end and start <= r["to_date"] <= end]
    sums = {}
    for k, key in (("new_open", "amount"), ("won", "amount"), ("lost", "prev_amount"), ("gone_unverified", "amount"),
                   ("regressed", "amount"), ("advanced", "amount"), ("pushed", "amount")):
        rs = rows(k)
        sums[k] = {"count": len(rs), "amount": round(sum(m(r.get(key)) for r in rs), 2)}
    for k, key in (("amount_up", "delta"), ("amount_down", "delta"), ("pulled_in", "amount"), ("forecast_changed", "amount"),
                   ("reopened", "amount"), ("category_changed", "amount"), ("stage_changed_unordered", "amount")):
        rs = rows(k)
        sums[k] = {"count": len(rs), "amount": round(sum(m(r.get(key)) for r in rs), 2)}
    # Only a closed date that falls outside the quota period understates closed so far. A won deal dated
    # earlier than the last snapshot but inside the period is still counted, so it is not flagged.
    stale = [r for r in rows("won") if not r.get("closed_date")
             or (r["closed_date"] < mv["prev_asof"] and not (start <= r["closed_date"] <= end))]
    out = {"available": True, "since": mv["prev_asof"], "days": mv["days_between"],
           "won_with_stale_closed_date": {"count": len(stale), "amount": round(sum(m(r.get("amount")) for r in stale), 2)},
           "history_known_since": mv.get("history_known_since"), "totals": sums,
           "pushed_out_of_period": {"count": len(out_of), "amount": round(sum(m(r["amount"]) for r in out_of), 2)},
           "pulled_into_period": {"count": len(pulled), "amount": round(sum(m(r["amount"]) for r in pulled), 2)},
           "repeat_pushers": sorted([r for r in (mv.get("repeat_pushers_all") or pushed) if keep(r)
                                  and (r.get("push_count") or 0) >= mc["repeat_push_min"]], key=lambda r: -m(r.get("amount"))),
           "top_movers": {}}
    for k, key in (("won", "amount"), ("lost", "prev_amount"), ("new_open", "amount"), ("pushed", "amount"),
                   ("regressed", "amount"), ("gone_unverified", "amount"), ("forecast_changed", "amount")):
        out["top_movers"][k] = sorted(rows(k), key=lambda r: -m(r.get(key)))[:mc["top_movers"]]
    if owner is None:
        cats = [c for c in includes if c in mv.get("walk", {})]
        if cats:
            out["open_book_change"] = {"start": round(sum(mv["walk"][c]["start_open"] for c in cats), 2),
                                       "end": round(sum(mv["walk"][c]["end_open"] for c in cats), 2),
                                       "walk_residual": round(sum(mv["walk"][c]["residual"] for c in cats), 2)}
    return out


# ------------------------------------------------------------------ assemble
def next_period(period):
    """The window after a quota period. A calendar quarter is followed by the next calendar quarter; any other
    period is followed by a window of the same length."""
    import calendar
    s, e = date.fromisoformat(period["start"]), date.fromisoformat(period["end"])
    ns = e + timedelta(days=1)
    is_quarter = (s.day == 1 and s.month in (1, 4, 7, 10)
                  and e == date(s.year, s.month + 2, calendar.monthrange(s.year, s.month + 2)[1]))
    if is_quarter:
        m_, y_ = s.month + 3, s.year
        if m_ > 12:
            m_, y_ = m_ - 12, y_ + 1
        ne = date(y_, m_ + 2, calendar.monthrange(y_, m_ + 2)[1])
    else:
        ne = ns + (e - s)
    return {"start": ns.isoformat(), "end": ne.isoformat(), "calendar_quarter": is_quarter}


def created_after_close_share(deals):
    """Share of won deals, across the whole book, whose created date is later than the closed date. Bulk-loaded data
    often has this, and then no deal age or cycle figure can be trusted."""
    pairs = [(d["created_date"][:10], d["closed_date"][:10]) for d in deals
             if d["status"] == "won" and d.get("created_date") and d.get("closed_date")]
    return sum(1 for c, k in pairs if c > k) / len(pairs) if pairs else 0.0


def creation_need(deals, q, inw, hist, target, win, asof, cfg):
    """How much new pipeline has to be created for the next period to reach its target, and by when. It rests on
    the closed-history dollar win rate and, for timing, the median days a won deal took from created to closed.
    Each input that is missing withholds only the part that needs it."""
    hc = cfg["history"]
    cn = cfg.get("creation", {})
    amt_in = total(inw)
    lanes = [c for c in q["includes"] if hist[c]["rate_dollars"] is not None]
    rate, why, lane_mix = None, None, None
    if len(q["includes"]) == 1:
        rate = hist[q["includes"][0]]["rate_dollars"]
        why = hist[q["includes"][0]].get("reason")
    else:
        used = [c for c in q["includes"] if total([d for d in inw if d.get("category") == c])]
        if used and all(hist[c]["rate_dollars"] is not None for c in used):
            rate = sum(total([d for d in inw if d.get("category") == c]) * hist[c]["rate_dollars"] for c in used) / amt_in
        elif used:
            why = "not enough closed history for %s" % ", ".join(c for c in used if hist[c]["rate_dollars"] is None)
        else:
            # nothing is dated in the window to show the lane mix, so weight the lanes by closed-won dollars
            wlane = {c: total([d for d in closed_pool(deals, [c], asof, cfg) if d["status"] == "won"]) for c in q["includes"]}
            used = [c for c in q["includes"] if wlane[c]]
            if used and all(hist[c]["rate_dollars"] is not None for c in used):
                rate = sum(wlane[c] * hist[c]["rate_dollars"] for c in used) / sum(wlane[c] for c in used)
                lane_mix = "closed-won dollars in the past year"
            else:
                why = "no open deals are dated in the window to show the lane mix, and there are too few closed deals to weight the lanes (not enough in: %s)" % ", ".join(c for c in q["includes"] if hist[c]["rate_dollars"] is None or not wlane[c])
    out = {"target": target, "in_book": amt_in, "rate": None if not rate else rate}
    if lane_mix:
        out["lane_mix"] = lane_mix
    if not rate:
        out["status"] = "no_rate"
        out["reason"] = why or "not enough closed history for a win rate"
        return out
    bl = q["includes"] if len(q["includes"]) == 1 else [c for c in q["includes"] if hist[c]["rate_dollars"] is not None]
    out["rate_basis"] = [{"lane": c, "n": hist[c].get("n"), "scope": hist[c].get("scope")} for c in bl]
    need = target / rate
    out["pipeline_needed"] = round(need, 2)
    out["to_create"] = round(max(need - amt_in, 0), 2)
    out["status"] = "covered" if out["to_create"] == 0 else "short"
    won = [d for d in closed_pool(deals, bl or q["includes"], asof, cfg) if d["status"] == "won" and d.get("amount")]   # the lanes the win rate came from
    cyc = [(date.fromisoformat(d["closed_date"]) - date.fromisoformat(d["created_date"][:10])).days
           for d in won if d.get("created_date") and d.get("closed_date")]
    back = created_after_close_share(deals)
    cyc = [x for x in cyc if x >= 0]
    out["median_won_size"] = round(median(d["amount"] for d in won), 2) if len(won) >= hc["min_closed_deals"] else None
    if out["to_create"] and out["median_won_size"]:
        out["deals_at_median_size"] = int(-(-out["to_create"] // out["median_won_size"]))   # rounded up: deals needed, at least this many
    elif out["to_create"]:
        out["median_reason"] = "only %d won %s in the lanes behind the win rate, and %d are needed" % (len(won), "deal" if len(won) == 1 else "deals", hc["min_closed_deals"])
    if back >= hc.get("max_created_after_close_share", 0.2) or len(cyc) < hc["min_closed_deals"]:
        out["timing"] = None
        out["timing_reason"] = ("the created date is after the close date on %d%% of won deals" % round(back * 100)
                                if back >= hc.get("max_created_after_close_share", 0.2)
                                else ("no created dates in the won deals" if not any(d.get("created_date") for d in won)
                                      else "only %d won deals have both a created and a closed date; need %d" % (len(cyc), hc["min_closed_deals"])))
    elif out["to_create"]:
        medc = median(cyc)
        deadline = date.fromisoformat(win["end"]) - timedelta(days=int(medc))
        weeks = (deadline - date.fromisoformat(asof)).days / 7.0
        out["median_cycle_days"] = medc
        out["create_by"] = deadline.isoformat()
        srt = sorted(cyc)
        fast = srt[max(int(len(srt) * 0.25) - 1, 0)]  # the quarter of won deals that closed fastest took this long or less
        out["fast_cycle_days"] = fast
        out["fast_create_by"] = (date.fromisoformat(win["end"]) - timedelta(days=int(fast))).isoformat()
        out["cycle_n"] = len(cyc)
        if weeks < 1:
            out["timing"] = "too_late"
        else:
            out["timing"] = "ok"
            out["weeks_left"] = int(weeks)
            out["per_week"] = round(out["to_create"] / int(weeks), 2)
            out["deals_per_week"] = (round(out["deals_at_median_size"] / int(weeks), 1) if out.get("deals_at_median_size") else None)
    return out


def lookahead(deals, q, opens, hist, asof, cfg, owner=None):
    """The open pipeline already dated in the window after the quota period. It needs no target. A next-period
    target, when the quota carries one, adds coverage."""
    win = next_period(q["period"])
    rc = cfg["reliability"]
    fc = cfg["forecast"]
    la = cfg["lookahead"]
    inw = [d for d in opens if d.get("close_date") and win["start"] <= d["close_date"] <= win["end"]]
    out = {"window": win, "count": len(inw), "amount": total(inw)}
    team_seen_by_rep = owner is not None and q.get("owner") is None
    nt = None if team_seen_by_rep else q.get("next_target")
    if nt:
        out["target"] = nt
        out["creation_need"] = creation_need(deals, q, inw, hist, nt, win, asof, cfg)
    if not inw:
        if nt:
            out["coverage"] = 0.0
        return out
    stages = defaultdict(lambda: [0, 0.0, None])
    for d in inw:
        st = stages[d.get("stage") or "no stage"]
        st[0] += 1
        st[1] += m(d.get("amount"))
        st[2] = d.get("stage_order") if st[2] is None else st[2]
    out["stages"] = [{"stage": k, "count": v[0], "amount": round(v[1], 2), "share": round(v[1] / out["amount"], 6) if out["amount"] else None}
                     for k, v in sorted(stages.items(), key=lambda kv: (kv[1][2] is None, kv[1][2] or 0))]
    cm = [d for d in inw if d.get("forecast_category") in fc["commit_labels"]]
    bc = [d for d in inw if d.get("forecast_category") in fc["upside_labels"]]
    rest = [d for d in inw if d not in cm and d not in bc]
    filled = sum(1 for d in inw if d.get("forecast_category")) / len(inw)
    out["forecast"] = {"populated": round(filled, 6), "measurable": filled >= fc["min_population"],
                       "commit": {"count": len(cm), "amount": total(cm)},
                       "best_case": {"count": len(bc), "amount": total(bc)},
                       "other_or_unset": {"count": len(rest), "amount": total(rest)}}
    sb = stage_bounds(deals, cfg)
    if sb:
        late = [d for d in inw if d.get("stage_order") is not None
                and (d["stage_order"] - sb[0]) / (sb[1] - sb[0]) >= rc["early_stage_position"]]
        out["late_stage"] = {"count": len(late), "amount": total(late), "share": round(total(late) / out["amount"], 6) if out["amount"] else None}
    out["top_deals"] = [dict(brief(d), forecast=d.get("forecast_category"))
                        for d in sorted(inw, key=lambda d: -m(d.get("amount")))[:la["top_deals"]]]
    exp, missing = 0.0, []
    for c in q["includes"]:
        amt_c = total([d for d in inw if d.get("category") == c])
        if not amt_c:
            continue
        r = hist[c]["rate_dollars"]
        if r is None:
            missing.append(c)
        else:
            exp += amt_c * r
    out["expected_at_history_rate"] = None if missing else round(exp, 2)
    out["expected_missing_history"] = missing
    if nt:
        out["target"] = nt
        out["coverage"] = round(out["amount"] / nt, 2)
        out["win_rate_needed"] = round(nt / out["amount"], 4) if out["amount"] else None
    return out


def handoff(at, fails, cfg):
    """For each deal chosen for discussion, the questions the record cannot answer and the skills that can. This
    does not read calls or emails; it says what to look for."""
    hc = cfg.get("handoff", {"max_deals": 5, "max_questions": 3})
    rules = (("no activity", "Who was the last real conversation with, and what was agreed?"),
             ("no next step", "What is the next step, who owns it, and on what date?"),
             ("close date pushed", "What changed that justifies the new close date?"),
             ("pushed", "What changed that justifies the new close date?"),
             ("Commit in an early", "What evidence supports Commit at this stage?"),
             ("closes in", "What has to happen before the close date, and is it scheduled?"))
    rows = []
    for r in at.get("discuss", [])[:hc["max_deals"]]:
        qs = []
        for reason in r["reasons"]:
            for key, text in rules:
                if reason.startswith(key) and text not in qs:
                    qs.append(text)
                    break
            else:
                if reason.startswith("at the halfway stage or later") and "What keeps this out of Commit, or is it not real?" not in qs:
                    qs.append("What keeps this out of Commit, or is it not real?")
                elif reason.startswith("forecast Best Case") and "What would have to be true to call this Commit?" not in qs:
                    qs.append("What would have to be true to call this Commit?")
        for text in (fails or {}).get(r["deal_id"], []):
            qs.append("What evidence is there for: %s?" % text)
        rows.append({"deal_id": r["deal_id"], "name": r["name"], "account": r.get("account"), "owner": r["owner"],
                     "stage": r["stage"], "amount": r["amount"], "close_date": r["close_date"],
                     "questions": qs[:hc["max_questions"]] or ["What is the plan to close this, and what could stop it?"]})
    return rows


def analyze(norm, qdoc, asof, owner=None, movement=None, cfg=None, criteria=None, with_lookahead=False, snapshots=None):
    cfg = dict(cfg or cfg_load())
    cfg["_stage_range"] = (norm.get("meta") or {}).get("open_stage_range")
    cfg["_absent"] = (norm.get("meta") or {}).get("absent_fields") or []
    deals = norm["deals"]
    errs, qwarns = Q.validate(qdoc)
    if errs:
        raise ValueError("quota file is invalid: " + "; ".join(errs))
    res = {"asof": asof, "mode": "rep" if owner else "manager", "owner": owner, "quotas": [],
           "warnings": list(qwarns), "scope_note": None}
    if movement and movement.get("available") and movement.get("cur_asof") != asof:
        res["warnings"].append("The movement file compares snapshots ending %s, not %s. Re-run the comparison "
                               "before relying on the changes shown." % (movement.get("cur_asof"), asof))
    cur_hash = (norm.get("meta") or {}).get("mapping_hash")
    snaps = H.load_all(snapshots, asof, deals, cur_hash) if snapshots else None
    if movement and movement.get("available") and movement.get("mapping_changed"):
        lm = movement.get("lane_moves") or {}
        if owner:   # a rep sees only the deals that moved lanes among their own
            lm = (movement.get("lane_moves_by_owner") or {}).get(owner, {}) if "lane_moves_by_owner" in movement else lm
        if lm:
            res["warnings"].append("The mapping changed since the %s snapshot and moved deals (open and closed) between lanes: %s. The comparison and the trend read "
                                   "the older snapshots under today's mapping, so these are not changes made in the source. A change in this run's own choices, such as leaving blank types out, shows up here too."
                                   % (movement.get("prev_asof"), "; ".join("%s (%s)" % (k, pl(v, "deal")) for k, v in sorted(lm.items(), key=lambda kv: -kv[1]))))
    for q in qdoc["quotas"]:  # every supplied quota is analysed; period state is reported, not filtered out
        if owner and q.get("owner") not in (None, owner):
            continue
        own_quota = not (owner and q.get("owner") is None)
        n = number_for_quota(deals, q, asof, cfg, owner=(q.get("owner") or owner), own_quota=own_quota)
        inp, hist, rem, opens_q = n.pop("_in_period"), n.pop("_hist"), n.pop("_remaining"), n.pop("_opens")
        n["concentration"] = concentration(inp, rem, hist, cfg)
        n["movement"] = movement_for_quota(movement, q, q.get("owner") or owner, cfg)
        n["reliability"] = reliability(inp, hist, movement, q, q.get("owner") or owner, asof, cfg, deals)
        sd = C.evaluate(inp, criteria, deals, cfg, asof, brief)
        fails = sd.pop("fail_map", None)
        n["stage_discipline"] = sd
        n["airtime"] = airtime(inp, hist, movement, q, rem, asof, cfg, deals, fails, n.get("single_deal"))
        n["handoff"] = handoff(n["airtime"], fails, cfg)
        n["shape"] = pipeline_shape(inp, deals, q, rem, asof, cfg, deals, rep=bool(owner))
        n["themes"] = themes(inp, deals, q, owner if q.get("owner") is None else q.get("owner"), movement, asof, cfg, deals, fails)
        sw = n["movement"].get("won_with_stale_closed_date") if n["movement"]["available"] else None
        if sw and sw["count"]:
            n["warnings"].append("%s (%s) %s won since %s but carry a closed date before that, so they are "
                                 "not counted as closed in this period. The close date in the source was probably not "
                                 "updated when the deal was won. Check it before trusting closed so far."
                                 % (pl(sw["count"], "deal"), "${:,.0f}".format(sw["amount"]), "was" if sw["count"] == 1 else "were", n["movement"]["since"]))
        if with_lookahead:
            n["lookahead"] = lookahead(deals, q, opens_q, hist, asof, cfg, owner)
        if snaps is not None:
            who = q.get("owner") or owner
            n["trend"] = H.trend(snaps, deals, q, asof, cfg, who, number_for_quota)
            n["slippage"] = H.slippage(snaps, deals, q, asof, cfg, who)
            n["commit_history"] = H.commit_history(snaps, deals, q["includes"], asof, cfg, who, cfg["forecast"]["commit_labels"])
            sr = H.stage_rates(snaps, deals, q["includes"], asof, cfg, who)
            n["stage_rates"] = sr
            r_ = n["range"]
            r_["expected_by_stage"] = None
            inp_ = [d for d in deals if d["status"] == "open" and d.get("category") in q["includes"]
                    and d.get("close_date") and asof <= d["close_date"] <= q["period"]["end"]
                    and (not who or d.get("owner") == who)]
            if sr["available"] and inp_:
                miss = sorted({d.get("stage") or "no stage" for d in inp_
                               if (sr["stages"].get(d.get("stage")) or {}).get("rate_dollars") is None})
                sr["missing_stages"] = miss
                if not miss:
                    r_["expected_by_stage"] = round(r_["closed_so_far"] + sum(
                        m(d.get("amount")) * sr["stages"][d["stage"]]["rate_dollars"] for d in inp_), 2)
            n["track_record"] = H.track_record(snaps, deals, q, asof, cfg, who, number_for_quota)
            sl = n["slippage"]
            if sl.get("available") and r_["expected"] is not None:
                r_["expected_after_slippage"] = round(r_["closed_so_far"] + (r_["expected"] - r_["closed_so_far"])
                                                      * (1 - sl["slip_rate_dollars"]), 2)
        res["quotas"].append(n)
    scope = [d for d in deals if owner is None or d.get("owner") == owner]
    no_owner = [d for d in deals if d["status"] == "open" and not d.get("owner")]
    if no_owner and owner is None:   # a whole-book finding: a rep's own view does not carry it
        nol_ = [d for d in no_owner if not d.get("category")]
        res["warnings"].append("%s (%s, whole book%s) %s no owner, so %s in nobody's own view%s. Assign an owner or confirm they are placeholders."
                               % (pl(len(no_owner), "open deal"), "${:,.0f}".format(total(no_owner)),
                                  (", including %d left out of every lane, which the By rep table does not show" % len(nol_)) if nol_ else "",
                                  "has" if len(no_owner) == 1 else "have", "it appears" if len(no_owner) == 1 else "they appear",
                                  "" if owner is None else " and not in this one"))
    renamed = [d for d in scope if d.get("category") in ("new", "expansion")
               and "renew" in (d.get("name") or "").lower()]
    if renamed:
        skew = ""
        yr = (date.fromisoformat(asof) - timedelta(days=365)).isoformat()
        for ln in sorted({d["category"] for d in renamed}):
            hist_ = [d for d in scope if d["status"] in ("won", "lost") and d.get("category") == ln and (d.get("closed_date") or "") >= yr]
            ren_ = [d for d in hist_ if d in renamed]
            if hist_ and len(ren_) * 2 > len(hist_):
                rest_ = [d for d in hist_ if d not in renamed and d.get("amount")]
                wr_ = ""
                if rest_:
                    wr_ = " Without them the %s win rate is %d%% by dollars on %s." % (ln, round(100.0 * sum(d["amount"] for d in rest_ if d["status"] == "won") / sum(d["amount"] for d in rest_)), pl(len(rest_), "closed deal"))
                skew += " %d of the %d closed %s deals in the past year behind that lane's win rate carry the name, so the rate describes renewals more than %s.%s" % (len(ren_), len(hist_), ln, ln, wr_)
        n_open = len([d for d in renamed if d["status"] == "open"])
        lanes = sorted({d["category"] for d in renamed})
        skew_map = {}
        for ln in lanes:
            hist2 = [d for d in scope if d["status"] in ("won", "lost") and d.get("category") == ln and (d.get("closed_date") or "") >= yr]
            ren2 = [d for d in hist2 if d in renamed]
            if hist2 and len(ren2) * 2 > len(hist2):
                skew_map[ln] = (len(ren2), len(hist2))
        for q_ in res["quotas"]:
            q_["renew_skew"] = skew_map
            q_["renamed_count"] = len(renamed)
            for i_, w_ in enumerate(q_["warnings"]):
                if w_.startswith("No deal in this book is mapped to") and "renewal" in w_:
                    head_, _, tail_ = w_.partition(" If those deals exist")
                    q_["warnings"][i_] = head_ + " %s with \"renew\" in the name %s typed as %s, so %s counted there (see the Data finding on renew-named deals)." % (
                        pl(len(renamed), "deal"), "is" if len(renamed) == 1 else "are", "/".join(lanes), "it is" if len(renamed) == 1 else "they are") + (" If other deals belong here" + tail_ if tail_ else "")
        res["warnings"].insert(0,
            "%s (%s; %d open, %d closed) %s \"renew\" in the name but %s typed as %s, so %s counted there and not as "
            "renewals: %s. Renewal and expansion are separate quotas with separate win rates. These stay in the lanes their type puts them in. Moving them is a decision for whoever owns the "
            "mapping: fix the deal type, or add a category rule on the deal name (\"contains\": [\"renew\"]) ahead of the type rules.%s"
            % (pl(len(renamed), "deal"), "${:,.0f}".format(total(renamed)), n_open, len(renamed) - n_open,
               "has" if len(renamed) == 1 else "have", "is" if len(renamed) == 1 else "are", "/".join(lanes),
               "it is" if len(renamed) == 1 else "they are",
               "; ".join(d["name"] for d in renamed[:3]) + ((" (3 of %d named)" % len(renamed)) if len(renamed) > 3 else ""), skew))
    defaulted = [d for d in scope if "category_defaulted" in d.get("issues", [])]
    if defaulted:
        lanes = sorted({d["category"] for d in defaulted if d.get("category")})
        res["warnings"].append(
            "%s (%s; %d open, %d closed) %s no deal type and %s counted as %s under the mapping's "
            "default. Confirm the default is right; it moves those deals between quotas, and the closed ones are in the win rates, "
            "so the rates depend on it."
            % (pl(len(defaulted), "deal"), "${:,.0f}".format(total(defaulted)), len([d for d in defaulted if d["status"] == "open"]),
               len([d for d in defaulted if d["status"] != "open"]), "has" if len(defaulted) == 1 else "have",
               "was" if len(defaulted) == 1 else "were", "/".join(lanes)))
    wd = cfg["history"]["window_days"]
    cutoff = (date.fromisoformat(asof) - timedelta(days=wd)).isoformat()
    untyped_closed = [d for d in scope if d["status"] in ("won", "lost") and not d.get("category")
                      and d.get("closed_date") and cutoff <= d["closed_date"] <= asof]
    if untyped_closed:
        w_ = [d for d in untyped_closed if d["status"] == "won"]
        l_ = [d for d in untyped_closed if d["status"] == "lost"]
        res["warnings"].append(
            "%s from %s have no usable deal type (blank, or a value the mapping does not recognise), so they are left out of "
            "the win rates and the Expected figure (%d won for %s, %d lost for %s). Mapping or filling the type would bring them in."
            % (pl(len(untyped_closed), "closed deal"), span(wd), len(w_), "${:,.0f}".format(total(w_)), len(l_), "${:,.0f}".format(total(l_))))
    pop_ = ((norm.get("quality") or {}).get("population_open_deals") or {})
    for fld, what in (("stage_entered_date", "Stage age cannot be measured from the source: the stage-entry date"),
                      ("next_step", "Next step cannot be tested across the book: the next step field")):
        v = pop_.get(fld)
        if owner:   # a rep sees the fill rate on their own open deals, not the team's
            ro_ = [d for d in scope if d["status"] == "open"]
            v = {"filled": sum(1 for d in ro_ if d.get(fld)), "of": len(ro_)}
        if not owner and not v:   # a field the data lacks entirely has no population entry: count it as 0 filled so a manager run says so too
            ao_ = [d for d in deals if d["status"] == "open"]
            v = {"filled": sum(1 for d in ao_ if d.get(fld)), "of": len(ao_)}
        if owner:
            what = what.replace("across the book", "across your open deals")
        if v and v["of"] and v["filled"] / v["of"] < cfg["reliability"]["min_population"]:
            left_ = sum(1 for d in scope if d["status"] == "open" and not d.get("category"))
            absent_ = fld in ((norm.get("meta") or {}).get("absent_fields") or [])   # no record carries the field at all: say so, not just "0%"
            if absent_:
                what = what.replace(" is filled", "").replace("the next step field", "the next step field is not in this data at all, so it").replace("the stage-entry date", "the stage-entry date is not in this data at all, so it")
            res["warnings"].append("%s is filled on %d%% of %s (%d of %d)%s." % (
                what, pc100(v["filled"] / v["of"]),
                ("your open deals%s" % (", counting the %d left out of every lane" % left_ if left_ else "")) if owner else
                ("all open deals%s" % (", counting the %d left out of every lane" % left_ if left_ else "")),
                v["filled"], v["of"],
                "; stage age from snapshots starts at the first snapshot" if fld == "stage_entered_date" else ""))
    cac_src = [d for d in deals if d.get("owner") == owner] if owner else deals
    cac = created_after_close_share(cac_src)
    pairs_ = [d for d in cac_src if d["status"] == "won" and d.get("created_date") and d.get("closed_date")]
    cac_n = round(cac * len(pairs_))
    if cac >= cfg["history"].get("max_created_after_close_share", 0.2):
        res["warnings"].append("The created date is after the close date on %d%% of won deals (%d of %d)%s, so deal age and the time to win "
                               "cannot be measured here. This usually means the records were loaded in bulk."
                               % (round(cac * 100), cac_n, len(pairs_), ", your own" if owner else ""))
    zero_open = [d for d in scope if d["status"] == "open" and d.get("amount") == 0]
    if zero_open:
        res["warnings"].append("%s %s a zero amount: %s. %s no dollars to any figure until an amount is entered."
                               % (pl(len(zero_open), "open deal"), "has" if len(zero_open) == 1 else "have",
                                  "; ".join(d["name"] for d in zero_open[:3]),
                                  "It adds" if len(zero_open) == 1 else "They add"))
    seen, dup_sets = {}, []
    for d in scope:
        if d["status"] == "open" and d.get("name") and d.get("amount"):
            seen.setdefault((d["name"].strip().lower(), d.get("account") or "", d["amount"]), []).append(d)
    dup_sets = [v for v in seen.values() if len(v) > 1]
    if dup_sets:
        extra = sum(len(v) - 1 for v in dup_sets)
        res["warnings"].append(
            "Possible duplicate open deals, same name and amount: %s. If they are duplicates, the figures include %s "
            "extra; nothing was removed. Check and delete the extra record in the source."
            % ("; ".join("%s, %s, %d records" % (v[0]["name"], "${:,.0f}".format(v[0]["amount"]), len(v))
                         for v in dup_sets[:3]), "%d record%s" % (extra, "" if extra == 1 else "s")))
    covered = {c for q_ in res["quotas"] for c in q_["quota"]["includes"]}
    outside = [d for d in scope if d["status"] == "open" and d.get("category") and d["category"] not in covered]
    if outside and res["quotas"]:
        res["warnings"].append(
            "%s (%s) %s counted as %s by the deal-type mapping, and that type has no quota in this review, so %s in no range. Add a quota for it if you "
            "want it measured; otherwise nothing is needed."
            % (pl(len(outside), "open deal"), "${:,.0f}".format(total(outside)), "is" if len(outside) == 1 else "are",
               "/".join(sorted({d["category"] for d in outside})), "it sits" if len(outside) == 1 else "they sit"))
    open_all = [d for d in scope if d["status"] == "open"]
    pd_all = [d for d in open_all if d.get("close_date") and d["close_date"] < asof]
    res["book_facts"] = {"open_count": len(open_all), "open_amount": total(open_all), "past_due_count": len(pd_all),
                         "past_due_amount": total(pd_all), "oldest": min((d["close_date"] for d in pd_all), default=None)}
    excl = [d for d in scope if d["status"] == "open" and not d.get("category") and "category_excluded" in d.get("issues", [])]
    if excl:
        pde = [d for d in excl if d.get("close_date") and d["close_date"] < asof]
        ine = [d for d in excl if d.get("close_date") and asof <= d["close_date"] <= max(q_["period"]["end"] for q_ in qdoc["quotas"])]
        st_ = min(q_["period"]["start"] for q_ in qdoc["quotas"])
        pdp = [d for d in pde if d["close_date"] >= st_]
        res["provisional"] = {"count": len(excl), "amount": total(excl), "past_due": len(pde),
                              "in_period": len(ine), "in_period_amount": total(ine),
                              "past_due_in_period": len(pdp), "past_due_in_period_amount": total(pdp),
                              "past_due_before_period": len(pde) - len(pdp), "past_due_before_period_amount": total(pde) - total(pdp),
                              "later": len([d for d in excl if d.get("close_date") and d["close_date"] > max(q_["period"]["end"] for q_ in qdoc["quotas"])]),
                              "no_date": len([d for d in excl if not d.get("close_date")])}
        lab_ = Counter(d.get("type_label") or "" for d in excl).most_common(1)[0]
        if lab_[0] and lab_[1] / len(excl) > 0.5 and lab_[1] >= 2:   # one Type value accounts for most of them: name it
            res["provisional"]["top_type"] = {"label": lab_[0], "count": lab_[1]}
        if owner is not None:   # a rep's view counts the rep's deals; say how many the whole book has
            res["provisional"]["book_count"] = len([d for d in deals if d["status"] == "open" and not d.get("category")
                                                    and "category_excluded" in d.get("issues", [])])
            res["provisional"]["book_open"] = len([d for d in deals if d["status"] == "open"])
        res["warnings"].append(
            "%s (%s) %s a blank or unplaced deal type and %s left out of every quota by choice (the mapping's default is exclude)%s. "
            "Say what each type value means and they come back in."
            % (pl(len(excl), "open deal"), "${:,.0f}".format(total(excl)), "has" if len(excl) == 1 else "have",
               "is" if len(excl) == 1 else "are", "; %d of them past due" % len(pde) if pde else ""))
    unc = [d for d in scope if d["status"] == "open" and not d.get("category") and "category_excluded" not in d.get("issues", [])]
    stop_fired = any("STOP AND ASK" in w for q_ in res["quotas"] for w in q_.get("warnings", []))
    if unc and not stop_fired:
        pdue = [d for d in unc if d.get("close_date") and d["close_date"] < asof]
        res["warnings"].append(
            "%s (%s) %s no usable deal type (blank, or a value the mapping does not recognise) and %s in no quota%s. Mapping or filling the type brings %s in."
            % (pl(len(unc), "open deal"), "${:,.0f}".format(total(unc)), "has" if len(unc) == 1 else "have",
               "sits" if len(unc) == 1 else "sit",
               "; %d of them past due" % len(pdue) if pdue else "", "it" if len(unc) == 1 else "them"))
    # What a rule moved: open deals a mapping rule placed outside the new-business lane, grouped by the type text that triggered it.
    moved = {}
    for d in scope:
        if d["status"] == "open" and d.get("placed_by") and d.get("category") and d["category"] != "new":
            moved.setdefault((d["placed_by"], d["category"]), []).append(d)
    if moved:
        end_ = max((q_["period"]["end"] for q_ in qdoc["quotas"]), default=None)
        rows = []
        for (typ, cat), ds in sorted(moved.items(), key=lambda kv: -total(kv[1])):
            ine = [x for x in ds if x.get("close_date") and end_ and asof <= x["close_date"] <= end_]
            rows.append({"type": typ, "lane": cat, "count": len(ds), "amount": total(ds), "in_period": len(ine),
                         "in_period_amount": total(ine)})
        res["rules_moved"] = rows
        res["warnings"].append(
            "Deal-type rules placed these open deals outside the new-business lane: %s. Check each type belongs in the lane it was placed in; a wrong rule puts these dollars in another lane's number."
            % "; ".join("%s placed in %s (%s, %s%s)" % (r["type"], r["lane"], pl(r["count"], "deal"), "${:,.0f}".format(r["amount"]),
                         ", %d of them dated in a quota period" % r["in_period"] if r["in_period"] else "") for r in rows[:6]))
    fcd = [d for d in scope if d["status"] == "open" and d.get("forecast_category") and d.get("stage") and d.get("category")]   # only deals that sit in a lane, as the review counts them
    if len(fcd) >= 10:
        by_stage = {}
        for d in fcd:
            by_stage.setdefault(d["stage"], Counter())[d["forecast_category"]] += 1
        modal = {k: v.most_common(1)[0] for k, v in by_stage.items()}
        follow = sum(m[1] for m in modal.values())
        if len(by_stage) >= 3 and follow / len(fcd) >= 0.9 and len({m[0] for m in modal.values()}) >= 2:
            res["warnings"].append(
                "Forecast category looks set by stage, not by whoever owns the deal: %d of %d open deals that sit in a lane carry the category most common in their stage. "
                "If the CRM fills it automatically, Commit and Best Case here say little beyond the stage, so treat the Commit figures as stage counts, not a call."
                % (follow, len(fcd)))
            res["forecast_by_stage"] = True
            for q_ in res["quotas"]:
                q_["forecast_by_stage"] = True
    if not res["quotas"]:
        res["warnings"].append("No quota supplied for this scope. Gap analysis skipped.")
    return res


def text_readout(res):
    def money(x):
        return "n/a" if x is None else "${:,.0f}".format(x)
    lines = ["Pipeline review as of %s (%s mode%s)" % (res["asof"], res["mode"],
                                                       ", " + res["owner"] if res["owner"] else "")]
    for n in res["quotas"]:
        q, r, g = n["quota"], n["range"], n["gap"]
        lines += ["", "%s [%s to %s, %s%% of period elapsed]" % (q["label"] or q["id"], q["period"]["start"],
                                                                 q["period"]["end"], n["period_status"]["pct_elapsed"])]
        if g.get("target"):
            lines.append("  Target %s | closed %s (%s%%) | remaining %s" % (money(g["target"]), money(r["closed_so_far"]),
                                                                          g["attainment_pct"], money(g["remaining"])))
        lines.append("  Range: floor %s | expected %s | upside %s | maximum %s"
                     % (money(r["floor"]), money(r["expected"]), money(r["upside"]), money(r["maximum"])))
        w = g.get("what_has_to_be_true") or {}
        if w.get("win_rate_needed_on_open") is not None and w["win_rate_needed_on_open"] <= 1.0:
            lines.append("  Needs %d%% of open in-period dollars to close; history says %s (n=%s)"
                         % (pc100(w["win_rate_needed_on_open"]),
                            "n/a" if w.get("historical_win_rate_dollars") is None
                            else "%d%%" % pc100(w["historical_win_rate_dollars"]), w.get("historical_n")))
        if w.get("note"):
            lines.append("  " + w["note"])
        ob = n["open_book"]
        lines.append("  Open: %d in period (%s) | %d past due (%s) | %d later (%s)"
                     % (ob["in_period"]["count"], money(ob["in_period"]["amount"]), ob["past_due"]["count"],
                        money(ob["past_due"]["amount"]), ob["closes_after_period"]["count"],
                        money(ob["closes_after_period"]["amount"])))
        c = n["concentration"]
        if c["shares"].get("top_1", {}).get("share") is not None:
            lines.append("  Concentration: top 1 = %d%%, top 3 = %d%% of in-period open; deals needed to cover gap: %s"
                         % (pc100(c["shares"]["top_1"]["share"]), pc100(c["shares"]["top_3"]["share"]),
                            c["deals_needed_to_cover_gap"]))
        mv = n["movement"]
        if mv["available"]:
            t = mv["totals"]
            lines.append("  Since %s: new %s, won %s, lost %s, pushed %s (%s out of period)"
                         % (mv["since"], money(t["new_open"]["amount"]), money(t["won"]["amount"]),
                            money(t["lost"]["amount"]), money(t["pushed"]["amount"]),
                            money(mv["pushed_out_of_period"]["amount"])))
        else:
            lines.append("  Movement: " + mv["reason"])
        rl = n["reliability"]
        if rl["commit"]["count"]:
            lines.append("  Commit: %s, %s (%s of open in-period dollars)"
                         % (pl(rl["commit"]["count"], "deal"), money(rl["commit"]["amount"]),
                            "n/a" if rl["commit"]["share_of_open_dollars"] is None
                            else "%d%%" % pc100(rl["commit"]["share_of_open_dollars"])))
            for k, ck in rl["checks"].items():
                lines.append("    %s: %s" % (k.replace("_", " "), "%d of %d" % (ck["failing"], ck["of"])
                                             if ck["measurable"] else "not measurable (" + ck["reason"] + ")"))
        at = n["airtime"]
        if at["criteria"]:
            lines.append("  Discuss: %s (%s), confirm only: %d, skipped: %d"
                         % (pl(len(at["discuss"]), "deal"), money(total(at["discuss"])), len(at["confirm"]), at["skipped"]["count"]))
        sl = rl["slippage"]
        if sl and sl["commit_then"]["count"]:
            lines.append("  Last time's Commit (%s, %s): %s" % (
                pl(sl["commit_then"]["count"], "deal"), money(sl["commit_then"]["amount"]),
                ", ".join("%s %d" % (k, v["count"]) for k, v in sorted(sl["outcomes"].items()))))
        for wmsg in n["warnings"] + c["warnings"] + rl["warnings"]:
            lines.append("  ! " + wmsg)
    for wmsg in res["warnings"]:
        lines.append("! " + wmsg)
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--normalized", required=True)
    ap.add_argument("--quota")
    ap.add_argument("--asof", required=True)
    ap.add_argument("--owner")
    ap.add_argument("--movement")
    ap.add_argument("--criteria")
    ap.add_argument("--lookahead", action="store_true", help="add the window after each quota period")
    ap.add_argument("--snapshots", help="folder of saved snapshots, for trend, slippage and Commit history")
    ap.add_argument("--out")
    ap.add_argument("--text", action="store_true")
    a = ap.parse_args(argv)
    with open(a.normalized, encoding="utf-8") as fh:
        norm = json.load(fh)
    qdoc = json.load(open(a.quota, encoding="utf-8")) if a.quota else {"quotas": []}
    mv = json.load(open(a.movement, encoding="utf-8")) if a.movement else None
    if qdoc["quotas"]:
        res = analyze(norm, qdoc, a.asof, a.owner, mv, criteria=C.load(a.criteria) if a.criteria else None,
                      with_lookahead=a.lookahead, snapshots=a.snapshots)
    else:
        res = {"asof": a.asof, "mode": "rep" if a.owner else "manager", "owner": a.owner, "quotas": [],
               "warnings": ["No quota supplied. Gap analysis skipped."]}
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1)
    print(text_readout(res) if a.text else json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
