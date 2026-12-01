#!/usr/bin/env python3
"""Save pipeline snapshots and diff them.

  snapshot.py save --normalized n.json --dir ./snapshots --asof 2026-11-03 [--label team]
  snapshot.py diff --dir ./snapshots [--prev YYYY-MM-DD] [--cur YYYY-MM-DD] [--out movement.json]
  snapshot.py list --dir ./snapshots

Rules that keep the diff honest:
  * A snapshot stores the FULL book that was pulled (all open deals plus any recently closed ones),
    never a quarter-filtered view. Scope is applied at analysis time. Otherwise a deal that merely
    left the chosen quarters would look like it vanished.
  * Push counts are our own. A push is a close date that moved later between two snapshots. History
    before the first snapshot is unknown, and the output says so instead of showing zero.
  * A deal present last time and absent now, with no closed record in the new pull, is reported as
    "gone, unverified" (closed, deleted, or reassigned out of scope). It is never silently dropped.
  * The pipeline walk must reconcile to the cent. A non-zero residual is reported, not hidden.
"""
import argparse
import glob
import json
import os
import sys
from datetime import date

MAX_PUSH_LOG = 10
HERE = os.path.dirname(os.path.abspath(__file__))


def default_commit_labels():
    try:
        with open(os.path.join(HERE, "..", "config", "thresholds.json"), encoding="utf-8") as fh:
            return json.load(fh)["forecast"]["commit_labels"]
    except (OSError, KeyError, ValueError):
        return ["Commit"]


def money(x):
    return 0.0 if x is None else float(x)


def snap_path(d, asof):
    return os.path.join(d, "%s.json" % asof)


def list_snaps(d):
    return sorted(os.path.basename(p)[:-5] for p in glob.glob(os.path.join(d, "????-??-??.json")))


def load(d, asof):
    with open(snap_path(d, asof), encoding="utf-8") as fh:
        return json.load(fh)


def save(normalized, d, asof, label=None):
    os.makedirs(d, exist_ok=True)
    prior_dates = [x for x in list_snaps(d) if x < asof]
    prev = load(d, prior_dates[-1]) if prior_dates else None
    first_snapshot = (prev or {}).get("first_snapshot", asof)

    deals = {}
    dupes = []
    for deal in normalized["deals"]:
        did = deal.get("deal_id")
        if not did:
            continue
        if did in deals:
            dupes.append(did)
            continue
        p = (prev or {}).get("deals", {}).get(did)
        der = dict((p or {}).get("derived") or {})
        if p is None:
            der = {"first_seen": asof, "push_count": 0, "pushes": [], "stage_since": asof}
        else:
            if (deal.get("close_date") and p.get("close_date")
                    and deal["close_date"] > p["close_date"] and deal["status"] == "open"):
                der["push_count"] = der.get("push_count", 0) + 1
                der["pushes"] = (der.get("pushes", []) + [{"on": asof, "from": p["close_date"],
                                                           "to": deal["close_date"]}])[-MAX_PUSH_LOG:]
            if deal.get("stage") != p.get("stage"):
                der["stage_since"] = asof
        d_ = dict(deal)
        d_["derived"] = der
        deals[did] = d_

    doc = {"version": 1, "asof": asof, "label": label, "first_snapshot": first_snapshot,
           "mapping_hash": (normalized.get("meta") or {}).get("mapping_hash"),
           "previous_snapshot": prior_dates[-1] if prior_dates else None,
           "duplicate_ids_skipped": dupes,
           "quality": normalized.get("quality"), "deals": deals}
    replaced = os.path.exists(snap_path(d, asof))
    with open(snap_path(d, asof), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1)
    return {"path": snap_path(d, asof), "deals": len(deals), "replaced_same_day": replaced,
            "previous": doc["previous_snapshot"], "first_snapshot": first_snapshot, "duplicate_ids_skipped": len(dupes)}


def diff(prev, cur, commit_labels=None):
    commit_labels = commit_labels or default_commit_labels()
    pd, cd = prev["deals"], cur["deals"]
    mapping_changed = bool(cur.get("mapping_hash")) and prev.get("mapping_hash") != cur.get("mapping_hash")
    lane_moves, lane_moves_by_owner = {}, {}
    if mapping_changed:  # the earlier snapshot was typed under another mapping: read its deals under today's
        for k, v in pd.items():
            if k in cd and v.get("category") != cd[k].get("category"):
                key = "%s to %s" % (v.get("category") or "no lane", cd[k].get("category") or "no lane")
                lane_moves[key] = lane_moves.get(key, 0) + 1
                ow_ = cd[k].get("owner") or ""
                lane_moves_by_owner.setdefault(ow_, {})[key] = lane_moves_by_owner.setdefault(ow_, {}).get(key, 0) + 1
        pd = {k: dict(v, category=cd[k].get("category")) if k in cd else v for k, v in pd.items()}
    out = {"available": True, "prev_asof": prev["asof"], "cur_asof": cur["asof"],
           "days_between": (date.fromisoformat(cur["asof"]) - date.fromisoformat(prev["asof"])).days,
           "history_known_since": prev.get("first_snapshot"), "mapping_changed": mapping_changed, "lane_moves": lane_moves, "lane_moves_by_owner": lane_moves_by_owner,
           "new_open": [], "won": [], "lost": [], "gone_unverified": [], "reopened": [],
           "advanced": [], "regressed": [], "stage_changed_unordered": [],
           "pushed": [], "pulled_in": [], "amount_up": [], "amount_down": [],
           "category_changed": [], "owner_changed": [], "forecast_changed": [], "commit_outcomes": []}

    def brief(d):
        return {"deal_id": d["deal_id"], "name": d.get("name"), "owner": d.get("owner"),
                "category": d.get("category"), "amount": d.get("amount"), "closed_date": d.get("closed_date"),
                "forecast": d.get("forecast_category")}

    for did, c in cd.items():
        p = pd.get(did)
        if p is None:
            if c["status"] == "open":
                out["new_open"].append(brief(c))
            elif c["status"] == "won":
                out["won"].append(dict(brief(c), prev_amount=None, note="created and closed between snapshots"))
            elif c["status"] == "lost":
                out["lost"].append(dict(brief(c), prev_amount=None, note="created and closed between snapshots"))
            continue
        if p["status"] == "open" and c["status"] == "won":
            out["won"].append(dict(brief(c), prev_amount=p.get("amount"), prev_category=p.get("category"),
                                    prev_forecast=p.get("forecast_category")))
        elif p["status"] == "open" and c["status"] == "lost":
            out["lost"].append(dict(brief(c), prev_amount=p.get("amount"), prev_category=p.get("category"),
                                    prev_forecast=p.get("forecast_category")))
        elif p["status"] in ("won", "lost") and c["status"] == "open":
            out["reopened"].append(brief(c))
        if p["status"] == "open" and c["status"] == "open":
            po, co = p.get("stage_order"), c.get("stage_order")
            if p.get("stage") != c.get("stage"):
                row = dict(brief(c), from_stage=p.get("stage"), to_stage=c.get("stage"))
                if po is None or co is None:
                    out["stage_changed_unordered"].append(row)
                elif co > po:
                    out["advanced"].append(row)
                elif co < po:
                    out["regressed"].append(row)
            if p.get("close_date") and c.get("close_date") and p["close_date"] != c["close_date"]:
                days = (date.fromisoformat(c["close_date"]) - date.fromisoformat(p["close_date"])).days
                row = dict(brief(c), from_date=p["close_date"], to_date=c["close_date"], days=days,
                           push_count=(c.get("derived") or {}).get("push_count"))
                (out["pushed"] if days > 0 else out["pulled_in"]).append(row)
            pa, ca = p.get("amount"), c.get("amount")
            if money(pa) != money(ca):
                row = dict(brief(c), from_amount=pa, to_amount=ca, delta=money(ca) - money(pa))
                (out["amount_up"] if row["delta"] > 0 else out["amount_down"]).append(row)
            if p.get("forecast_category") != c.get("forecast_category"):
                out["forecast_changed"].append(dict(brief(c), from_forecast=p.get("forecast_category"),
                                                    to_forecast=c.get("forecast_category")))
            if p.get("category") != c.get("category"):
                out["category_changed"].append(dict(brief(c), from_category=p.get("category"),
                                                    to_category=c.get("category"), prev_amount=p.get("amount")))
            if p.get("owner") != c.get("owner"):
                out["owner_changed"].append(dict(brief(c), from_owner=p.get("owner"), to_owner=c.get("owner")))

    for did, p in pd.items():
        if p["status"] == "open" and did not in cd:
            out["gone_unverified"].append(dict(brief(p), note="open last time, absent from this data"))

    out["repeat_pushers_all"] = [dict(brief(c), push_count=(c.get("derived") or {}).get("push_count"))
                                 for c in cd.values() if c["status"] == "open"
                                 and ((c.get("derived") or {}).get("push_count") or 0) >= 2]

    # ---- what happened to every deal that was in Commit last time
    for did, p in pd.items():
        if p["status"] != "open" or p.get("forecast_category") not in commit_labels:
            continue
        c = cd.get(did)
        if c is None:
            outcome, pushed = "gone_unverified", False
        elif c["status"] in ("won", "lost"):
            outcome, pushed = c["status"], False
        else:
            outcome = ("still_commit" if c.get("forecast_category") in commit_labels
                       else ("cleared" if not c.get("forecast_category") else "downgraded"))
            pushed = bool(c.get("close_date") and p.get("close_date") and c["close_date"] > p["close_date"])
        out["commit_outcomes"].append({"deal_id": did, "name": p.get("name"), "owner": p.get("owner"),
                                       "category": p.get("category"), "prev_amount": p.get("amount"),
                                       "outcome": outcome, "pushed": pushed, "prev_close_date": p.get("close_date"),
                                       "closed_date": (c or {}).get("closed_date") if c and c["status"] in ("won", "lost") else None})

    # ---- pipeline walk on the open book, reconciles exactly
    def open_total(deals, cat=None):
        return sum(money(d.get("amount")) for d in deals.values()
                   if d["status"] == "open" and (cat is None or d.get("category") == cat))

    def walk(cat=None):
        def ok(r):
            return cat is None or r.get("category") == cat
        start = open_total(pd, cat)
        new = sum(money(r["amount"]) for r in out["new_open"] if ok(r))
        reopened = sum(money(r["amount"]) for r in out["reopened"] if ok(r))
        def ok_prev(r):  # a deal leaves the lane it was in LAST time, even if its category changed as it closed
            return cat is None or r.get("prev_category", r.get("category")) == cat
        won = sum(money(r["prev_amount"]) for r in out["won"] if ok_prev(r) and r["prev_amount"] is not None)
        lost = sum(money(r["prev_amount"]) for r in out["lost"] if ok_prev(r) and r["prev_amount"] is not None)
        moved_in = sum(money(r["prev_amount"]) for r in out["category_changed"] if cat is not None and r["to_category"] == cat)
        moved_out = sum(money(r["prev_amount"]) for r in out["category_changed"] if cat is not None and r["from_category"] == cat)
        gone = sum(money(r["amount"]) for r in out["gone_unverified"] if ok(r))
        up = sum(r["delta"] for r in out["amount_up"] if ok(r))
        down = sum(r["delta"] for r in out["amount_down"] if ok(r))
        end = open_total(cd, cat)
        residual = round(start + new + reopened + up + down + moved_in - moved_out - won - lost - gone - end, 2)
        return {"start_open": start, "new": new, "reopened": reopened, "amount_increases": up,
                "amount_decreases": down, "moved_in_from_other_lane": moved_in,
                "moved_out_to_other_lane": -moved_out, "won_at_prior_amount": -won,
                "lost_at_prior_amount": -lost, "gone_unverified": -gone, "end_open": end, "residual": residual}

    cats = sorted({d.get("category") for d in list(pd.values()) + list(cd.values())
                   if d.get("category")})
    out["walk"] = {"all": walk(None)}
    for c in cats:
        out["walk"][c] = walk(c)
    if out["category_changed"]:
        out["walk_note"] = ("Deals changed category between snapshots. Their dollars appear as moved in and "
                            "moved out of the lanes, not as growth or loss.")
    out["booked_vs_expected"] = [
        {"deal_id": r["deal_id"], "name": r["name"], "category": r["category"],
         "prior_amount": r["prev_amount"], "booked_amount": r["amount"],
         "delta": money(r["amount"]) - money(r["prev_amount"])}
        for r in out["won"] if r.get("prev_amount") is not None and money(r["amount"]) != money(r["prev_amount"])]
    out["counts"] = {k: len(v) for k, v in out.items() if isinstance(v, list)}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("save")
    s.add_argument("--normalized", required=True)
    s.add_argument("--dir", required=True)
    s.add_argument("--asof", required=True)
    s.add_argument("--label")
    df = sub.add_parser("diff")
    df.add_argument("--dir", required=True)
    df.add_argument("--prev")
    df.add_argument("--cur")
    df.add_argument("--out")
    ls = sub.add_parser("list")
    ls.add_argument("--dir", required=True)
    a = ap.parse_args(argv)

    if a.cmd == "save":
        with open(a.normalized, encoding="utf-8") as fh:
            n = json.load(fh)
        res_ = save(n, a.dir, a.asof, a.label)
        if res_.get("duplicate_ids_skipped"):
            print("Note: %d record(s) shared a deal id with another and were not saved in the snapshot. The review still counts "
                  "them, so history and today can differ by those records." % res_["duplicate_ids_skipped"], file=sys.stderr)
        print(json.dumps(res_, indent=1))
        return 0
    if a.cmd == "list":
        print("\n".join(list_snaps(a.dir)) or "(no snapshots)")
        return 0
    snaps = list_snaps(a.dir)
    cur_d = a.cur or (snaps[-1] if snaps else None)
    if not cur_d:
        print(json.dumps({"available": False, "reason": "no snapshots saved yet"}))
        return 0
    earlier = [x for x in snaps if x < cur_d]
    prev_d = a.prev or (earlier[-1] if earlier else None)
    if not prev_d:
        res = {"available": False, "reason": "first snapshot; nothing earlier to compare against",
               "cur_asof": cur_d}
    else:
        res = diff(load(a.dir, prev_d), load(a.dir, cur_d))
    text = json.dumps(res, indent=1)
    if not res.get("available"):
        print("No comparison available: %s." % res.get("reason"), file=sys.stderr)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
