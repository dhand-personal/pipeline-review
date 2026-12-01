#!/usr/bin/env python3
"""Stage exit criteria: define them once, check them across the whole book. Opt-in.

  criteria.py validate --criteria criteria.json
  criteria.py propose  --normalized n.json --methodology MEDDPICC [--methodology "Command of the Message"]
  criteria.py import-updater --config config.json [--pipeline "Label"]

A criterion belongs to the stage it must be met to leave. A deal sitting in a later stage has passed that stage, so
it is checked against that criterion. Only criteria with a test on a mapped field can be scored across a book.
The rest are listed and never scored; they go to deal-review for the few deals chosen for discussion.

criteria.json
  {"version": 1, "methodology": ["MEDDPICC"],
   "stages": [{"stage": "Discovery", "criteria": [
      {"id": "eb", "text": "Economic buyer identified", "origin": "rep",
       "test": {"field": "extra.economic_buyer", "op": "filled"}}]}]}

  origin     crm (read from the CRM), proposed (drafted by the skill), rep (written or edited by the user)
  confirmed  required true on a proposed criterion before it is scored. crm and rep criteria count as confirmed.
  test       optional. field is a canonical field or extra.<name>. op is filled, equals, in, min, or max_age_days.

Rules that keep the check honest:
  * Blank is not green. If a tested field is filled on too few of the deals that have passed the stage, the result is
    "field not maintained" and no deal is flagged one by one.
  * A stage with no criteria is reported as having none. It is never shown as passing.
  * Criteria that name a stage the data does not have are reported, not skipped silently.
"""
import argparse
import json
import os
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
OPS = ("filled", "equals", "in", "min", "max_age_days")
CANONICAL = ("next_step", "next_step_date", "contacts_count", "forecast_category", "last_activity_date",
             "last_inbound_date", "close_date", "amount", "source", "account", "stage_entered_date", "probability",
             "created_date")
ORIGINS = ("crm", "proposed", "rep")

# Where in the process each methodology element is usually settled: early, middle, or late third of the stages.
# These are starting suggestions the user confirms, not rules.
STARTERS = {
    "MEDDPICC": [("Identify Pain", "early", ("pain",)), ("Champion", "early", ("champion", "coach")),
                 ("Metrics", "middle", ("metrics",)), ("Decision Criteria", "middle", ("decision criteria", "evaluation")),
                 ("Decision Process", "middle", ("decision process", "buying process")),
                 ("Economic Buyer", "middle", ("economic buyer", "budget owner")),
                 ("Competition", "middle", ("competition", "competitor")),
                 ("Paper Process", "late", ("paper process", "procurement", "legal"))],
    "Command of the Message": [("Before Scenario", "early", ("before scenario", "current state")),
                               ("Negative Consequences", "early", ("negative consequence", "cost of inaction")),
                               ("Required Capabilities", "middle", ("required capabilit", "must-have")),
                               ("After Scenario", "middle", ("after scenario", "future state")),
                               ("Positive Business Outcomes", "middle", ("positive business outcome", "pbo")),
                               ("Metrics", "middle", ("metrics",)),
                               ("Differentiation", "late", ("differentiat", "how we do it"))],
    "BANT": [("Need", "early", ("need",)), ("Authority", "middle", ("authority", "decision maker")),
             ("Budget", "middle", ("budget",)), ("Timeline", "late", ("timeline", "target date"))],
    "Sandler": [("Pain", "early", ("pain",)), ("Budget", "middle", ("budget",)),
                ("Decision", "middle", ("decision",)), ("Up-Front Contract", "late", ("up-front contract", "ufc", "agreed next steps"))],
}


# ------------------------------------------------------------------ load and validate
def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def validate(doc):
    errs, warns, seen = [], [], set()
    if not isinstance(doc, dict) or not isinstance(doc.get("stages"), list):
        return ["criteria file needs a stages list"], warns
    labels = set()
    for s in doc["stages"]:
        if not s.get("stage"):
            errs.append("a stage entry has no stage label")
            continue
        if s["stage"] in labels:
            errs.append("stage listed twice: %s" % s["stage"])
        labels.add(s["stage"])
        for c in s.get("criteria", []):
            cid = c.get("id")
            if not cid or not c.get("text"):
                errs.append("a criterion in %s needs an id and text" % s["stage"])
                continue
            if cid in seen:
                errs.append("duplicate criterion id: %s" % cid)
            seen.add(cid)
            if c.get("origin") not in ORIGINS:
                errs.append("%s: origin must be one of %s" % (cid, ", ".join(ORIGINS)))
            t = c.get("test")
            if t is None:
                continue
            f, op = t.get("field", ""), t.get("op")
            if not (f.startswith("extra.") and len(f) > 6) and f not in CANONICAL:
                errs.append("%s: test field must be extra.<name> or one of %s" % (cid, ", ".join(CANONICAL)))
            if op not in OPS:
                errs.append("%s: op must be one of %s" % (cid, ", ".join(OPS)))
            elif op != "filled" and t.get("value") is None:
                errs.append("%s: op %s needs a value" % (cid, op))
            elif op in ("min", "max_age_days") and not isinstance(t.get("value"), (int, float)):
                errs.append("%s: op %s needs a number" % (cid, op))
            elif op == "in" and not isinstance(t.get("value"), list):
                errs.append("%s: op in needs a list" % cid)
    return errs, warns


def is_confirmed(c):
    return c.get("origin") in ("crm", "rep") or c.get("confirmed") is True


# ------------------------------------------------------------------ evaluate
def get(d, field):
    if field.startswith("extra."):
        return (d.get("extra") or {}).get(field[6:])
    return d.get(field)


def empty(v):
    return v is None or v == "" or v == []


def passes(d, test, asof):
    v = get(d, test["field"])
    op = test["op"]
    if empty(v):
        return False
    if op == "filled":
        return True
    if op == "equals":
        return str(v).strip().casefold() == str(test["value"]).strip().casefold()
    if op == "in":
        return str(v).strip().casefold() in {str(x).strip().casefold() for x in test["value"]}
    if op == "min":
        try:
            return float(v) >= float(test["value"])
        except (TypeError, ValueError):
            return False
    if op == "max_age_days":
        try:
            return (date.fromisoformat(asof) - date.fromisoformat(str(v)[:10])).days <= test["value"]
        except ValueError:
            return False
    return False


def evaluate(in_period, doc, book, cfg, asof, brief):
    """Check in-period open deals against the confirmed, testable criteria of every stage they have passed."""
    if not doc:
        return {"configured": False,
                "note": "Stage exit criteria are not set up. The review uses activity, next step, close date, and stage age instead.",
                "offer": "Want to set them up? It takes a few minutes and is optional."}
    errs, _ = validate(doc)
    if errs:
        raise ValueError("criteria file is invalid: " + "; ".join(errs))
    rc = cfg["reliability"]
    orders = {}
    for d in book:
        if d.get("stage") is not None and d.get("stage_order") is not None:
            orders[d["stage"]] = d["stage_order"]
    out = {"configured": True, "methodology": doc.get("methodology") or [], "stages": [], "checks": [],
           "not_testable": [], "unconfirmed": [], "stages_without_criteria": [], "warnings": [], "fail_map": {}}
    in_labels = {d.get("stage") for d in in_period}
    listed = set()
    for s in doc["stages"]:
        label = s["stage"]
        listed.add(label)
        crit = s.get("criteria", [])
        if label not in orders:
            out["warnings"].append("Criteria are saved for the stage '%s', which does not appear in this data. "
                                   "Stages may have been renamed or removed." % label)
            continue
        so = orders[label]
        past = [d for d in in_period if d.get("stage_order") is not None and d["stage_order"] > so]
        out["stages"].append({"stage": label, "order": so, "criteria": len(crit), "deals_past": len(past)})
        for c in crit:
            if not is_confirmed(c):
                out["unconfirmed"].append({"id": c["id"], "stage": label, "text": c["text"]})
                continue
            t = c.get("test")
            if t is None:
                out["not_testable"].append({"id": c["id"], "stage": label, "text": c["text"], "origin": c["origin"]})
                continue
            row = {"id": c["id"], "stage": label, "text": c["text"], "field": t["field"], "op": t["op"],
                   "deals_past": len(past), "status": None, "population": None, "failing": None, "amount": None,
                   "examples": []}
            if not past:
                row["status"] = "no_deals_past"
            else:
                pop = sum(1 for d in past if not empty(get(d, t["field"]))) / len(past)
                row["population"] = round(pop, 3)
                if pop < rc["min_population"]:
                    row["status"] = "field_not_maintained"
                else:
                    fails = [d for d in past if not passes(d, t, asof)]
                    row.update(status="scored", failing=len(fails),
                               amount=round(sum(float(d.get("amount") or 0) for d in fails), 2),
                               examples=[brief(d) for d in sorted(fails, key=lambda d: -float(d.get("amount") or 0))[
                                   :rc["example_deals"]]])
                    for d in fails:
                        out["fail_map"].setdefault(d["deal_id"], []).append(c["text"])
            out["checks"].append(row)
    for label in sorted(in_labels - listed - {None}, key=lambda x: orders.get(x, 0)):
        out["stages_without_criteria"].append(label)
    for label in listed:
        if label in orders and not doc["stages"][[x["stage"] for x in doc["stages"]].index(label)].get("criteria"):
            out["stages_without_criteria"].append(label)
    out["stages_without_criteria"] = sorted(set(out["stages_without_criteria"]), key=lambda x: orders.get(x, 0))
    scored = [c for c in out["checks"] if c["status"] == "scored" and c["failing"]]
    out["gaps"] = sorted(({"id": c["id"], "stage": c["stage"], "text": c["text"], "deals_past": c["deals_past"],
                           "failing": c["failing"], "share": round(c["failing"] / c["deals_past"], 3), "amount": c["amount"]}
                          for c in scored), key=lambda g: (-g["share"], -g["amount"]))
    multi = {k: v for k, v in out["fail_map"].items() if len(v) >= 2}
    amt = {d["deal_id"]: float(d.get("amount") or 0) for d in in_period}
    out["multi_gap"] = {"count": len(multi), "amount": round(sum(amt.get(k, 0) for k in multi), 2)}
    if out["unconfirmed"]:
        out["warnings"].append("%d proposed criteria are not confirmed yet and were not scored." % len(out["unconfirmed"]))
    return out


# ------------------------------------------------------------------ setup helpers
def propose(norm, methodologies):
    """Match methodology elements to mapped fields by label and place each in a third of the process.
    Everything returned is a proposal, marked unconfirmed. The user confirms or edits it."""
    deals = norm["deals"]
    stage_orders = {}
    for d in deals:
        if d.get("stage") is not None and d.get("stage_order") is not None and d.get("status") == "open":
            stage_orders[d["stage"]] = d["stage_order"]
    stages = [k for k, _ in sorted(stage_orders.items(), key=lambda kv: kv[1])]
    extra_fields = sorted({k for d in deals for k in (d.get("extra") or {})})
    opens = [d for d in deals if d.get("status") == "open"]
    # a criterion is checked once a deal has PASSED its stage, so the last stage cannot host one
    hosts = stages[:-1] or stages
    place = {"early": [hosts[0]] if hosts else [], "middle": [hosts[len(hosts) // 2]] if hosts else [],
             "late": [hosts[-1]] if hosts else []}
    doc = {"version": 1, "methodology": [], "stages": [{"stage": s, "criteria": []} for s in stages]}
    by = {s["stage"]: s for s in doc["stages"]}
    table, unmatched, used = [], [], set()
    for meth in methodologies:
        if meth not in STARTERS:
            raise ValueError("no starter list for %s. Known: %s" % (meth, ", ".join(sorted(STARTERS))))
        doc["methodology"].append(meth)
        for element, where, needles in STARTERS[meth]:
            hit = next((f for f in extra_fields if any(n in f.casefold().replace("_", " ") for n in needles)), None)
            pop = None
            if hit:
                pop = round(sum(1 for d in opens if not empty((d.get("extra") or {}).get(hit))) / len(opens), 3) if opens else None
            table.append({"methodology": meth, "element": element, "matched_field": hit and "extra." + hit,
                          "population_on_open_deals": pop, "suggested_stage": (place[where] or [None])[0]})
            if not hit:
                unmatched.append({"methodology": meth, "element": element})
                continue
            st = (place[where] or [None])[0]
            cid = ("%s_%s" % (meth[:4], element)).lower().replace(" ", "_").replace("/", "_")
            if st and cid not in used:
                used.add(cid)
                by[st]["criteria"].append({"id": cid, "text": "%s is filled" % element, "origin": "proposed",
                                           "confirmed": False, "test": {"field": "extra." + hit, "op": "filled"}})
    return {"criteria": doc, "field_matches": table, "unmatched_elements": unmatched,
            "note": "Nothing here is scored until the user confirms it. Matching is on field name only."}


def import_updater(cfg_doc, pipeline=None):
    """Read the stages and exit criteria from a saved crm-deal-updater config, in the shape that skill documents.
    Imported criteria have no test (the config records text, not a field check), so they are listed, not scored,
    until the user attaches a test. The user already confirmed them there, so origin is kept and they count as confirmed."""
    pls = cfg_doc.get("pipelines") or []
    if not pls:
        raise ValueError("the config has no pipelines")
    if pipeline:
        pls = [p for p in pls if p.get("label") == pipeline]
        if not pls:
            raise ValueError("no pipeline labeled %r in the config" % pipeline)
    elif len(pls) > 1:
        raise ValueError("the config has several pipelines; pass --pipeline with one of: %s"
                         % ", ".join(p.get("label", "?") for p in pls))
    stages = []
    n = 0
    for st in sorted(pls[0].get("stages") or [], key=lambda s: s.get("order", 0)):
        if st.get("closed"):
            continue
        crit = []
        for c in st.get("exit_criteria") or []:
            n += 1
            origin = c.get("origin") if c.get("origin") in ORIGINS else "rep"
            crit.append({"id": "imp_%d" % n, "text": c["text"], "origin": "rep" if origin == "proposed" else origin})
        stages.append({"stage": st.get("label"), "criteria": crit})
    fields = [{"methodology": f.get("methodology"), "element": f.get("element"), "label": (f.get("field") or {}).get("label")}
              for f in cfg_doc.get("field_map") or []]
    return {"criteria": {"version": 1, "methodology": cfg_doc.get("methodology") or [], "stages": stages},
            "available_fields": fields,
            "note": "Criteria are imported without tests. Attach a test to a criterion to have it scored across the book."}


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--criteria", required=True)
    p = sub.add_parser("propose")
    p.add_argument("--normalized", required=True)
    p.add_argument("--methodology", action="append", required=True)
    i = sub.add_parser("import-updater")
    i.add_argument("--config", required=True)
    i.add_argument("--pipeline")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "validate":
            errs, warns = validate(load(a.criteria))
            print(json.dumps({"ok": not errs, "errors": errs, "warnings": warns}, indent=1))
            return 0 if not errs else 2
        if a.cmd == "propose":
            print(json.dumps(propose(load(a.normalized), a.methodology), indent=1))
            return 0
        print(json.dumps(import_updater(load(a.config), a.pipeline), indent=1))
        return 0
    except (OSError, ValueError, KeyError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
