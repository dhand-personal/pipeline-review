#!/usr/bin/env python3
"""Checks that need more than one saved snapshot.

  trend          how closed, open-in-period, Commit and Expected moved across saved snapshots
  slippage       of the in-period dollars open on an earlier snapshot, how much has since slipped past the period
  commit_history of every deal that was ever marked Commit and has reached its close date, how many closed won
  stage_rates    win rate by the stage a deal was in on a saved snapshot, for deals that have since closed
  track_record   for earlier periods that have ended, what the forecast said on a snapshot near the end against
                 what actually closed

Every check says why it is withheld when there is not enough history. Nothing here writes to a CRM.
"""
import os
import sys
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import snapshot as S  # noqa: E402

CFG_DEFAULTS = {"trend": {"min_snapshots": 3, "max_rows": 8},
                "slippage": {"min_age_days": 21, "min_deals": 8},
                "commit_history": {"min_deals": 5},
                "stage_rates": {"min_resolved": 5},
                "track_record": {"min_days_before_end": 14, "max_periods": 4, "min_periods_for_bias": 2}}


def conf(cfg, key):
    out = dict(CFG_DEFAULTS[key])
    out.update(cfg.get(key) or {})
    return out


def load_all(snap_dir, asof, current=None, cur_hash=None):
    """Snapshots dated on or before asof, oldest first, as (date, {deal_id: deal}). A snapshot saved under another
    mapping (different hash) takes deal types from today's pull for the deals still in it, so lanes line up."""
    if not snap_dir or not os.path.isdir(snap_dir):
        return []
    now = {d["deal_id"]: d for d in (current or [])}
    out = []
    for d in S.list_snaps(snap_dir):
        if d <= asof:
            snap = S.load(snap_dir, d)
            deals = snap["deals"]
            if cur_hash and snap.get("mapping_hash") != cur_hash and now:
                def remap(v, n_):
                    keep = [i for i in v.get("issues", []) if not str(i).startswith("category_")]
                    return dict(v, category=n_.get("category"), issues=keep + [i for i in n_.get("issues", []) if str(i).startswith("category_")])
                deals = {k: remap(v, now[k]) if k in now else v for k, v in deals.items()}
            out.append((d, deals))
    return out


def money(x):
    return float(x or 0)


def trend(snaps, deals_now, q, asof, cfg, owner, number_for_quota):
    c = conf(cfg, "trend")
    rows = []
    series = [(d, list(ds.values())) for d, ds in snaps if d != asof] + [(asof, deals_now)]
    series = series[-c["max_rows"]:]
    if len(series) < c["min_snapshots"]:
        return {"available": False, "reason": "needs %d snapshots, has %d" % (c["min_snapshots"], len(series)),
                "rows": []}
    for d, deals in series:
        n = number_for_quota(deals, q, d, cfg, owner=owner, own_quota=False)
        r = n["range"]
        rows.append({"asof": d, "closed": r["closed_so_far"], "open_in_period": n["open_book"]["in_period"]["amount"],
                     "open_count": n["open_book"]["in_period"]["count"],
                     "commit": None if r["floor"] is None else round(r["floor"] - r["closed_so_far"], 2),
                     "expected": r["expected"]})
    kept, collapsed = [], []
    for i, r in enumerate(rows):
        key = (r["closed"], r["open_in_period"], r["open_count"], r["commit"], r["expected"])
        if kept and i < len(rows) - 1 and key == kept[-1][0]:
            collapsed.append(r["asof"])
            continue
        kept.append((key, r))
    if len(kept) >= 2 and kept[-1][0] == kept[-2][0]:   # today's row repeats the one before: keep the first row of the run and say it runs through today
        collapsed.append(kept[-1][1]["asof"])
        kept[-2:] = [(kept[-2][0], dict(kept[-2][1], through=kept[-1][1]["asof"]))]
    return {"available": True, "rows": [r for _, r in kept], "collapsed": sorted(collapsed),
            "earlier_omitted": max(0, len([1 for d, _ in snaps if d != asof]) + 1 - len(series))}


def slippage(snaps, deals_now, q, asof, cfg, owner):
    """Of the in-period dollars open on an earlier snapshot (at least min_age_days old), report what has since
    closed in the period, been lost, or slipped (close date past the period, past due, or won after it). The
    oldest snapshot with enough resolved deals is used; if none has enough, the one with the most is reported."""
    c = conf(cfg, "slippage")
    start, end = q["period"]["start"], q["period"]["end"]
    limit = (date.fromisoformat(asof) - timedelta(days=c["min_age_days"])).isoformat()
    older = [(d, ds) for d, ds in snaps if d <= limit]
    if not older:
        have = snaps[0][0] if snaps else None
        return {"available": False, "reason": ("the oldest snapshot is %s; one at least %d days old is needed" % (have, c["min_age_days"]))
                if have else "no snapshots saved yet"}
    now = {d["deal_id"]: d for d in deals_now}

    def one(base_date, base):
        bucket = {"landed": [], "lost": [], "slipped": [], "unresolved": [], "gone": []}
        for did, d in base.items():
            if d.get("status") != "open" or d.get("category") not in q["includes"]:
                continue
            if owner and d.get("owner") != owner:
                continue
            if not (d.get("close_date") and max(base_date, start) <= d["close_date"] <= end):
                continue
            cur = now.get(did)
            amt = money(d.get("amount"))
            if cur is None:
                bucket["gone"].append(amt)
            elif cur["status"] == "won":
                cd = cur.get("closed_date")
                bucket["landed" if (not cd or cd <= end) else "slipped"].append(amt)
            elif cur["status"] == "lost":
                bucket["lost"].append(amt)
            else:
                cd = cur.get("close_date")
                if cd and asof <= cd <= end:
                    bucket["unresolved"].append(amt)
                else:
                    bucket["slipped"].append(amt)
        resolved = len(bucket["landed"]) + len(bucket["lost"]) + len(bucket["slipped"])
        return base_date, bucket, resolved

    tries = [one(d, ds) for d, ds in older]
    good = [t for t in tries if t[2] >= c["min_deals"]]
    base_date, bucket, resolved = good[0] if good else max(tries, key=lambda t: (t[2], -len(t[0])))
    out = {"available": False, "base_asof": base_date,
           "counts": {k: len(v) for k, v in bucket.items()}, "dollars": {k: round(sum(v), 2) for k, v in bucket.items()}}
    if resolved < c["min_deals"]:
        total_n = sum(len(v) for v in bucket.values())
        out["reason"] = (("no deal was dated in the period on %s" % base_date) if total_n == 0 else
                         ("even the best snapshot (%s) has only %d %s dated in the period; need %d" % (base_date, total_n, "deal" if total_n == 1 else "deals", c["min_deals"])
                          if resolved == total_n else
                          "even the best snapshot (%s) has only %d of its %d %s dated in the period closed or slipped out of it; need %d"
                          % (base_date, resolved, total_n, "deal" if total_n == 1 else "deals", c["min_deals"])))
        return out
    den = sum(sum(bucket[k]) for k in ("landed", "lost", "slipped"))
    if den <= 0:
        out["reason"] = "the deals open on %s carried no dollars" % base_date
        return out
    out.update({"available": True, "resolved": resolved, "slip_rate_dollars": round(sum(bucket["slipped"]) / den, 4)})
    return out


def commit_history(snaps, deals_now, includes, asof, cfg, owner, commit_labels):
    """Every deal that was marked Commit while open on any saved snapshot and has since reached its close date."""
    c = conf(cfg, "commit_history")
    seen = {}
    if len(snaps) < 2:
        return {"available": False, "since": snaps[0][0] if snaps else None, "ever_commit": 1, "n": 0,
                "counts": {"won": 0, "lost": 0, "past_due": 0}, "dollars": {"won": 0, "lost": 0, "past_due": 0},
                "reason": "it needs at least two saved snapshots and there is %d" % len(snaps)}
    for d, ds in snaps:
        for did, deal in ds.items():
            if deal.get("status") == "open" and deal.get("forecast_category") in commit_labels \
                    and deal.get("category") in includes and (not owner or deal.get("owner") == owner):
                e = seen.setdefault(did, {"first": d, "amount": 0.0})
                e["amount"] = money(deal.get("amount"))
    now = {d["deal_id"]: d for d in deals_now}
    won, lost, past = [], [], []
    for did, e in seen.items():
        cur = now.get(did)
        if cur is None:
            continue
        amt = e["amount"]
        if cur["status"] == "won":
            won.append(amt)
        elif cur["status"] == "lost":
            lost.append(amt)
        elif cur.get("close_date") and cur["close_date"] < asof:
            past.append(amt)
    n = len(won) + len(lost) + len(past)
    out = {"available": False, "since": snaps[0][0] if snaps else None, "ever_commit": len(seen),
           "counts": {"won": len(won), "lost": len(lost), "past_due": len(past)},
           "dollars": {"won": round(sum(won), 2), "lost": round(sum(lost), 2), "past_due": round(sum(past), 2)}}
    den = sum(won) + sum(lost) + sum(past)
    if not seen:
        out["reason"] = "no deal has been marked Commit on a saved snapshot yet"
        return out
    if n < c["min_deals"] or den <= 0:
        out["reason"] = "only %d Commit %s reached the close date since %s; need %d" % (
            n, "deal has" if n == 1 else "deals have", out["since"], c["min_deals"])
        return out
    out.update({"available": True, "n": n, "landed_rate_dollars": round(sum(won) / den, 4)})
    return out


def stage_rates(snaps, deals_now, includes, asof, cfg, owner=None):
    """Win rate by stage from saved snapshots. Each deal counts once per stage, in the first snapshot where it sat in
    that stage while open. Only deals that have since closed (won or lost) count, so a stage with few resolved
    deals is withheld. Dollars use the amount the deal carries now."""
    c = conf(cfg, "stage_rates")
    now = {d["deal_id"]: d for d in deals_now}
    visits = {}
    for d, ds in snaps:
        for did, deal in ds.items():
            if deal.get("status") != "open" or not deal.get("stage"):
                continue
            cur = now.get(did)
            if cur is None or cur.get("category") not in includes or (owner and cur.get("owner") != owner):
                continue
            visits.setdefault((did, deal["stage"]), d)
    by = {}
    for (did, stage), first in visits.items():
        cur = now[did]
        if cur["status"] not in ("won", "lost"):
            continue
        b = by.setdefault(stage, {"won": 0, "lost": 0, "won_amt": 0.0, "lost_amt": 0.0})
        k = cur["status"]
        b[k] += 1
        b[k + "_amt"] += money(cur.get("amount"))
    rows = {}
    for stage, b in by.items():
        n = b["won"] + b["lost"]
        den = b["won_amt"] + b["lost_amt"]
        ok = n >= c["min_resolved"] and den > 0
        rows[stage] = {"n": n, "won": b["won"], "lost": b["lost"],
                       "rate_dollars": round(b["won_amt"] / den, 4) if ok else None,
                       "reason": None if ok else "only %d resolved deal%s passed through it; need %d" % (n, "" if n == 1 else "s", c["min_resolved"])}
    return {"available": any(r["rate_dollars"] is not None for r in rows.values()), "stages": rows,
            "scope": "owner" if owner else "team",
            "since": snaps[0][0] if snaps else None, "min_resolved": c["min_resolved"],
            "reason": (None if any(r["rate_dollars"] is not None for r in rows.values()) else
                       ("no stage has %d deals that have since closed yet" % c["min_resolved"] if rows else
                        ("no saved snapshot has a deal that has since closed" if snaps else "no snapshots saved yet")))}


def previous_period(period):
    """The window before a quota period: the prior calendar quarter for a calendar quarter, otherwise a window of
    the same length ending the day before."""
    import calendar
    s, e = date.fromisoformat(period["start"]), date.fromisoformat(period["end"])
    is_quarter = (s.day == 1 and s.month in (1, 4, 7, 10)
                  and e == date(s.year, s.month + 2, calendar.monthrange(s.year, s.month + 2)[1]))
    if is_quarter:
        m_, y_ = s.month - 3, s.year
        if m_ < 1:
            m_, y_ = m_ + 12, y_ - 1
        ps, pe = date(y_, m_, 1), date(y_, m_ + 2, calendar.monthrange(y_, m_ + 2)[1])
    else:
        pe = s - timedelta(days=1)
        ps = pe - (e - s)
    return {"start": ps.isoformat(), "end": pe.isoformat()}


def track_record(snaps, deals_now, q, asof, cfg, owner, number_for_quota):
    """For each earlier period that has ended and has a saved snapshot at least min_days_before_end days before its
    end: what the forecast said then, against what closed in that period. Observed history, never rewritten."""
    c = conf(cfg, "track_record")
    per, rows = q["period"], []
    for _ in range(c["max_periods"]):
        per = previous_period(per)
        if per["end"] >= asof:
            continue
        limit = (date.fromisoformat(per["end"]) - timedelta(days=c["min_days_before_end"])).isoformat()
        cand = [(d, ds) for d, ds in snaps if per["start"] <= d <= limit]
        if not cand:
            continue
        d, ds = cand[-1]
        qp = dict(q, period=per)
        then = number_for_quota(list(ds.values()), qp, d, cfg, owner=owner, own_quota=False)
        after = number_for_quota(deals_now, qp, per["end"], cfg, owner=owner, own_quota=False)
        r, actual = then["range"], after["range"]["closed_so_far"]
        exp = r["expected"]
        open_then = (((then.get("open_book") or {}).get("in_period") or {}).get("count"))
        nothing_open = open_then == 0   # no open deal in a lane on that snapshot, so Expected is just what had closed by then: not a test of the forecast
        rows.append({"period": per, "snapshot": d, "days_before_end": (date.fromisoformat(per["end"]) - date.fromisoformat(d)).days,
                     "floor": r["floor"], "expected": exp, "upside": r["upside"], "actual": actual, "nothing_open": nothing_open,
                     "expected_miss_pct": None if (not exp or nothing_open) else round((actual - exp) / exp, 6),
                     "inside_floor_upside": None if r["floor"] is None or r["upside"] is None else r["floor"] <= actual <= r["upside"]})
    out = {"available": bool(rows), "rows": rows}
    if not rows:
        out["reason"] = ("no earlier period that has ended has a saved snapshot at least %d days before its end"
                         % c["min_days_before_end"])
        return out
    misses = [r["expected_miss_pct"] for r in rows if r["expected_miss_pct"] is not None]
    out["n_periods"] = len(rows)
    if len(misses) >= c["min_periods_for_bias"]:
        out["average_miss_pct"] = round(sum(misses) / len(misses), 3)
        out["bias_shown"] = True
    else:
        out["bias_shown"] = False
        out["bias_reason"] = "%d period%s so far, %d needed" % (
            len(misses), "" if len(misses) == 1 else "s", c["min_periods_for_bias"])
    return out
