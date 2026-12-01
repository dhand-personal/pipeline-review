#!/usr/bin/env python3
"""Normalise raw CRM records into the canonical deal schema.

Usage:
  normalize.py --raw a.json [b.json ...] --mapping mapping.json --out normalized.json [--asof YYYY-MM-DD]
  normalize.py --raw a.json --mapping mapping.json --discover      # list distinct stage/category values

Design rules:
  * Blank is not zero. A blank amount stays None and is flagged; a literal 0 stays 0.0 and is flagged
    separately. Nothing downstream may coerce either into a healthy-looking value.
  * Nothing is guessed silently. Unmapped stages, unmapped categories, unparseable dates and amounts
    are counted in the quality report with example deal ids.
  * A mapped field that exists in no record at all is an error (the mapping is wrong), not a warning.
"""
import argparse
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone

CATEGORIES = ("new", "expansion", "renewal")
REQUIRED = ("deal_id", "name", "owner", "stage", "amount", "close_date")
OPTIONAL = ("created_date", "closed_date", "forecast_category", "last_activity_date",
            "last_inbound_date", "next_step", "next_step_date", "stage_entered_date", "source",
            "currency", "amount_home", "contacts_count", "account", "lost_reason",
            "probability", "pipeline")
TRUE = {"true", "1", "yes", "y", "t"}
# fields that say nothing about an open deal's data quality (they describe closing, or are folded into amount)
NOT_FOR_OPEN = ("closed_date", "lost_reason", "amount_home")
LIST_KEYS = ("results", "records", "data", "deals", "items")


# ---------------------------------------------------------------- loading
def unwrap(data):
    recs = None
    # connector envelope, e.g. {"status_code": 200, "body": {"records": [...]}, "url": "..."}
    if isinstance(data, dict) and isinstance(data.get("body"), (dict, list)) and "records" not in data:
        if data.get("status_code") not in (None, 200):
            raise ValueError("connector response has status_code %s, not 200" % data.get("status_code"))
        data = data["body"]
    if isinstance(data, list):
        recs = data
    elif isinstance(data, dict):
        for k in LIST_KEYS:
            v = data.get(k)
            if isinstance(v, list):
                recs = v
                break
            if isinstance(v, dict) and isinstance(v.get("items"), list):
                recs = v["items"]
                break
    if recs is None:
        raise ValueError("Could not find a list of records. Expected a JSON list or an object with one of: "
                         + ", ".join(LIST_KEYS))
    out = []
    for r in recs:
        if isinstance(r, dict) and isinstance(r.get("properties"), dict):  # HubSpot shape
            flat = dict(r["properties"])
            flat.setdefault("id", r.get("id"))
            flat.setdefault("hs_object_id", r.get("id"))
            out.append(flat)
        else:
            out.append(r)
    return out


def load_records(path):
    if path.lower().endswith(".csv"):
        with open(path, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    with open(path, encoding="utf-8") as f:
        return unwrap(json.load(f))


# ---------------------------------------------------------------- field access
def blank(v):
    return v is None or (isinstance(v, str) and v.strip() == "")


def has(rec, path):
    if not path:
        return False
    if path in rec:
        return True
    cur = rec
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False
    return True


def get(rec, path):
    if not path:
        return None
    if path in rec:
        cur = rec[path]
    else:
        cur = rec
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return None
    if isinstance(cur, dict):  # e.g. Pipedrive owner objects
        for k in ("name", "label", "value", "id"):
            if not blank(cur.get(k)):
                return cur[k]
        return None
    return cur


def truthy(v):
    return str(v).strip().lower() in TRUE


# ---------------------------------------------------------------- parsing
def parse_date(v, fmt=None):
    """Return (iso_date or None, issue or None)."""
    if blank(v):
        return None, None
    if not isinstance(v, bool) and (isinstance(v, (int, float)) or
                                    (isinstance(v, str) and re.fullmatch(r"\d{10,13}", v.strip()))):
        n = float(v)
        if n > 1e11:
            n /= 1000.0
        return datetime.fromtimestamp(n, tz=timezone.utc).date().isoformat(), None
    s = str(v).strip()
    if fmt:
        try:
            return datetime.strptime(s, fmt).date().isoformat(), None
        except ValueError:
            return None, "unparseable_date"
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat(), None
        except ValueError:
            return None, "unparseable_date"
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", s)
    if m:
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        y = y + 2000 if y < 100 else y
        issue = "ambiguous_date_format" if (a <= 12 and b <= 12 and a != b) else None
        for mo, dy in ((a, b), (b, a)):  # US month/day first, day/month as fallback
            try:
                return date(y, mo, dy).isoformat(), issue
            except ValueError:
                continue
    return None, "unparseable_date"


def parse_amount(v):
    """Return (float or None, issue or None). Blank -> None. Zero stays 0.0."""
    if blank(v):
        return None, None
    if isinstance(v, bool):
        return None, "unparseable_amount"
    if isinstance(v, (int, float)):
        return float(v), None
    raw = str(v).strip()
    neg = raw.startswith("(") and raw.endswith(")")
    s = re.sub(r"[^\d.,\-]", "", raw)
    # "1.200,50" or "1200,5": decimal comma. Refuse to guess.
    if re.search(r",\d{1,2}$", s) or ("," in s and "." in s and s.rfind(",") > s.rfind(".")):
        return None, "ambiguous_number_format"
    s = s.replace(",", "")
    try:
        n = float(s)
    except ValueError:
        return None, "unparseable_amount"
    return (-n if neg else n), None


# ---------------------------------------------------------------- mapping checks
def check_mapping(mapping, discover=False):
    errs = []
    fields = mapping.get("fields") or {}
    for k in REQUIRED:
        if not fields.get(k):
            errs.append("mapping.fields.%s is required" % k)
    for k in fields:
        if k not in REQUIRED and k not in OPTIONAL:
            errs.append("mapping.fields.%s is not a canonical field" % k)
    rules = (mapping.get("category_rules") or {})
    for r in rules.get("rules", []):
        if r.get("category") not in CATEGORIES:
            errs.append("category rule has category %r; allowed: %s" % (r.get("category"), ", ".join(CATEGORIES)))
        if not r.get("field") or not (r.get("equals") or r.get("contains")):
            errs.append("each category rule needs 'field' and 'equals' or 'contains'")
    if rules.get("default") and rules["default"] not in CATEGORIES + ("exclude",):
        errs.append("category_rules.default must be one of %s, or exclude" % ", ".join(CATEGORIES))
    sr = mapping.get("status_rule")
    if sr:
        if sr.get("type") == "flags":
            if not sr.get("closed_field") or not sr.get("won_field"):
                errs.append("status_rule type 'flags' needs closed_field and won_field")
        elif sr.get("type") == "value":
            if not sr.get("field"):
                errs.append("status_rule type 'value' needs field")
        else:
            errs.append("status_rule.type must be 'flags' or 'value'")
    elif not discover and not any((v or {}).get("kind") for v in (mapping.get("stage_map") or {}).values()
                                  if isinstance(v, dict)):
        errs.append("need either status_rule or stage_map entries with kind open/won/lost")
    return errs


def mapped_paths(mapping):
    paths = dict(mapping.get("fields") or {})
    for i, r in enumerate((mapping.get("category_rules") or {}).get("rules", [])):
        paths["category_rule_%d" % i] = r.get("field")
    sr = mapping.get("status_rule") or {}
    for k in ("closed_field", "won_field", "field"):
        if sr.get(k):
            paths["status_rule." + k] = sr[k]
    for k, p in (mapping.get("extra_fields") or {}).items():
        paths["extra." + k] = p
    return paths


# ---------------------------------------------------------------- deal build
def status_of(rec, mapping, stage_raw):
    sr = mapping.get("status_rule")
    if sr:
        if sr["type"] == "flags":
            if not truthy(get(rec, sr["closed_field"])):
                return "open"
            return "won" if truthy(get(rec, sr["won_field"])) else "lost"
        val = str(get(rec, sr["field"]) or "").strip().lower()
        for st in ("open", "won", "lost"):
            if val in [str(x).lower() for x in sr.get(st, [])]:
                return st
        return "unknown"
    sm = (mapping.get("stage_map") or {}).get(str(stage_raw))
    if isinstance(sm, dict) and sm.get("kind") in ("open", "won", "lost"):
        return sm["kind"]
    return "unknown"


def category_of(rec, mapping):
    rules = mapping.get("category_rules") or {}
    for r in rules.get("rules", []):
        v = get(rec, r["field"])
        if blank(v):
            continue
        text = str(v).strip().lower()
        if text in [str(x).strip().lower() for x in r.get("equals", [])]:
            return r["category"], None
        if any(str(x).strip().lower() in text for x in r.get("contains", []) if str(x).strip()):
            return r["category"], None
    if rules.get("default") == "exclude":   # a deliberate choice: these deals sit in no quota and the review says so
        return None, "category_excluded"
    if rules.get("default"):
        return rules["default"], "category_defaulted"
    return None, "unmapped_category"


def placed_value(rec, mapping):
    """The raw field value of the rule that placed the deal (for example the Type text), so the review can say what a rule moved."""
    for r in (mapping.get("category_rules") or {}).get("rules", []):
        v = get(rec, r["field"])
        if blank(v):
            continue
        text = str(v).strip().lower()
        if text in [str(x).strip().lower() for x in r.get("equals", [])] or \
           any(str(x).strip().lower() in text for x in r.get("contains", []) if str(x).strip()):
            return None if r["field"] in ("dealname", "Name", "name") else str(v).strip()
    return None


def forecast_label(v):
    """HubSpot stores COMMIT or BEST_CASE, Salesforce stores Commit or Best Case. One spelling downstream."""
    return re.sub(r"\s+", " ", str(v).replace("_", " ").strip()).title()


def build_deal(rec, mapping, asof):
    f = mapping["fields"]
    fmt = mapping.get("date_format")
    issues = []

    def d(name):
        iso, iss = parse_date(get(rec, f.get(name)), fmt)
        if iss:
            issues.append("%s:%s" % (iss, name))
        return iso

    stage_raw = get(rec, f["stage"])
    stage_raw_s = None if blank(stage_raw) else str(stage_raw)
    sm = (mapping.get("stage_map") or {}).get(stage_raw_s)
    if isinstance(sm, str):
        sm = {"label": sm}
    status = status_of(rec, mapping, stage_raw_s)
    amt_raw, iss = parse_amount(get(rec, f["amount"]))
    if iss:
        issues.append("%s:amount" % iss)
    amt_home = None
    if f.get("amount_home"):
        amt_home, iss = parse_amount(get(rec, f["amount_home"]))
        if iss:
            issues.append("%s:amount_home" % iss)
    amount = amt_home if amt_home is not None else amt_raw
    cat, ciss = category_of(rec, mapping)
    if ciss:
        issues.append(ciss)

    deal = {
        "deal_id": str(get(rec, f["deal_id"])) if not blank(get(rec, f["deal_id"])) else None,
        "name": get(rec, f["name"]),
        "owner": None if blank(get(rec, f["owner"])) else
                 (mapping.get("owner_names") or {}).get(str(get(rec, f["owner"])), str(get(rec, f["owner"]))),
        "owner_id": None if blank(get(rec, f["owner"])) else str(get(rec, f["owner"])),
        "status": status,
        "stage": (sm or {}).get("label", stage_raw_s),
        "stage_order": (sm or {}).get("order"),
        "stage_raw": stage_raw_s,
        "category": cat,
        "placed_by": placed_value(rec, mapping) if cat and not ciss else None,
        "amount": amount,
        "amount_raw": amt_raw,
        "currency": None if not f.get("currency") or blank(get(rec, f["currency"])) else str(get(rec, f["currency"])),
        "close_date": d("close_date"),
    }
    for k in OPTIONAL:
        if k in ("currency", "amount_home") or k not in f:
            continue
        if k.endswith("_date"):
            deal[k] = d(k)
        else:
            v = get(rec, f[k])
            deal[k] = None if blank(v) else v
            if k == "forecast_category" and deal[k] is not None:
                deal[k] = forecast_label(deal[k])
    if ciss == "category_excluded":   # the Type value that was left out, so the review can name it
        rf_ = next((r_["field"] for r_ in (mapping.get("category_rules") or {}).get("rules", []) if r_.get("field")), None)
        deal["type_label"] = None if not rf_ or blank(get(rec, rf_)) else str(get(rec, rf_)).strip()
    deal["extra"] = {k: (None if blank(get(rec, p)) else get(rec, p))
                     for k, p in (mapping.get("extra_fields") or {}).items()}

    if status in ("won", "lost") and not deal.get("closed_date"):
        deal["closed_date"] = deal["close_date"]
        deal["closed_date_source"] = "close_date"

    # record-level issues, open deals only where it matters
    if not deal["deal_id"]:
        issues.append("missing_deal_id")
    if status == "unknown":
        issues.append("unknown_status")
    if status == "open":
        if deal["amount"] is None:
            issues.append("missing_amount")
        elif deal["amount"] == 0:
            issues.append("zero_amount")
        elif deal["amount"] < 0:
            issues.append("negative_amount")
        if not deal["close_date"]:
            issues.append("missing_close_date")
        elif asof and deal["close_date"] < asof:
            issues.append("past_due")
        if not deal["owner"]:
            issues.append("missing_owner")
        if sm is None and mapping.get("stage_map") is not None:
            issues.append("unmapped_stage:%s" % stage_raw_s)
    deal["issues"] = issues
    return deal


def discover(records, mapping):
    out = {}
    f = mapping.get("fields") or {}
    out["stage_values"] = list(Counter(str(get(r, f.get("stage"))) for r in records).items())   # in the order the stages first appear, which is the tie order
    if f.get("probability"):   # the CRM's own probability per stage, so the stage order can be set from it without reading the raw file by hand
        probs = {}
        for r in records:
            probs.setdefault(str(get(r, f.get("stage"))), Counter())[str(get(r, f["probability"]))] += 1
        out["stage_probability"] = {k: v.most_common(1)[0][0] for k, v in probs.items()}
    out["category_fields"] = {}
    for r_ in (mapping.get("category_rules") or {}).get("rules", []):
        out["category_fields"][r_["field"]] = Counter(str(get(r, r_["field"])) for r in records).most_common()
    if f.get("pipeline"):
        out["pipeline_values"] = Counter(str(get(r, f["pipeline"])) for r in records).most_common()
    sr = mapping.get("status_rule") or {}
    if sr.get("field"):
        out["status_values"] = Counter(str(get(r, sr["field"])) for r in records).most_common()
    if f.get("currency"):
        out["currency_values"] = Counter(str(get(r, f["currency"])) for r in records).most_common()
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", nargs="+", required=True)
    ap.add_argument("--mapping", required=True)
    ap.add_argument("--out")
    ap.add_argument("--asof", help="YYYY-MM-DD, enables past_due flag")
    ap.add_argument("--discover", action="store_true")
    ap.add_argument("--exclude-unmapped", action="store_true",
                    help="leave deals whose type no rule places out of every quota, by choice, instead of stopping to ask. "
                         "The review is then marked Provisional. Ignored when the mapping already sets a default type.")
    ap.add_argument("--snapshots", help="snapshot folder: owner ids with no name in the mapping take the name an earlier snapshot "
                    "holds for the same owner id, so a HubSpot run shows names and lines up with its own history")
    ap.add_argument("--control", help="JSON file or inline JSON of independently sourced control totals: "
                    '{"open":{"count":N,"amount":X},"closed":{"count":N,"amount":X}}')
    a = ap.parse_args(argv)

    with open(a.mapping, encoding="utf-8") as fh:
        mapping = json.load(fh)
    if a.exclude_unmapped:
        cr_ = mapping.setdefault("category_rules", {})
        if cr_.get("default"):
            print("NOTE: --exclude-unmapped ignored, the mapping already sets a default type (%s)." % cr_["default"])
        else:
            cr_["default"] = "exclude"
            try:   # saved, so a later run on this mapping stays Provisional instead of stopping to ask again
                with open(a.mapping, "w", encoding="utf-8") as fh:
                    json.dump(mapping, fh, indent=2)
                saved_ = " The mapping file now says so (category_rules.default = \"exclude\"); remove it once someone says what those types mean."
            except OSError:
                saved_ = " The mapping file could not be updated, so pass the flag again next run."
            print("NOTE: --exclude-unmapped is on. Deals whose type no rule places are EXCLUDED from every quota by choice, "
                  "not defaulted into a lane. The review will be marked Provisional." + saved_)
    if a.snapshots and not os.path.isdir(a.snapshots):
        print("NOTE: snapshot folder %s does not exist yet, so no owner names were taken from earlier snapshots." % a.snapshots)
    if a.snapshots and os.path.isdir(a.snapshots):
        learned = {}
        for fn in sorted((f for f in os.listdir(a.snapshots) if f.endswith(".json")), reverse=True):
            try:
                sd = json.load(open(os.path.join(a.snapshots, fn), encoding="utf-8"))
            except (ValueError, OSError):
                continue
            for dd in (sd.get("deals") or {}).values():
                oid, on = dd.get("owner_id"), dd.get("owner")
                if oid and on and str(on) != str(oid) and str(oid) not in learned:
                    learned[str(oid)] = str(on)
        have = mapping.setdefault("owner_names", {})
        new = {k: v for k, v in learned.items() if k not in have}
        if new:
            have.update(new)
            with open(a.mapping, "w", encoding="utf-8") as fh:   # kept in the mapping, so a later run without --snapshots still shows names
                json.dump(mapping, fh, indent=2)
            print("NOTE: owner names for %d owner id(s) taken from earlier snapshots: %s." %
                  (len(new), ", ".join("%s = %s" % kv for kv in sorted(new.items())[:5])))
    errs = check_mapping(mapping, a.discover)
    if errs:
        print("MAPPING ERRORS:\n  " + "\n  ".join(errs), file=sys.stderr)
        return 2
    records = []
    for p in a.raw:
        try:
            records.extend(load_records(p))
        except (ValueError, OSError) as e:
            print("Cannot read %s: %s" % (p, e), file=sys.stderr)
            return 2
    if not records:
        print("No records found in input.", file=sys.stderr)
        return 2

    fl = mapping["fields"]
    id_from_name = False
    if fl.get("deal_id") and not any(has(r, fl["deal_id"]) for r in records) and fl.get("name") \
            and any(has(r, fl["name"]) for r in records):
        print("Note: no %r column, so deal names are used as deal ids. Rows with the same name are all kept and numbered, "
              "and a renamed deal looks new on the next run. Add an ID column to the sheet to avoid that." % fl["deal_id"],
              file=sys.stderr)
        fl["deal_id"] = fl["name"]
        id_from_name = True
    sr = mapping.get("status_rule") or {}
    sm_kinds = any(isinstance(v, dict) and v.get("kind") in ("open", "won", "lost")
                   for v in (mapping.get("stage_map") or {}).values())
    if sr.get("type") == "value" and sr.get("field") and not any(has(r, sr["field"]) for r in records):
        if a.discover:
            mapping.pop("status_rule")
        elif sm_kinds:
            print("Note: no %r column in the data, so open, won and lost come from the kind given to each stage in stage_map."
                  % sr["field"], file=sys.stderr)
            mapping.pop("status_rule")
        else:
            print("The data has no %r column, and stage_map gives no stage a kind of open, won or lost. Add a kind to each "
                  "stage in stage_map (run --discover to list the stages)." % sr["field"], file=sys.stderr)
            return 2

    if a.discover:
        json.dump(discover(records, mapping), sys.stdout, indent=1)
        print()
        return 0

    missing = [(k, p) for k, p in mapped_paths(mapping).items()
               if p and not any(has(r, p) for r in records)]
    hard = [m for m in missing if m[0] in REQUIRED or m[0].startswith(("status_rule", "category_rule"))]
    if hard:
        keys = sorted({k for r in records[:50] for k in r})
        print("MAPPED FIELDS NOT FOUND IN ANY RECORD (mapping is probably wrong):\n  "
              + "\n  ".join("%s -> %s" % m for m in hard)
              + "\nKeys present in the data: " + ", ".join(keys[:80]), file=sys.stderr)
        return 2

    deals = [build_deal(r, mapping, a.asof) for r in records]
    if id_from_name:
        seen_ids = Counter()
        for d_ in deals:
            seen_ids[d_["deal_id"]] += 1
            if seen_ids[d_["deal_id"]] > 1:
                d_["deal_id"] = "%s (%d)" % (d_["deal_id"], seen_ids[d_["deal_id"]])
                d_["issues"].append("same_name_as_another_row")

    ids = Counter(d["deal_id"] for d in deals if d["deal_id"])
    dups = [i for i, c in ids.items() if c > 1]
    issue_ids = defaultdict(list)
    for d_ in deals:
        for i in d_["issues"]:
            issue_ids[i].append(d_["deal_id"])
    for i in dups:
        issue_ids["duplicate_deal_id"].append(i)
    currencies = Counter(d_["currency"] for d_ in deals if d_["currency"])
    quality = {
        "records": len(deals),
        "by_status": dict(Counter(d_["status"] for d_ in deals)),
        "open_by_category": dict(Counter(d_["category"] or "unmapped" for d_ in deals if d_["status"] == "open")),
        "issues": {k: {"count": len(v), "examples": v[:5]} for k, v in sorted(issue_ids.items())},
        "currencies": dict(currencies),
        "optional_fields_not_mapped": [k for k in OPTIONAL if k not in mapping["fields"]],
        "optional_fields_not_found": [k for k, p in missing if k not in REQUIRED and k in OPTIONAL],
    }
    if len(currencies) > 1 and not mapping["fields"].get("amount_home"):
        quality["warning_multi_currency"] = ("Several currencies and no home-currency amount field mapped. "
                                             "Do not sum amount across currencies.")
    open_deals = [d_ for d_ in deals if d_["status"] == "open"]
    quality["population_open_deals"] = {
        k: {"filled": sum(1 for d_ in open_deals if d_.get(k) not in (None, "")), "of": len(open_deals)}
        for k in OPTIONAL if k in mapping["fields"] and k not in NOT_FOR_OPEN
        and k not in [f_ for f_, p_ in (mapping["fields"] or {}).items()
                      if f_ in OPTIONAL and p_ and not any(has(r, p_) for r in records)]}
    quality["population_open_deals"]["category"] = {
        "filled": sum(1 for d_ in open_deals if d_["category"]), "of": len(open_deals)}
    control_failed = False
    if a.control:
        ctl = json.loads(a.control) if a.control.lstrip().startswith("{") else json.load(open(a.control))
        closed_deals = [d_ for d_ in deals if d_["status"] in ("won", "lost")]
        got = {"open": {"count": len(open_deals), "amount": round(sum(d_["amount"] or 0 for d_ in open_deals), 2)},
               "closed": {"count": len(closed_deals), "amount": round(sum(d_["amount"] or 0 for d_ in closed_deals), 2)}}
        diffs = []
        for grp in ("open", "closed"):
            for k in ("count", "amount"):
                if grp in ctl and k in ctl[grp] and abs(float(ctl[grp][k]) - got[grp][k]) > 0.005:
                    diffs.append("%s %s: control %s, normalised %s" % (grp, k, ctl[grp][k], got[grp][k]))
        # Optional finer controls. They catch a mistyped stage or close date that leaves count and amount intact.
        for grp, keyfn in (("open_by_stage", lambda d_: d_["stage_raw"] or "none"),
                           ("open_by_close_month", lambda d_: (d_["close_date"] or "none")[:7])):
            if grp not in ctl:
                continue
            have = defaultdict(lambda: {"count": 0, "amount": 0.0})
            for d_ in open_deals:
                h = have[keyfn(d_)]
                h["count"] += 1
                h["amount"] = round(h["amount"] + (d_["amount"] or 0), 2)
            got[grp] = dict(have)
            for key in sorted(set(ctl[grp]) | set(have)):
                want = ctl[grp].get(key, {"count": 0, "amount": 0})
                have_k = have.get(key, {"count": 0, "amount": 0.0})
                if int(want.get("count", 0)) != have_k["count"] or abs(float(want.get("amount", 0)) - have_k["amount"]) > 0.005:
                    diffs.append("%s %s: control %s deals %s, normalised %s deals %s"
                                 % (grp, key, want.get("count", 0), want.get("amount", 0), have_k["count"], have_k["amount"]))
        quality["control"] = {"ok": not diffs, "expected": ctl, "got": got, "differences": diffs}
        control_failed = bool(diffs)
    open_orders = [v["order"] for v in (mapping.get("stage_map") or {}).values()
                   if isinstance(v, dict) and v.get("kind") == "open" and isinstance(v.get("order"), (int, float))]
    import hashlib
    mh = hashlib.sha1(json.dumps([mapping.get("category_rules"), mapping.get("status_rule"), mapping.get("stage_map")],
                                 sort_keys=True).encode()).hexdigest()[:12]
    out = {"meta": {"asof": a.asof, "mapping_crm": mapping.get("crm"), "source_files": a.raw, "mapping_hash": mh,
                    "absent_fields": [k for k, p_ in (mapping.get("fields") or {}).items()
                                      if k in OPTIONAL and p_ and not any(has(r, p_) for r in records)],
                    # the open stages the team configured, so a stage's position does not depend on which stages
                    # happen to hold deals today
                    "open_stage_range": [min(open_orders), max(open_orders)] if len(set(open_orders)) > 1 else None},
           "deals": deals, "quality": quality}
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
    else:
        json.dump(out, sys.stdout, indent=1)
    if control_failed:
        print("CONTROL TOTALS DO NOT MATCH. The data in the file is not the data in the CRM:\n  "
              + "\n  ".join(quality["control"]["differences"]), file=sys.stderr)
    print("QUALITY REPORT (full copy in the output file under 'quality'):", file=sys.stderr)
    print("  control: %s" % ("not supplied" if "control" not in quality
                             else ("matched" if quality["control"]["ok"] else "DID NOT MATCH")), file=sys.stderr)
    for k, v in quality["issues"].items():
        print("  %s: %d (e.g. %s)" % (k, v["count"], ", ".join(map(str, v["examples"][:3]))), file=sys.stderr)
    if quality.get("warning_multi_currency"):
        print("  " + quality["warning_multi_currency"], file=sys.stderr)
    unt = sum(1 for d_ in open_deals if not d_["category"] and "category_excluded" not in d_.get("issues", []))
    try:
        lim = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config",
                                          "thresholds.json")))["book"]["uncategorized_share_stop"]
    except (OSError, KeyError, ValueError):
        lim = 0.2
    if open_deals and unt / len(open_deals) >= lim:
        print("  STOP AND ASK: %d of %d open %s no usable deal type. Ask the user how to treat them before "
              "reviewing. Do not default them to new on your own."
              % (unt, len(open_deals), "deal has" if len(open_deals) == 1 else "deals have"), file=sys.stderr)
    pop = quality["population_open_deals"]
    absent_ = [k for k, p_ in (mapping["fields"] or {}).items() if k in OPTIONAL and p_ and not any(has(r, p_) for r in records)]
    if absent_:
        print("  not in this data at all: " + ", ".join(absent_), file=sys.stderr)
    print("  filled on open deals (the whole file, every open deal, not only those in a lane): " + ", ".join("%s %d/%d" % (k, v["filled"], v["of"]) for k, v in pop.items()),
          file=sys.stderr)
    print("normalised %d records; open=%d won=%d lost=%d unknown=%d; issue types=%d"
          % (len(deals), quality["by_status"].get("open", 0), quality["by_status"].get("won", 0),
             quality["by_status"].get("lost", 0), quality["by_status"].get("unknown", 0),
             len(quality["issues"])), file=sys.stderr)
    return 3 if control_failed else 0


if __name__ == "__main__":
    sys.exit(main())
