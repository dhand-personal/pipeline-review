#!/usr/bin/env python3
"""Quota records: validate, resolve, and report period status.

  quota.py validate --file quota.json
  quota.py resolve  --file quota.json --asof 2026-11-03 [--owner "Name"]

A quota file is asked for at run time and saved locally; it is never read from the CRM. Shape:

{"quotas": [{
   "id": "q4-new-team",
   "label": "Q4 new business",
   "owner": null,                      # null = team quota, otherwise the rep's name as it appears in deals
   "period": {"start": "2026-10-01", "end": "2026-12-31"},
   "includes": ["new"],                # which deal categories count: new, expansion, renewal
   "kind": "dollars",                  # dollars | retention_pct
   "target": 500000,                   # dollars, or the percentage (e.g. 92) when kind is retention_pct
   "base": null,                       # renewing dollars in the period; required for retention_pct
   "currency": "USD"
}]}

New and renewal are separate quotas on purpose: they are often different numbers on different bases, and
merging them hides which lane is short. A 'total' view is only produced when the user supplies one.
"""
import argparse
import json
import sys
from datetime import date

CATEGORIES = ("new", "expansion", "renewal")
KINDS = ("dollars", "retention_pct")


def d(s):
    return date.fromisoformat(s)


def validate(doc):
    errs, warns = [], []
    qs = doc.get("quotas")
    if not isinstance(qs, list) or not qs:
        return ["file must contain a non-empty 'quotas' list"], warns
    seen = set()
    for i, q in enumerate(qs):
        tag = q.get("id") or "#%d" % i
        if not q.get("id"):
            errs.append("%s: missing id" % tag)
        elif q["id"] in seen:
            errs.append("%s: duplicate id" % tag)
        seen.add(q.get("id"))
        try:
            s, e = d(q["period"]["start"]), d(q["period"]["end"])
            if s > e:
                errs.append("%s: period start is after end" % tag)
            else:
                n = (e - s).days + 1
                if n < 28:
                    warns.append("%s: period is only %d days; confirm this is right" % (tag, n))
                if n > 366:
                    warns.append("%s: period is %d days, longer than a year; confirm" % (tag, n))
        except (KeyError, TypeError, ValueError):
            errs.append("%s: period needs ISO start and end dates (YYYY-MM-DD)" % tag)
            continue
        inc = q.get("includes")
        if not inc or not set(inc) <= set(CATEGORIES):
            errs.append("%s: includes must be a non-empty subset of %s" % (tag, list(CATEGORIES)))
        kind = q.get("kind", "dollars")
        if kind not in KINDS:
            errs.append("%s: kind must be one of %s" % (tag, list(KINDS)))
        t = q.get("target")
        if not isinstance(t, (int, float)) or isinstance(t, bool) or t <= 0:
            errs.append("%s: target must be a positive number" % tag)
        elif kind == "retention_pct":
            if t > 200:
                errs.append("%s: retention target of %s looks like dollars, not a percentage" % (tag, t))
            b = q.get("base")
            if not isinstance(b, (int, float)) or isinstance(b, bool) or b <= 0:
                errs.append("%s: retention_pct needs 'base' (renewing dollars in the period)" % tag)
            if "renewal" not in (inc or []):
                errs.append("%s: retention_pct must include 'renewal'" % tag)
        elif kind == "dollars" and t < 1000:
            warns.append("%s: dollar target of %s is very small; confirm units (thousands?)" % (tag, t))
        nt = q.get("next_target")
        if nt is not None and (not isinstance(nt, (int, float)) or isinstance(nt, bool) or nt <= 0):
            errs.append("%s: next_target must be a positive dollar number when given" % tag)
        elif nt is not None and kind != "dollars":
            errs.append("%s: next_target is for dollar quotas only" % tag)
    # the same owner, overlapping dates, sharing a category: the same deal would count toward two quotas
    for i, a in enumerate(qs):
        for b in qs[i + 1:]:
            try:
                overlap = d(a["period"]["start"]) <= d(b["period"]["end"]) and d(b["period"]["start"]) <= d(a["period"]["end"])
            except (KeyError, TypeError, ValueError):
                continue
            shared = set(a.get("includes") or []) & set(b.get("includes") or [])
            if overlap and a.get("owner") == b.get("owner") and shared:
                errs.append("%s and %s overlap for the same owner and both count %s; one deal would count twice"
                            % (a.get("id"), b.get("id"), sorted(shared)))
    return errs, warns


def target_dollars(q):
    if q.get("kind", "dollars") == "retention_pct":
        return round(q["base"] * q["target"] / 100.0, 2)
    return float(q["target"])


def period_status(q, asof):
    s, e, a = d(q["period"]["start"]), d(q["period"]["end"]), d(asof)
    total = (e - s).days + 1
    if a < s:
        state, elapsed = "not_started", 0
    elif a > e:
        state, elapsed = "ended", total
    else:
        state, elapsed = "in_progress", (a - s).days + 1
    return {"state": state, "days_total": total, "days_elapsed": elapsed,
            "days_remaining": max(total - elapsed, 0), "pct_elapsed": round(100.0 * elapsed / total, 1)}


def resolve(doc, asof, owner=None):
    """Quotas whose period contains asof. A rep's own quota wins over the team quota for the same
    categories; team quotas are returned too so a rep can see the team number if they ask."""
    hits = []
    for q in doc["quotas"]:
        if d(q["period"]["start"]) <= d(asof) <= d(q["period"]["end"]):
            if owner is None or q.get("owner") in (None, owner):
                hits.append(dict(q, target_dollars=target_dollars(q), status=period_status(q, asof)))
    return hits


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["validate", "resolve"])
    ap.add_argument("--file", required=True)
    ap.add_argument("--asof")
    ap.add_argument("--owner")
    a = ap.parse_args(argv)
    with open(a.file, encoding="utf-8") as fh:
        doc = json.load(fh)
    errs, warns = validate(doc)
    if a.cmd == "validate":
        print(json.dumps({"ok": not errs, "errors": errs, "warnings": warns}, indent=1))
        return 0 if not errs else 2
    if errs:
        print(json.dumps({"ok": False, "errors": errs}, indent=1))
        return 2
    if not a.asof:
        print("--asof required", file=sys.stderr)
        return 2
    print(json.dumps({"quotas": resolve(doc, a.asof, a.owner), "warnings": warns}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
