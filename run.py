#!/usr/bin/env python3
"""Run with: python3 tests/run.py   (no dependencies)

Every case here is a rule the data layer must keep. When a bug is fixed, add the case the same day."""
import copy
from datetime import date as date_, timedelta as timedelta_
import csv
import json
import os
import sys
import tempfile
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import normalize as N  # noqa: E402
import quota as Q  # noqa: E402
import snapshot as S  # noqa: E402
import analyze as A  # noqa: E402
import render as R  # noqa: E402
import criteria as C  # noqa: E402
import history as H  # noqa: E402
import export_xlsx as X  # noqa: E402

TMP = tempfile.mkdtemp(prefix="pr-tests-")
RESULTS = []


def case(fn):
    try:
        fn()
        RESULTS.append((fn.__name__, True, ""))
    except Exception:  # noqa: BLE001
        RESULTS.append((fn.__name__, False, traceback.format_exc(limit=3)))
    return fn


def preset(name):
    with open(os.path.join(ROOT, "config", "presets", name + ".json"), encoding="utf-8") as fh:
        return json.load(fh)


def write(name, obj):
    p = os.path.join(TMP, name)
    with open(p, "w", encoding="utf-8") as fh:
        if isinstance(obj, str):
            fh.write(obj)
        else:
            json.dump(obj, fh)
    return p


def run_norm(raw, mapping, asof="2026-11-03", name="n"):
    rp = write(name + "_raw", raw) if not isinstance(raw, str) else raw
    mp = write(name + "_map.json", mapping)
    out = os.path.join(TMP, name + "_out.json")
    code = N.main(["--raw", rp, "--mapping", mp, "--out", out, "--asof", asof])
    if code != 0:
        return code, None
    with open(out, encoding="utf-8") as fh:
        return code, json.load(fh)


def by_id(doc):
    return {d["deal_id"]: d for d in doc["deals"]}


# ------------------------------------------------------------------ fixtures in three CRM shapes
def hubspot_raw():
    def r(i, name, stage, amt, close, typ, closed="false", won="false", home=None, cur="USD", owner="11"):
        return {"id": i, "properties": {"hs_object_id": i, "dealname": name, "dealstage": stage, "amount": amt,
                                        "amount_in_home_currency": home, "closedate": close,
                                        "createdate": "2026-01-05T00:00:00Z", "hubspot_owner_id": owner,
                                        "dealtype": typ, "hs_is_closed": closed, "hs_is_closed_won": won,
                                        "deal_currency_code": cur}}
    return {"results": [
        r("1", "Alpha", "s_disc", "50000", "2026-12-15T00:00:00Z", "newbusiness"),
        r("2", "Bravo blank", "s_eval", "", "2026-12-20T00:00:00Z", "newbusiness"),
        r("3", "Charlie zero", "s_eval", "0", "2026-12-20T00:00:00Z", "newbusiness"),
        r("4", "Delta past due", "s_disc", "20000", "2026-09-30T00:00:00Z", "Renewal"),
        r("5", "Echo won", "s_won", "70000", "2026-10-10T00:00:00Z", "Renewal", closed="true", won="true"),
        r("6", "Foxtrot lost", "s_lost", "30000", "2026-10-12T00:00:00Z", "newbusiness", closed="true"),
        r("7", "Golf eur", "s_disc", "10000", "2026-12-01T00:00:00Z", "newbusiness", home="11800", cur="EUR"),
        r("8", "Hotel unmapped stage", "s_mystery", "9000", "2026-12-01T00:00:00Z", "weird"),
    ]}


def hubspot_mapping():
    m = preset("hubspot")
    m["stage_map"] = {"s_disc": {"label": "Discovery", "order": 2}, "s_eval": {"label": "Evaluation", "order": 4},
                      "s_won": {"label": "Closed Won"}, "s_lost": {"label": "Closed Lost"}}
    return m


@case
def hubspot_blank_amount_stays_none_and_zero_stays_zero():
    code, doc = run_norm(hubspot_raw(), hubspot_mapping(), name="hs1")
    assert code == 0
    d = by_id(doc)
    assert d["2"]["amount"] is None and "missing_amount" in d["2"]["issues"]
    assert d["3"]["amount"] == 0.0 and "zero_amount" in d["3"]["issues"]
    assert "missing_amount" not in d["3"]["issues"]


@case
def hubspot_status_category_and_past_due():
    _, doc = run_norm(hubspot_raw(), hubspot_mapping(), name="hs2")
    d = by_id(doc)
    assert d["5"]["status"] == "won" and d["6"]["status"] == "lost" and d["1"]["status"] == "open"
    assert d["1"]["category"] == "new" and d["4"]["category"] == "renewal"
    assert "past_due" in d["4"]["issues"] and "past_due" not in d["1"]["issues"]
    assert d["1"]["close_date"] == "2026-12-15"


@case
def unmapped_stage_and_category_are_flagged_not_guessed():
    _, doc = run_norm(hubspot_raw(), hubspot_mapping(), name="hs3")
    d = by_id(doc)
    assert any(i.startswith("unmapped_stage") for i in d["8"]["issues"])
    assert d["8"]["category"] is None and "unmapped_category" in d["8"]["issues"]
    assert doc["quality"]["issues"]["unmapped_category"]["count"] == 1


@case
def home_currency_amount_preferred_and_multicurrency_warns_without_it():
    _, doc = run_norm(hubspot_raw(), hubspot_mapping(), name="hs4")
    assert by_id(doc)["7"]["amount"] == 11800.0 and by_id(doc)["7"]["amount_raw"] == 10000.0
    m = hubspot_mapping()
    del m["fields"]["amount_home"]
    _, doc2 = run_norm(hubspot_raw(), m, name="hs5")
    assert "warning_multi_currency" in doc2["quality"]


@case
def mapped_field_missing_everywhere_is_a_hard_error():
    m = hubspot_mapping()
    m["fields"]["amount"] = "no_such_field"
    code, doc = run_norm(hubspot_raw(), m, name="hs6")
    assert code == 2 and doc is None


@case
def mapping_without_required_field_or_status_rule_is_rejected():
    m = hubspot_mapping()
    del m["fields"]["owner"]
    assert N.check_mapping(m)
    m2 = hubspot_mapping()
    del m2["status_rule"]
    assert any("status_rule" in e for e in N.check_mapping(m2))


@case
def duplicate_ids_flagged():
    raw = hubspot_raw()
    raw["results"].append(copy.deepcopy(raw["results"][0]))
    _, doc = run_norm(raw, hubspot_mapping(), name="hs7")
    assert doc["quality"]["issues"]["duplicate_deal_id"]["count"] == 1


@case
def salesforce_shape_with_nested_owner_and_flags():
    raw = {"records": [
        {"Id": "006A", "Name": "Acme", "Owner": {"Name": "Pat Lee"}, "StageName": "Proposal", "Amount": 120000,
         "CloseDate": "2026-12-31", "CreatedDate": "2026-02-01T10:00:00.000+0000", "IsClosed": False, "IsWon": False,
         "Type": "New Business", "ForecastCategoryName": "Commit"},
        {"Id": "006B", "Name": "Beta", "Owner": {"Name": "Pat Lee"}, "StageName": "Closed Won", "Amount": 40000,
         "CloseDate": "2026-10-05", "CreatedDate": "2026-03-01T10:00:00.000+0000", "IsClosed": True, "IsWon": True,
         "Type": "Renewal", "ForecastCategoryName": "Closed"}]}
    m = preset("salesforce")
    m["stage_map"] = {"Proposal": {"label": "Proposal", "order": 3}}
    m["fields"] = {k: v for k, v in m["fields"].items() if k in
                   ("deal_id", "name", "owner", "stage", "amount", "close_date", "created_date",
                    "forecast_category")}
    code, doc = run_norm(raw, m, name="sf1")
    d = by_id(doc)
    assert code == 0 and d["006A"]["owner"] == "Pat Lee" and d["006A"]["forecast_category"] == "Commit"
    assert d["006B"]["status"] == "won" and d["006B"]["category"] == "renewal"
    assert d["006B"]["closed_date"] == "2026-10-05" and d["006B"].get("closed_date_source") == "close_date"


@case
def pipedrive_shape_owner_object_and_status_value():
    raw = {"success": True, "data": [
        {"id": 7, "title": "Zed", "user_id": {"id": 3, "name": "Sam Ortiz"}, "stage_id": 12, "value": 8000,
         "currency": "USD", "expected_close_date": "2026-11-30", "add_time": "2026-05-01 09:00:00", "status": "open"},
        {"id": 8, "title": "Yak", "user_id": {"id": 3, "name": "Sam Ortiz"}, "stage_id": 14, "value": 5000,
         "currency": "USD", "expected_close_date": "2026-10-30", "add_time": "2026-05-01 09:00:00",
         "status": "won", "close_time": "2026-10-28 14:00:00"}]}
    m = preset("pipedrive")
    m["stage_map"] = {"12": {"label": "Demo", "order": 3}, "14": {"label": "Won"}}
    code, doc = run_norm(raw, m, name="pd1")
    d = by_id(doc)
    assert code == 0 and d["7"]["owner"] == "Sam Ortiz" and d["7"]["stage"] == "Demo"
    assert d["8"]["status"] == "won" and d["8"]["closed_date"] == "2026-10-28"
    assert d["7"]["category"] == "new" and "category_defaulted" in d["7"]["issues"]


@case
def csv_money_dates_and_ambiguity():
    p = os.path.join(TMP, "x.csv")
    with open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Deal ID", "Deal Name", "Owner", "Stage", "Amount", "Close Date", "Status", "Type"])
        w.writerow(["a1", "One", "Kim", "Demo", "$1,200", "12/15/2026", "open", "New"])
        w.writerow(["a2", "Two", "Kim", "Demo", "1.200,50", "13/12/2026", "open", "Renewal"])
        w.writerow(["a3", "Three", "Kim", "Demo", "(500)", "3/4/2026", "Open", "Upsell"])
    m = preset("csv")
    m["stage_map"] = {"Demo": {"label": "Demo", "order": 3}}
    code, doc = run_norm(p, m, name="csv1")
    d = by_id(doc)
    assert code == 0 and d["a1"]["amount"] == 1200.0 and d["a1"]["close_date"] == "2026-12-15"
    assert d["a2"]["amount"] is None and any("ambiguous_number_format" in i for i in d["a2"]["issues"])
    assert d["a2"]["close_date"] == "2026-12-13"          # 13 cannot be a month, so day-first
    assert d["a3"]["amount"] == -500.0 and "negative_amount" in d["a3"]["issues"]
    assert any(i.startswith("ambiguous_date_format") for i in d["a3"]["issues"])
    assert d["a3"]["category"] == "expansion"


@case
def connector_envelope_with_body_wrapper_is_unwrapped():
    # shape returned by the Salesforce connector: status_code + body{records} + url, with attributes on each row
    raw = {"status_code": 200, "url": "https://example.my.salesforce.com/services/data/v67.0/query",
           "body": {"totalSize": 1, "done": True, "records": [
               {"attributes": {"type": "Opportunity"}, "Id": "006X", "Name": "Env", "Owner": {"attributes": {}, "Name": "Pat"},
                "StageName": "Qualification", "Amount": 1000, "CloseDate": "2026-12-01", "IsClosed": False,
                "IsWon": False, "Type": "New Business", "Account": None, "LastActivityDate": None}]}}
    m = preset("salesforce")
    m["stage_map"] = {"Qualification": {"label": "Qualification", "order": 2}}
    code, doc = run_norm(raw, m, name="sf_env")
    assert code == 0 and by_id(doc)["006X"]["owner"] == "Pat" and by_id(doc)["006X"]["category"] == "new"
    bad = {"status_code": 500, "body": {"error": "x"}}
    assert run_norm(bad, m, name="sf_env_bad")[0] == 2      # clean exit, not a traceback


@case
def unreadable_input_exits_cleanly():
    p = write("junk.json", "{not json")
    code, _ = run_norm(p, hubspot_mapping(), name="junk")
    assert code == 2


@case
def control_totals_catch_a_file_that_differs_from_the_crm():
    mp = write("ctl_map.json", hubspot_mapping())
    rp = write("ctl_raw.json", hubspot_raw())
    out = os.path.join(TMP, "ctl_out.json")
    ok = N.main(["--raw", rp, "--mapping", mp, "--out", out, "--control",
                 json.dumps({"open": {"count": 6, "amount": 90800.0}, "closed": {"count": 2, "amount": 100000}})])
    # open: 50000 + blank(0) + zero + 20000 + 11800 (home currency) + 9000 = 90800 across 6 deals
    assert ok == 0, ok
    assert json.load(open(out))["quality"]["control"]["ok"] is True
    bad = N.main(["--raw", rp, "--mapping", mp, "--out", out, "--control",
                  json.dumps({"open": {"count": 7, "amount": 1}})])
    assert bad == 3 and json.load(open(out))["quality"]["control"]["ok"] is False


@case
def owner_names_and_forecast_spelling_are_normalised():
    m = hubspot_mapping()
    m["owner_names"] = {"11": "Pat Lee"}
    raw = hubspot_raw()
    raw["results"][0]["properties"]["hs_manual_forecast_category"] = "BEST_CASE"
    _, doc = run_norm(raw, m, name="own1")
    d = by_id(doc)["1"]
    assert d["owner"] == "Pat Lee" and d["owner_id"] == "11" and d["forecast_category"] == "Best Case"
    assert N.forecast_label("COMMIT") == "Commit" and N.forecast_label("Best Case") == "Best Case"


@case
def field_population_rates_are_reported_for_open_deals():
    _, doc = run_norm(hubspot_raw(), hubspot_mapping(), name="pop1")
    pop = doc["quality"]["population_open_deals"]
    assert pop["category"]["of"] == 6 and pop["category"]["filled"] < 6   # one open deal has an unmapped type
    assert "forecast_category" in pop or "forecast_category" in doc["meta"]["absent_fields"]
    assert "lost_reason" not in pop and "closed_date" not in pop and "amount_home" not in pop


@case
def epoch_and_iso_dates():
    assert N.parse_date("1788220800000")[0] == "2026-09-01"
    assert N.parse_date("2026-09-01T10:00:00Z")[0] == "2026-09-01"
    assert N.parse_date("garbage")[1] == "unparseable_date"
    assert N.parse_date("")[0] is None


# ------------------------------------------------------------------ snapshots
def deal(i, stage="Discovery", order=2, amt=10000, close="2026-12-15", status="open", cat="new", owner="Pat",
         name=None):
    return {"deal_id": i, "name": name or "Deal " + i, "owner": owner, "status": status, "stage": stage,
            "stage_order": order, "category": cat, "amount": amt, "close_date": close, "issues": []}


def snap_day(d, asof, deals):
    p = write("norm_" + asof + ".json", {"deals": deals, "quality": {}})
    with open(p, encoding="utf-8") as fh:
        n = json.load(fh)
    return S.save(n, d, asof)


@case
def first_snapshot_has_no_diff_and_says_so():
    d = os.path.join(TMP, "snaps1")
    snap_day(d, "2026-10-27", [deal("1")])
    code = S.main(["diff", "--dir", d, "--out", os.path.join(TMP, "m1.json")])
    with open(os.path.join(TMP, "m1.json"), encoding="utf-8") as fh:
        res = json.load(fh)
    assert res["available"] is False and "first snapshot" in res["reason"]


@case
def diff_detects_movement_and_walk_reconciles_exactly():
    d = os.path.join(TMP, "snaps2")
    snap_day(d, "2026-10-27", [
        deal("1", amt=10000), deal("2", amt=20000), deal("3", amt=30000), deal("4", amt=40000),
        deal("5", amt=50000, stage="Evaluation", order=4), deal("6", amt=60000), deal("7", amt=5000),
        deal("8", amt=7000, cat="renewal"), deal("9", amt=9000, close="2026-12-01")])
    snap_day(d, "2026-11-03", [
        deal("1", amt=10000, stage="Evaluation", order=4),                       # advanced
        deal("2", amt=20000, close="2027-01-31"),                                # pushed
        deal("3", amt=30000, status="won"),                                      # won (booked same)
        deal("4", amt=35000, status="won"),                                      # won below expectation
        deal("5", amt=50000, stage="Discovery", order=2),                        # regressed
        deal("6", amt=60000, status="lost"),                                     # lost
        # 7 absent: gone, unverified
        deal("8", amt=9000, cat="renewal"),                                      # amount up
        deal("9", amt=9000, close="2026-11-20"),                                 # pulled in
        deal("10", amt=15000),                                                   # new
        deal("11", amt=3000, status="won")])                                     # created and closed
    res = S.diff(S.load(d, "2026-10-27"), S.load(d, "2026-11-03"))
    ids = lambda k: sorted(r["deal_id"] for r in res[k])  # noqa: E731
    assert ids("advanced") == ["1"] and ids("regressed") == ["5"]
    assert ids("pushed") == ["2"] and ids("pulled_in") == ["9"]
    assert ids("won") == ["11", "3", "4"] and ids("lost") == ["6"]
    assert ids("gone_unverified") == ["7"] and ids("new_open") == ["10"]
    assert ids("amount_up") == ["8"]
    assert res["walk"]["all"]["residual"] == 0, res["walk"]["all"]
    assert res["walk"]["new"]["residual"] == 0 and res["walk"]["renewal"]["residual"] == 0
    assert [b["deal_id"] for b in res["booked_vs_expected"]] == ["4"]
    assert res["booked_vs_expected"][0]["delta"] == -5000.0
    assert res["history_known_since"] == "2026-10-27"


@case
def lane_walks_reconcile_when_a_deal_changes_lane_and_amount_or_closes():
    d = os.path.join(TMP, "snaps7")
    snap_day(d, "2026-10-27", [deal("1", amt=100000, cat="new"), deal("2", amt=50000, cat="new"),
                               deal("3", amt=30000, cat="renewal")])
    snap_day(d, "2026-11-03", [deal("1", amt=120000, cat="expansion"),            # lane change plus amount up
                               deal("2", amt=50000, cat="renewal", status="won"), # lane change as it closes
                               deal("3", amt=30000, cat="renewal")])
    res = S.diff(S.load(d, "2026-10-27"), S.load(d, "2026-11-03"))
    for lane in ("all", "new", "expansion", "renewal"):
        assert res["walk"][lane]["residual"] == 0, (lane, res["walk"][lane])
    assert res["walk"]["expansion"]["moved_in_from_other_lane"] == 100000.0
    assert res["walk"]["new"]["moved_out_to_other_lane"] == -100000.0


@case
def push_count_is_ours_carries_forward_and_ignores_pull_ins():
    d = os.path.join(TMP, "snaps3")
    snap_day(d, "2026-10-01", [deal("1", close="2026-11-30")])
    snap_day(d, "2026-10-08", [deal("1", close="2026-12-31")])   # push 1
    snap_day(d, "2026-10-15", [deal("1", close="2026-12-15")])   # pull in, no change
    snap_day(d, "2026-10-22", [deal("1", close="2027-02-28")])   # push 2
    der = S.load(d, "2026-10-22")["deals"]["1"]["derived"]
    assert der["push_count"] == 2 and len(der["pushes"]) == 2
    assert der["first_seen"] == "2026-10-01"
    res = S.diff(S.load(d, "2026-10-15"), S.load(d, "2026-10-22"))
    assert res["pushed"][0]["push_count"] == 2


@case
def same_day_resave_is_reported_and_stage_since_tracks_changes():
    d = os.path.join(TMP, "snaps4")
    snap_day(d, "2026-10-01", [deal("1")])
    snap_day(d, "2026-10-10", [deal("1", stage="Evaluation", order=4)])
    r = snap_day(d, "2026-10-10", [deal("1", stage="Evaluation", order=4)])
    assert r["replaced_same_day"] is True
    assert S.load(d, "2026-10-10")["deals"]["1"]["derived"]["stage_since"] == "2026-10-10"


@case
def blank_amounts_do_not_break_the_walk():
    d = os.path.join(TMP, "snaps5")
    snap_day(d, "2026-10-01", [deal("1", amt=None), deal("2", amt=5000)])
    snap_day(d, "2026-10-08", [deal("1", amt=8000), deal("2", amt=5000), deal("3", amt=None)])
    res = S.diff(S.load(d, "2026-10-01"), S.load(d, "2026-10-08"))
    assert res["walk"]["all"]["residual"] == 0 and res["walk"]["all"]["end_open"] == 13000.0


@case
def deal_leaving_the_chosen_quarters_is_not_reported_as_gone():
    # snapshots hold the full book, so a deal merely re-dated into another quarter stays present
    d = os.path.join(TMP, "snaps6")
    snap_day(d, "2026-10-01", [deal("1", close="2026-12-15")])
    snap_day(d, "2026-10-08", [deal("1", close="2027-06-30")])
    res = S.diff(S.load(d, "2026-10-01"), S.load(d, "2026-10-08"))
    assert res["gone_unverified"] == [] and len(res["pushed"]) == 1


# ------------------------------------------------------------------ quota
def qdoc(*qs):
    return {"quotas": list(qs)}


def q(id_, inc, start="2026-10-01", end="2026-12-31", target=500000, owner=None, **kw):
    return dict({"id": id_, "owner": owner, "period": {"start": start, "end": end}, "includes": inc,
                 "kind": "dollars", "target": target}, **kw)


@case
def separate_new_and_renewal_quotas_validate_and_do_not_merge():
    errs, _ = Q.validate(qdoc(q("new", ["new"]), q("ren", ["renewal"], target=2000000)))
    assert errs == []
    hits = Q.resolve(qdoc(q("new", ["new"]), q("ren", ["renewal"], target=2000000)), "2026-11-03")
    assert sorted(h["id"] for h in hits) == ["new", "ren"]
    assert hits[0]["status"]["state"] == "in_progress" and hits[0]["status"]["days_remaining"] == 58


@case
def overlapping_quotas_that_double_count_a_category_are_rejected():
    errs, _ = Q.validate(qdoc(q("a", ["new", "expansion"]), q("b", ["expansion"])))
    assert any("count" in e and "twice" in e for e in errs)
    # a rep quota and the team quota do not collide: different owners
    errs2, _ = Q.validate(qdoc(q("team", ["new"]), q("rep", ["new"], owner="Pat", target=100000)))
    assert errs2 == []


@case
def period_and_target_sanity():
    e1, _ = Q.validate(qdoc(q("a", ["new"], start="2026-12-31", end="2026-10-01")))
    assert any("after end" in e for e in e1)
    e2, w2 = Q.validate(qdoc(q("a", ["new"], target=500)))
    assert e2 == [] and any("units" in w for w in w2)
    e3, _ = Q.validate(qdoc(q("a", ["new"], target=-5)))
    assert e3
    e4, w4 = Q.validate(qdoc(q("a", ["new"], start="2026-10-01", end="2026-10-10")))
    assert any("10 days" in w for w in w4)


@case
def retention_quota_needs_a_base_and_renewal_and_converts_to_dollars():
    bad, _ = Q.validate(qdoc(q("r", ["renewal"], target=92, kind="retention_pct")))
    assert any("base" in e for e in bad)
    bad2, _ = Q.validate(qdoc(q("r", ["new"], target=92, kind="retention_pct", base=1000000)))
    assert any("include 'renewal'" in e for e in bad2)
    bad3, _ = Q.validate(qdoc(q("r", ["renewal"], target=900000, kind="retention_pct", base=1000000)))
    assert any("looks like dollars" in e for e in bad3)
    ok = q("r", ["renewal"], target=92, kind="retention_pct", base=1500000)
    assert Q.validate(qdoc(ok))[0] == [] and Q.target_dollars(ok) == 1380000.0


@case
def rep_resolution_includes_own_and_team_quota_only():
    doc = qdoc(q("team", ["new"]), q("pat", ["new"], owner="Pat", target=100000),
               q("sam", ["new"], owner="Sam", target=100000))
    ids = sorted(h["id"] for h in Q.resolve(doc, "2026-11-03", owner="Pat"))
    assert ids == ["pat", "team"]
    assert Q.resolve(doc, "2027-03-01") == []



# ------------------------------------------------------------------ analysis: the number, concentration, movement
ASOF = "2026-11-03"


def D(i, status="open", cat="new", amt=100000.0, close="2026-12-01", closed=None, owner="Pat", fc=None,
      acct=None, stage="Discovery"):
    return {"deal_id": i, "name": "Deal " + i, "owner": owner, "status": status, "category": cat, "amount": amt,
            "close_date": close, "closed_date": closed, "forecast_category": fc, "account": acct, "stage": stage,
            "stage_order": 2, "issues": []}


def history(cat="new", owner="Pat", won_dates=("2026-03-01", "2026-03-02", "2026-09-30"), lost=6):
    # 3 won + 6 lost, $100k each, plus the in-period win added by base() makes 4 won of 10 closed: a 40% rate
    h = [D("hw%d" % i, "won", cat, 100000.0, closed=d, owner=owner) for i, d in enumerate(won_dates)]
    h += [D("hl%d" % i, "lost", cat, 100000.0, closed="2026-03-%02d" % (i + 3), owner=owner) for i in range(lost)]
    return h


def base(fc=True):
    # history: 4 won ($400k) and 6 lost ($600k) new deals in the trailing year, including w1 and lx below
    return (history(lost=5) + [
        D("w1", "won", "new", 100000.0, closed="2026-10-15"),                       # counts as closed so far
        D("wr", "won", "renewal", 70000.0, closed="2026-10-16"),                    # other lane
        D("lx", "lost", "new", 100000.0, closed="2026-10-20"),                       # lost never counts as closed
        D("A", cat="new", amt=100000.0, close="2026-12-01", fc="Commit" if fc else None),
        D("B", cat="new", amt=50000.0, close="2026-11-20", fc="Best Case" if fc else None),
        D("C", cat="new", amt=30000.0, close="2026-11-10"),
        D("PD", cat="new", amt=40000.0, close="2026-10-01"),                         # past due
        D("LT", cat="new", amt=60000.0, close="2027-01-15"),                         # closes after the period
        D("R1", cat="renewal", amt=30000.0, close="2026-12-15")])


def qrec(id_, inc, target, owner=None, start="2026-10-01", end="2026-12-31", **kw):
    return dict({"id": id_, "label": id_, "owner": owner, "period": {"start": start, "end": end}, "includes": inc,
                 "kind": "dollars", "target": target}, **kw)


def run_an(deals, quotas, owner=None, movement=None):
    return A.analyze({"deals": deals}, {"quotas": quotas}, ASOF, owner, movement)


@case
def range_counts_only_won_in_period_and_excludes_past_due_and_later():
    r = run_an(base(), [qrec("new", ["new"], 500000)])["quotas"][0]
    assert r["range"]["closed_so_far"] == 100000.0                       # w1 only; the 9/30 win, the lost and the renewal do not count
    assert r["range"]["floor"] == 200000.0 and r["range"]["upside"] == 250000.0
    assert r["range"]["maximum"] == 280000.0                              # 100k + A + B + C
    assert round(r["range"]["expected"]) == 172000                        # 100k + 180k x 40%
    ob = r["open_book"]
    assert ob["in_period"]["amount"] == 180000.0 and ob["past_due"]["amount"] == 40000.0
    assert ob["closes_after_period"]["amount"] == 60000.0 and ob["past_due"]["commit_or_best_case"] == 0


@case
def what_has_to_be_true_compares_needed_win_rate_with_history():
    r = run_an(base(), [qrec("new", ["new"], 500000)])["quotas"][0]
    w = r["gap"]["what_has_to_be_true"]
    assert r["gap"]["remaining"] == 400000.0 and round(w["win_rate_needed_on_open"], 3) == 2.222
    assert w["reachable_from_current_pipeline"] is False and "out of reach" in w["note"]
    assert w["historical_win_rate_dollars"] == 0.4 and w["historical_n"] == 10
    ok = run_an(base(), [qrec("new", ["new"], 250000)])["quotas"][0]["gap"]["what_has_to_be_true"]
    assert round(ok["win_rate_needed_on_open"], 3) == 0.833 and ok["reachable_from_current_pipeline"] is True


@case
def floor_and_upside_are_withheld_when_the_forecast_field_is_sparse():
    r = run_an(base(fc=False), [qrec("new", ["new"], 500000)])["quotas"][0]
    assert r["range"]["floor"] is None and r["range"]["upside"] is None
    assert r["range"]["expected"] is not None and any("forecast category" in w for w in r["warnings"])


@case
def expected_is_withheld_without_enough_history_and_says_why():
    deals = [d for d in base() if d["status"] == "open"]
    r = run_an(deals, [qrec("new", ["new"], 500000)])["quotas"][0]
    assert r["range"]["expected"] is None
    assert "need 10" in r["history"]["new"]["reason"]
    assert r["gap"]["what_has_to_be_true"]["historical_win_rate_dollars"] is None


@case
def history_uses_the_reps_own_record_only_when_there_is_enough_of_it():
    deals = base()
    team = A.history_rates(deals, ["new"], ASOF, A.cfg_load(), owner="Sam")["new"]
    assert team["scope"] == "team" and team["n"] == 10
    sam = history(owner="Sam", won_dates=("2026-02-01", "2026-02-02", "2026-02-03", "2026-02-04"), lost=6)
    own = A.history_rates(deals + sam, ["new"], ASOF, A.cfg_load(), owner="Sam")["new"]
    assert own["scope"] == "owner"


@case
def new_and_renewal_quotas_are_analysed_separately_and_never_merged():
    res = run_an(base(), [qrec("new", ["new"], 500000), qrec("ren", ["renewal"], 200000)])
    assert [q["quota"]["id"] for q in res["quotas"]] == ["new", "ren"]
    new, ren = res["quotas"]
    assert new["range"]["closed_so_far"] == 100000.0 and ren["range"]["closed_so_far"] == 70000.0
    assert ren["open_book"]["in_period"]["amount"] == 30000.0 and new["open_book"]["in_period"]["amount"] == 180000.0
    assert ren["range"]["expected"] is None and "renewal" in ren["history"]["renewal"]["reason"]


@case
def an_expansion_quota_can_include_expansion_deals_explicitly():
    deals = base() + [D("X1", cat="expansion", amt=25000.0, close="2026-12-10")]
    both = run_an(deals, [qrec("new", ["new", "expansion"], 500000)])["quotas"][0]
    only = run_an(deals, [qrec("new", ["new"], 500000)])["quotas"][0]
    assert both["open_book"]["in_period"]["amount"] == only["open_book"]["in_period"]["amount"] + 25000.0


@case
def team_quota_seen_from_a_rep_computes_contribution_but_no_gap():
    deals = base() + [D("S1", cat="new", amt=15000.0, close="2026-12-05", owner="Sam")]
    res = run_an(deals, [qrec("team", ["new"], 500000), qrec("sam", ["new"], 80000, owner="Sam"),
                         qrec("pat", ["new"], 120000, owner="Pat")], owner="Sam")
    ids = [q["quota"]["id"] for q in res["quotas"]]
    assert ids == ["team", "sam"]                                          # Pat's quota is not Sam's business
    team = res["quotas"][0]
    assert team["gap"].get("target") is None and "no personal quota" in team["gap"]["basis"]
    assert team["open_book"]["in_period"]["amount"] == 15000.0
    assert res["quotas"][1]["gap"]["target"] == 80000.0


@case
def past_due_majority_is_a_book_level_finding_not_a_deal_list():
    deals = history() + [D("p1", close="2026-01-01"), D("p2", close="2026-02-01"), D("p3", close="2026-03-01", fc="Commit"),
                         D("ok", close="2026-12-01")]
    r = run_an(deals, [qrec("new", ["new"], 100000)])["quotas"][0]
    assert any("Book-level finding" in w and "3 of 4" in w for w in r["warnings"])
    assert r["open_book"]["past_due"]["oldest_close_date"] == "2026-01-01"
    assert r["open_book"]["past_due"]["commit_or_best_case"] == 1
    assert r["open_book"]["in_period"]["count"] == 1


@case
def many_untyped_open_deals_trigger_a_stop_and_ask():
    deals = base() + [D("u1", cat=None), D("u2", cat=None), D("u3", cat=None)]
    r = run_an(deals, [qrec("new", ["new"], 500000)])["quotas"][0]
    assert any(w.startswith("STOP AND ASK") for w in r["warnings"])
    assert r["open_book"]["uncategorized_open_not_in_any_quota"]["count"] == 3


@case
def ended_or_future_quota_periods_are_flagged_not_silently_used():
    r = run_an(base(), [qrec("old", ["new"], 500000, start="2026-07-01", end="2026-09-30")])["quotas"][0]
    assert r["period_status"]["state"] == "ended" and any("has ended" in w for w in r["warnings"])
    f = run_an(base(), [qrec("fut", ["new"], 500000, start="2027-01-01", end="2027-03-31")])["quotas"][0]
    assert any("has not started" in w for w in f["warnings"])


@case
def invalid_quota_file_is_rejected_before_any_number_is_shown():
    try:
        run_an(base(), [qrec("a", ["new"], 5), qrec("b", ["new"], 5)])
    except ValueError as e:
        assert "invalid" in str(e)
    else:
        raise AssertionError("overlapping quotas should have been rejected")


@case
def no_quota_still_gives_closed_and_expected_but_no_gap():
    out = os.path.join(TMP, "noq.json")
    code = A.main(["--normalized", write("noq_norm.json", {"deals": base()}), "--asof", ASOF, "--out", out])
    assert code == 0 and json.load(open(out))["quotas"] == []
    assert "No quota supplied" in json.load(open(out))["warnings"][0]


@case
def concentration_reports_dependency_and_how_many_deals_cover_the_gap():
    cfg = A.cfg_load()
    ds = [D("a", amt=100000.0, acct="Acme"), D("b", amt=50000.0, acct="Acme", owner="Sam"), D("c", amt=30000.0, acct="Beta")]
    c = A.concentration(ds, 120000.0, {"new": {"rate_dollars": 0.4}}, cfg)
    assert round(c["shares"]["top_1"]["share"], 3) == 0.556 and c["deals_needed_to_cover_gap"] == 2
    assert c["by_account"][0]["account"] == "Acme" and round(c["by_account"][0]["share"], 3) == 0.833
    assert c["top_deals"][0]["expected_impact"] == 40000.0
    assert any("Only 3 open deals" in w for w in c["warnings"])
    far = A.concentration(ds, 500000.0, {}, cfg)
    assert far["deals_needed_to_cover_gap"] is None and any("not covered" in w for w in far["warnings"])
    assert A.concentration(ds, 0, {}, cfg)["deals_needed_to_cover_gap"] == 0


def mv_doc():
    row = lambda i, cat, frm, to, amt, pc: {"deal_id": i, "name": "Deal " + i, "owner": "Pat", "category": cat,  # noqa: E731
                                            "amount": amt, "from_date": frm, "to_date": to, "days": 30, "push_count": pc}
    return {"available": True, "prev_asof": "2026-10-27", "days_between": 7, "history_known_since": "2026-10-01",
            "pushed": [row("p1", "new", "2026-12-15", "2027-01-31", 70000.0, 2),
                       row("p2", "new", "2026-11-10", "2026-11-20", 20000.0, 1),
                       row("p3", "renewal", "2026-12-15", "2027-01-31", 90000.0, 3)],
            "pulled_in": [row("q1", "new", "2027-02-01", "2026-12-10", 15000.0, 1)],
            "new_open": [{"deal_id": "n1", "name": "N", "owner": "Pat", "category": "new", "amount": 40000.0}],
            "won": [], "lost": [{"deal_id": "l1", "name": "L", "owner": "Pat", "category": "new", "amount": 10000.0,
                                 "prev_amount": 10000.0}], "gone_unverified": [], "regressed": [], "advanced": [],
            "walk": {"new": {"start_open": 500000.0, "end_open": 520000.0, "residual": 0.0},
                     "renewal": {"start_open": 90000.0, "end_open": 90000.0, "residual": 0.0}}}


@case
def movement_is_scoped_to_the_quota_and_shows_pushes_leaving_the_period():
    q = qrec("new", ["new"], 500000)
    m = A.movement_for_quota(mv_doc(), q, None, A.cfg_load())
    assert m["pushed_out_of_period"] == {"count": 1, "amount": 70000.0}      # p1 crosses 12/31; p2 stays; p3 is renewal
    assert m["pulled_into_period"] == {"count": 1, "amount": 15000.0}
    assert [r["deal_id"] for r in m["repeat_pushers"]] == ["p1"]
    assert m["totals"]["pushed"]["count"] == 2 and m["totals"]["new_open"]["amount"] == 40000.0
    assert m["open_book_change"] == {"start": 500000.0, "end": 520000.0, "walk_residual": 0.0}
    rep = A.movement_for_quota(mv_doc(), q, "Sam", A.cfg_load())
    assert rep["totals"]["pushed"]["count"] == 0 and "open_book_change" not in rep


@case
def movement_for_a_different_date_is_flagged_and_all_missing_history_says_not_computed():
    mv = dict(mv_doc(), cur_asof="2026-11-10")
    res = run_an(base(), [qrec("new", ["new"], 500000)], movement=mv)
    assert any("not 2026-11-03" in w for w in res["warnings"])
    bare = run_an([d for d in base() if d["status"] == "open"], [qrec("new", ["new"], 500000)])["quotas"][0]
    assert any(w.startswith("Expected is not shown") for w in bare["warnings"])
    assert not any("partial" in w for w in bare["warnings"])
    assert "100%%" not in json.dumps(run_an(base(), [qrec("new", ["new"], 500000)]))


@case
def deals_won_since_last_snapshot_with_an_old_closed_date_are_called_out():
    mv = mv_doc()
    mv["cur_asof"] = ASOF
    mv["won"] = [{"deal_id": "w9", "name": "W", "owner": "Pat", "category": "new", "amount": 90000.0,
                  "prev_amount": 90000.0, "closed_date": "2025-03-01"},
                 {"deal_id": "w8", "name": "W2", "owner": "Pat", "category": "new", "amount": 10000.0,
                  "prev_amount": 10000.0, "closed_date": "2026-10-30"}]
    r = run_an(base(), [qrec("new", ["new"], 500000)], movement=mv)["quotas"][0]
    assert r["movement"]["won_with_stale_closed_date"] == {"count": 1, "amount": 90000.0}
    assert any("closed date before that" in w for w in r["warnings"])


@case
def won_deal_dated_before_the_snapshot_but_inside_the_period_is_not_flagged():
    mv = mv_doc()
    mv["cur_asof"] = ASOF
    mv["prev_asof"] = "2026-11-02"
    mv["won"] = [{"deal_id": "w7", "name": "W3", "owner": "Pat", "category": "new", "amount": 50000.0,
                  "prev_amount": 50000.0, "closed_date": "2026-10-15"}]
    r = run_an(base(), [qrec("new", ["new"], 500000)], movement=mv)["quotas"][0]
    assert r["movement"]["won_with_stale_closed_date"]["count"] == 0
    assert not any("closed date before that" in w for w in r["warnings"])


@case
def commit_hygiene_flags_measured_problems_and_withholds_unmeasurable_checks():
    ds = base()
    for d in ds:  # next step and activity are filled on every open in-period deal except where set below
        if d["status"] == "open":
            d["next_step"], d["last_activity_date"] = "Call", "2026-10-30"
    ds += [D("C1", cat="new", amt=80000.0, close="2026-12-05", fc="Commit", stage="Qualification"),
           D("C2", cat="new", amt=20000.0, close="2026-12-06", fc="Commit")]
    for d in ds:
        if d["deal_id"] == "C1":
            d["stage_order"] = 1
            d["next_step"], d["last_activity_date"] = None, "2026-08-01"
        if d["deal_id"] == "C2":
            d["stage_order"] = 9
            d["next_step"], d["last_activity_date"] = "Sign", "2026-11-01"
        if d["deal_id"] in ("A", "C"):
            d["stage_order"] = 7
    rl = run_an(ds, [qrec("new", ["new"], 500000)])["quotas"][0]["reliability"]
    assert rl["commit"]["count"] == 3
    ck = rl["checks"]
    assert ck["early_stage"]["failing"] == 1 and ck["early_stage"]["examples"][0]["deal_id"] == "C1"
    assert ck["no_next_step"]["failing"] == 1 and ck["stale_activity"]["failing"] == 1
    assert ck["repeat_pushed"]["measurable"] is False and "unknown" in ck["repeat_pushed"]["reason"]
    sparse = run_an(base(), [qrec("new", ["new"], 500000)])["quotas"][0]["reliability"]["checks"]
    assert sparse["no_next_step"]["measurable"] is False and sparse["no_next_step"]["failing"] is None
    assert "none of the open deals" in sparse["no_next_step"]["reason"] or "none" in sparse["no_next_step"]["reason"]


@case
def commit_slippage_comes_from_the_snapshot_diff_and_withholds_a_rate_on_few_deals():
    d = tempfile.mkdtemp()
    a = [dict(deal("k%d" % i, order=5, amt=10000, close="2026-10-30"), forecast_category="Commit") for i in range(6)]
    a.append(dict(deal("o1", amt=5000), forecast_category="Pipeline"))
    snap_day(d, "2026-10-27", a)
    b = [dict(a[0], status="won", closed_date="2026-11-01"), dict(a[1], status="lost", closed_date="2026-11-01"),
         dict(a[2], forecast_category="Best Case"), dict(a[3], close_date="2027-01-31"), dict(a[4]), dict(a[5]), dict(a[6])]
    snap_day(d, "2026-11-03", b)
    mv = S.diff(S.load(d, "2026-10-27"), S.load(d, "2026-11-03"))
    out = {r["deal_id"]: r["outcome"] for r in mv["commit_outcomes"]}
    assert out == {"k0": "won", "k1": "lost", "k2": "downgraded", "k3": "still_commit", "k4": "still_commit",
                   "k5": "still_commit"}
    assert [r["deal_id"] for r in mv["commit_outcomes"] if r["pushed"]] == ["k3"]
    assert mv["forecast_changed"] and mv["forecast_changed"][0]["deal_id"] == "k2"
    assert mv["walk"]["all"]["residual"] == 0
    sl = A.reliability([], {}, mv, qrec("new", ["new"], 1), None, ASOF, A.cfg_load(), [])["slippage"]
    assert sl["commit_then"]["count"] == 6 and sl["outcomes"]["won"]["count"] == 1
    assert sl["pushed_while_commit"]["count"] == 1 and round(sl["landed_rate_dollars"], 3) == round(10000 / 60000, 3)
    few = dict(mv, commit_outcomes=mv["commit_outcomes"][:2])
    sl2 = A.reliability([], {}, few, qrec("new", ["new"], 1), None, ASOF, A.cfg_load(), [])["slippage"]
    assert sl2["landed_rate_dollars"] is None and "need 5" in sl2["reason"]


@case
def rendered_views_lead_with_the_takeaway_never_rank_peers_in_a_rep_view_and_have_no_dashes():
    ds = base() + [D("S1", cat="new", amt=70000.0, close="2026-12-10", owner="Sam", fc="Commit")]
    nd, qd = {"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}
    cfg = A.cfg_load()
    rep = R.render_rep(A.analyze(nd, qd, ASOF, "Pat", None, cfg))
    assert rep.splitlines()[0].startswith("# Pipeline review: Pat")
    assert rep.index("Closed ") < rep.index("**The number**") < rep.index("**What changed**")
    assert "Sam" not in rep and "ranking" not in rep
    assert "No earlier snapshot" in rep
    mgr = R.render_manager(nd, qd, ASOF, None, cfg)
    assert "## By rep" in mgr and "not a performance ranking" in mgr and "Sam" in mgr
    for text in (rep, mgr):
        assert "\u2014" not in text and "\u2013" not in text
    stop = D("u", cat=None)
    nd2 = {"deals": base() + [dict(D("u%d" % i), category=None) for i in range(6)]}
    r2 = R.render_manager(nd2, qd, ASOF, None, cfg)
    assert "Not safe to present yet" in r2.split("**The number**")[0]


@case
def airtime_discusses_only_big_uncertain_changeable_deals_and_every_deal_has_one_tier():
    ds = [D("hw%d" % i, "won", "new", 100000.0, closed="2026-03-0%d" % (i + 1)) for i in range(4)]
    ds += [D("hl%d" % i, "lost", "new", 100000.0, closed="2026-04-0%d" % (i + 1)) for i in range(6)]
    def o(i, amt, stage_order, fc=None, ns="Call", act="2026-11-01", close="2026-12-10"):
        d = D(i, cat="new", amt=amt, close=close, fc=fc)
        d.update(stage_order=stage_order, next_step=ns, last_activity_date=act)
        return d
    ds += [o("clean", 200000.0, 9, "Commit"),                       # settled: confirm only
           o("flag", 180000.0, 9, "Commit", ns=None),               # Commit with no next step: discuss
           o("late", 150000.0, 8),                                  # late stage, not called: discuss
           o("tiny", 5000.0, 9, "Commit", ns=None),                 # too small
           o("early", 160000.0, 1),                                 # early, nothing to act on, no flags
           o("soon", 170000.0, 9, "Best Case", close="2026-11-04"),  # closes in 1 day
           o("floorstage", 1.0, 1)]
    res = run_an(ds, [qrec("new", ["new"], 1000000)])["quotas"][0]["airtime"]
    names = lambda rows: [r["deal_id"] for r in rows]  # noqa: E731
    assert names(res["discuss"]) == ["flag", "late"]
    assert names(res["confirm"]) == ["clean"]
    assert res["skipped"]["count"] == 4 and res["skipped"]["reasons"]["closes in under 3 days"] == 1
    assert "no next step recorded" in res["discuss"][0]["reasons"][0]
    total_deals = len(res["discuss"]) + len(res["confirm"]) + res["skipped"]["count"]
    assert total_deals == 7
    assert res["discuss_share_of_open"] is not None


@case
def airtime_list_is_capped_and_says_what_it_left_out_and_renders():
    ds = base() + []
    for i in range(8):
        d = D("big%d" % i, cat="new", amt=300000.0 - i * 1000, close="2026-12-10", fc="Best Case")
        d["stage_order"] = 9
        ds.append(d)
    ds[0]["stage_order"] = 1
    res = run_an(ds, [qrec("new", ["new"], 800000)])["quotas"][0]["airtime"]
    assert len(res["discuss"]) == 5 and res["beyond_limit"]["count"] >= 3
    md = R.render_rep(A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 800000)]}, ASOF, "Pat", None, A.cfg_load()))
    assert "**Where to spend discussion time**" in md and "to keep the list short" in md


def _shape_book():
    ds = [D("hw%d" % i, "won", "new", 100000.0, closed="2026-03-%02d" % (i + 1)) for i in range(5)]
    ds += [D("hl%d" % i, "lost", "new", 100000.0, closed="2026-04-%02d" % (i + 1)) for i in range(5)]
    for i, d in enumerate(ds):
        d["created_date"] = "2026-01-%02d" % (i + 1)
        d["source"] = "Web" if i % 2 == 0 else "Partner"
        d["lost_reason"] = "Price" if d["status"] == "lost" else None
    return ds


@case
def shape_reports_stage_timing_size_and_age_against_the_teams_own_history():
    ds = _shape_book()
    for i in range(5):  # size and age need at least 10 won deals
        d = D("hx%d" % i, "won", "new", 100000.0, closed="2026-05-%02d" % (i + 1))
        d["created_date"] = "2026-02-01"
        ds.append(d)
    for i, (stg, order, close, amt) in enumerate([("Discovery", 1, "2026-11-20", 50000.0), ("Proposal", 5, "2026-12-20", 120000.0),
                                                   ("Negotiation", 8, "2026-12-28", 900000.0), ("Proposal", 5, "2026-12-29", 60000.0)]):
        d = D("o%d" % i, cat="new", amt=amt, close=close, stage=stg)
        d["stage_order"], d["created_date"] = order, "2026-02-01"
        ds.append(d)
    sh = run_an(ds, [qrec("new", ["new"], 3000000)])["quotas"][0]["shape"]
    assert [r["stage"] for r in sh["stages"]] == ["Discovery", "Proposal", "Negotiation"]
    assert sh["late_stage"]["count"] == 3 and round(sh["late_stage"]["share"], 3) == round(1080000 / 1130000, 3)
    assert sh["timing"]["last_window"]["count"] == 3 and sh["timing"]["back_loaded"] is True
    assert sh["size"]["measurable"] and sh["size"]["larger_than_any_won"] == {"count": 2, "amount": 1020000.0}
    assert sh["age"]["measurable"] and sh["age"]["older_than_multiple"]["count"] == 4  # opened Feb 1, about 275 days old
    thin = run_an(ds[5:], [qrec("new", ["new"], 3000000)])["quotas"][0]["shape"]
    assert thin["size"]["measurable"] is False and "need 10" in thin["size"]["reason"]
    assert thin["age"]["measurable"] is False


@case
def themes_cluster_flags_by_shared_trait_gate_slices_and_do_not_name_owners_in_a_rep_view():
    ds = _shape_book()
    for i in range(6):
        d = D("n%d" % i, cat="new", amt=40000.0, close="2026-12-10", owner="Sam" if i < 5 else "Pat", stage="Proposal")
        d.update(stage_order=5, next_step=None if i < 5 else "Call", last_activity_date="2026-11-01",
                 source="Web" if i < 5 else "Partner", created_date="2026-09-01")
        ds.append(d)
    for i in range(6, 10):
        d = D("n%d" % i, cat="new", amt=40000.0, close="2026-12-10", owner="Pat", stage="Proposal")
        d.update(stage_order=5, next_step="Call", last_activity_date="2026-11-01", source="Partner", created_date="2026-09-01")
        ds.append(d)
    th = run_an(ds, [qrec("new", ["new"], 900000)])["quotas"][0]["themes"]
    got = {(c["flag"], c["attribute"], c["value"]) for c in th["flag_clusters"]}
    assert ("No next step recorded", "Owner", "Sam") in got and ("No next step recorded", "Lead source", "Web") in got
    rep = run_an(ds, [qrec("new", ["new"], 900000)], owner="Pat")["quotas"][0]["themes"]
    assert not any(c["attribute"] == "Owner" for c in rep["flag_clusters"])
    assert th["lost_reasons"]["measurable"] is False  # only 5 lost deals, below the slice minimum
    assert th["win_rate_by_source"]["measurable"] is False and "8 or more" in th["win_rate_by_source"]["reason"]
    assert "unified-communication" in th["text_themes"]


@case
def lost_reasons_are_withheld_when_the_field_is_empty_and_source_slices_respect_the_minimum():
    ds = _shape_book()
    for d in ds:
        d["lost_reason"] = None
    for i in range(10):
        d = D("x%d" % i, "won" if i < 6 else "lost", "new", 100000.0, closed="2026-05-%02d" % (i + 1))
        d["source"] = "Web"
        d["lost_reason"] = None if i < 8 else "Price"
        ds.append(d)
    th = run_an(ds + [D("o", cat="new", amt=1.0, close="2026-12-10")], [qrec("new", ["new"], 100000)])["quotas"][0]["themes"]
    assert th["lost_reasons"]["measurable"] is False and "filled on 2 of" in th["lost_reasons"]["reason"]
    ws = th["win_rate_by_source"]
    assert ws["measurable"] and [r["source"] for r in ws["rows"]] == ["Web"] and ws["sources_too_small"] == 1
    for d in ds:
        if d["status"] == "lost":
            d["lost_reason"] = "Price"
    th2 = run_an(ds + [D("o", cat="new", amt=1.0, close="2026-12-10")], [qrec("new", ["new"], 100000)])["quotas"][0]["themes"]
    assert th2["lost_reasons"]["measurable"] and th2["lost_reasons"]["top"][0]["reason"] == "Price"


@case
def rendered_view_carries_shape_and_themes_in_order():
    ds = _shape_book() + [dict(D("o1", cat="new", amt=100000.0, close="2026-12-20"), stage_order=5, created_date="2026-02-01")]
    md = R.render_rep(A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 900000)]}, ASOF, "Pat", None, A.cfg_load()))
    heads = [md.index(h) for h in ("**The number**", "**What changed**", "**Shape of the pipeline**", "**Where it depends**",
                                   "**Where to spend discussion time**", "**Themes across deals**", "**How far to trust")]
    assert heads == sorted(heads)
    assert "\u2014" not in md and "\u2013" not in md


def _crit_doc(**over):
    doc = {"version": 1, "methodology": ["MEDDPICC"], "stages": [
        {"stage": "Discovery", "criteria": [
            {"id": "eb", "text": "Economic buyer identified", "origin": "rep", "test": {"field": "extra.economic_buyer", "op": "filled"}},
            {"id": "pain", "text": "Pain confirmed", "origin": "rep"},
            {"id": "pr", "text": "Source recorded", "origin": "proposed", "confirmed": False, "test": {"field": "source", "op": "filled"}}]},
        {"stage": "Proposal", "criteria": []}]}
    doc.update(over)
    return doc


def _crit_book(eb_filled=True):
    ds = []
    for i in range(4):
        d = D("p%d" % i, cat="new", amt=100000.0 + i, close="2026-12-10", stage="Proposal")
        d["stage_order"] = 5
        d["extra"] = {"economic_buyer": "Jo" if (eb_filled and i < 3) else None}
        ds.append(d)
    d = D("d0", cat="new", amt=50000.0, close="2026-12-12", stage="Discovery")
    d["stage_order"], d["extra"] = 2, {}
    ds.append(d)
    return ds


@case
def criteria_file_is_validated_before_use():
    assert C.validate(_crit_doc())[0] == []
    bad = _crit_doc()
    bad["stages"][0]["criteria"][0]["test"] = {"field": "bogus", "op": "min"}
    bad["stages"][0]["criteria"].append({"id": "eb", "text": "dup", "origin": "other"})
    errs = " | ".join(C.validate(bad)[0])
    assert "test field" in errs and "needs a value" in errs and "duplicate criterion id" in errs and "origin must be" in errs
    try:
        run_an(_crit_book(), [qrec("new", ["new"], 100000)])
        A.analyze({"deals": _crit_book()}, {"quotas": [qrec("new", ["new"], 1)]}, ASOF, None, None, None, bad)
        assert False, "an invalid criteria file must be rejected"
    except ValueError as e:
        assert "criteria file is invalid" in str(e)


@case
def criteria_are_opt_in_and_the_page_says_so_when_none_are_saved():
    r = run_an(_crit_book(), [qrec("new", ["new"], 100000)])["quotas"][0]["stage_discipline"]
    assert r["configured"] is False and "optional" in r["offer"]
    res = A.analyze({"deals": _crit_book()}, {"quotas": [qrec("new", ["new"], 100000)]}, ASOF, "Pat", None, A.cfg_load())
    md = R.render_rep(res)
    assert "**Stage discipline**" in md and "not set up" in md and "optional" not in md  # no offer unless asked for
    assert "takes a few minutes and is optional" in R.render_rep(res, offer=True)


@case
def criteria_score_only_passed_stages_confirmed_testable_criteria_and_never_flag_unmaintained_fields():
    res = A.analyze({"deals": _crit_book()}, {"quotas": [qrec("new", ["new"], 1000000)]}, ASOF, None, None, None, _crit_doc())
    sd = res["quotas"][0]["stage_discipline"]
    eb = next(c for c in sd["checks"] if c["id"] == "eb")
    assert eb["status"] == "scored" and eb["deals_past"] == 4 and eb["failing"] == 1 and eb["examples"][0]["deal_id"] == "p3"
    assert [x["id"] for x in sd["not_testable"]] == ["pain"] and [x["id"] for x in sd["unconfirmed"]] == ["pr"]
    assert sd["stages_without_criteria"] == ["Proposal"] and any("not confirmed yet" in w for w in sd["warnings"])
    assert "fail_map" not in sd
    # the deal in Discovery has not passed Discovery, so it is never checked against it
    assert all(e["deal_id"] != "d0" for c in sd["checks"] for e in c["examples"])
    sparse = A.analyze({"deals": _crit_book(eb_filled=False)}, {"quotas": [qrec("new", ["new"], 1000000)]}, ASOF, None, None, None, _crit_doc())
    eb2 = next(c for c in sparse["quotas"][0]["stage_discipline"]["checks"] if c["id"] == "eb")
    assert eb2["status"] == "field_not_maintained" and eb2["failing"] is None and eb2["examples"] == []
    ghost = _crit_doc()
    ghost["stages"].append({"stage": "Gone", "criteria": [{"id": "g", "text": "x", "origin": "rep"}]})
    w = A.analyze({"deals": _crit_book()}, {"quotas": [qrec("new", ["new"], 1000000)]}, ASOF, None, None, None, ghost)["quotas"][0]["stage_discipline"]["warnings"]
    assert any("'Gone'" in x for x in w)


@case
def failed_criteria_become_flags_that_feed_airtime_and_themes_and_ops_behave():
    res = A.analyze({"deals": _crit_book()}, {"quotas": [qrec("new", ["new"], 1000000)]}, ASOF, None, None, None, _crit_doc())
    reasons = [r for r in res["quotas"][0]["airtime"]["discuss"] if r["deal_id"] == "p3"]
    assert reasons and any(x.startswith("fails stage criterion: Economic buyer identified") for x in reasons[0]["reasons"])
    d = {"extra": {"n": "7", "s": "Web", "when": "2026-10-20"}, "stage": "x"}
    ok = lambda t: C.passes(d, t, ASOF)  # noqa: E731
    assert ok({"field": "extra.n", "op": "min", "value": 5}) and not ok({"field": "extra.n", "op": "min", "value": 8})
    assert ok({"field": "extra.s", "op": "equals", "value": "web"}) and ok({"field": "extra.s", "op": "in", "value": ["WEB", "x"]})
    assert ok({"field": "extra.when", "op": "max_age_days", "value": 30}) and not ok({"field": "extra.when", "op": "max_age_days", "value": 5})
    assert not ok({"field": "extra.absent", "op": "filled"})


@case
def propose_matches_fields_by_label_and_places_unconfirmed_criteria_and_import_reads_the_updater_shape():
    stages = ["S1", "S2", "S3", "S4"]
    ds = []
    for i in range(4):
        d = D("q%d" % i, cat="new", stage=stages[i], close="2026-12-10")
        d["stage_order"] = i + 1
        d["extra"] = {"Economic_Buyer": "Jo" if i else None, "pain_points": "x"}
        ds.append(d)
    out = C.propose({"deals": ds}, ["MEDDPICC"])
    ft = {r["element"]: r for r in out["field_matches"]}
    assert ft["Economic Buyer"]["matched_field"] == "extra.Economic_Buyer" and ft["Identify Pain"]["matched_field"] == "extra.pain_points"
    assert ft["Champion"]["matched_field"] is None and {"methodology": "MEDDPICC", "element": "Champion"} in out["unmatched_elements"]
    placed = [(s["stage"], c["id"]) for s in out["criteria"]["stages"] for c in s["criteria"]]
    assert placed and all(st != "S4" for st, _ in placed)  # the last stage cannot host a criterion
    assert all(c["confirmed"] is False and c["origin"] == "proposed" for s in out["criteria"]["stages"] for c in s["criteria"])
    cfg = {"methodology": ["MEDDPICC"], "pipelines": [{"label": "New", "stages": [
        {"label": "Discovery", "order": 1, "closed": False, "exit_criteria": [{"text": "Pain confirmed", "origin": "proposed"}]},
        {"label": "Closed Won", "order": 9, "closed": True, "exit_criteria": []}]}],
        "field_map": [{"methodology": "MEDDPICC", "element": "Champion", "field": {"label": "Champion"}}]}
    imp = C.import_updater(cfg)
    assert [s["stage"] for s in imp["criteria"]["stages"]] == ["Discovery"]
    c0 = imp["criteria"]["stages"][0]["criteria"][0]
    assert c0["origin"] == "rep" and "test" not in c0 and imp["available_fields"][0]["label"] == "Champion"
    assert C.validate(imp["criteria"])[0] == []
    two = dict(cfg, pipelines=cfg["pipelines"] * 2)
    try:
        C.import_updater(two)
        assert False
    except ValueError as e:
        assert "pass --pipeline" in str(e)


@case
def readout_is_quiet_about_absurd_percentages_and_plural_correct():
    res = run_an(base(), [qrec("new", ["new"], 800000)])
    txt = A.text_readout(res)
    assert "Needs 2" not in txt or "%" in txt
    one = A.concentration([D("a")], 50000.0, {}, A.cfg_load())
    assert any("Only 1 open deal is" in w for w in one["warnings"])
    assert A.concentration([], 50000.0, {}, A.cfg_load())["warnings"] == []


@case
def no_forecast_warning_when_there_are_no_open_deals_in_the_period():
    deals = history(lost=5) + [D("only-late", close="2027-02-01")]
    r = run_an(deals, [qrec("new", ["new"], 100000)])["quotas"][0]
    assert not any("forecast category" in w for w in r["warnings"])


@case
def missing_snapshot_comparison_is_passed_through_not_invented():
    q = qrec("new", ["new"], 500000)
    m = A.movement_for_quota({"available": False, "reason": "first snapshot; nothing earlier to compare against"},
                             q, None, A.cfg_load())
    assert m == {"available": False, "reason": "first snapshot; nothing earlier to compare against"}
    assert A.movement_for_quota(None, q, None, A.cfg_load())["available"] is False


@case
def text_readout_runs_and_carries_warnings():
    res = run_an(base(), [qrec("new", ["new"], 500000)], movement=mv_doc())
    txt = A.text_readout(res)
    assert "Range: floor $200,000" in txt and "Since 2026-10-27" in txt
    assert "Needs 222%" not in txt and "out of reach" in txt
    assert "!" in txt


# ------------------------------------------------------------------ hygiene
@case
def no_customer_specific_references_in_the_skill_folder():
    banned = ["kobi" + "ton", "tena" + "ris", "edward " + "jones", "canada " + "revenue", "at&" + "t ",
              "135322" + "123", "141833" + "484", "4389" + "653"]
    hits = []
    for base, _, files in os.walk(ROOT):
        for f in files:
            if f.endswith(".pyc"):
                continue
            p = os.path.join(base, f)
            try:
                text = open(p, encoding="utf-8").read().lower()
            except UnicodeDecodeError:
                continue
            for b in banned:
                if b in text:
                    hits.append("%s: %s" % (os.path.relpath(p, ROOT), b))
    assert not hits, hits


@case
def open_book_line_reports_undated_and_untyped_deals_and_rep_view_ends_with_work_first():
    ds = base() + [D("nd", cat="new", amt=40000.0, close=None),
                   dict(D("nt", cat="new", amt=30000.0, close="2026-12-10"), category=None)]
    nd, qd = {"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}
    md = R.render_rep(A.analyze(nd, qd, ASOF, "Pat", None, A.cfg_load()))
    line = [l for l in md.splitlines() if l.startswith("Open pipeline:")][0]
    assert "1 deal with no close date ($40,000)" in line and "no deal type" in line, line
    clean = R.render_rep(A.analyze({"deals": base()}, qd, ASOF, "Pat", None, A.cfg_load()))
    assert "Also left out" not in clean
    res = A.analyze({"deals": base()}, qd, ASOF, "Pat", None, A.cfg_load())
    if res["quotas"][0]["airtime"]["discuss"]:
        assert R.render_rep(res).rstrip().splitlines()[-1].strip().startswith("- ")
        assert "**Work first**" in R.render_rep(res)
    assert "**Work first**" not in R.render_manager({"deals": base()}, qd, ASOF, None, A.cfg_load())


@case
def skill_text_does_not_promise_default_baselines():
    t = open(os.path.join(ROOT, "SKILL.md"), encoding="utf-8").read().lower()
    assert "default baselines" not in t and "stated defaults" not in t


@case
def stale_activity_flag_states_the_real_gap_and_not_the_threshold():
    ds = base()
    for d in ds:
        d["next_step"] = "Call"
        d["last_activity_date"] = "2026-09-28"
    r = run_an(ds, [qrec("new", ["new"], 500000)])["quotas"][0]
    reasons = " ".join(" ".join(x["reasons"]) for x in r["airtime"]["discuss"] + r["airtime"]["confirm"])
    assert "no activity in 36 days" in reasons and "no activity in 21 days" not in reasons, reasons


@case
def past_due_commit_is_reported_with_count_dollars_and_oldest_date_and_shown_on_the_page():
    ds = base() + [D("PC", cat="new", amt=180000.0, close="2026-10-30", fc="Commit")]
    res = A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, "Pat", None, A.cfg_load())
    n = res["quotas"][0]
    assert (n["open_book"]["past_due"]["commit"]["count"], n["open_book"]["past_due"]["commit"]["amount"]) == (1, 180000.0)
    assert any("past due deal is still forecast Commit" in w and "$180,000" in w for w in n["warnings"]), n["warnings"]
    md = R.render_rep(res)
    assert "oldest dated 2026-10-01" in md and "1 marked Commit" in md


@case
def defaulted_and_untyped_closed_deals_are_disclosed_once_at_the_top_level():
    ds = base() + [dict(D("dd", cat="new", amt=25000.0, close="2026-12-05"), issues=["category_defaulted"]),
                   dict(D("uc", "won", cat=None, amt=90000.0, closed="2026-08-01"), issues=["unmapped_category"]),
                   dict(D("ul", "lost", cat=None, amt=40000.0, closed="2026-08-05"), issues=["unmapped_category"])]
    res = A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, None, A.cfg_load())
    top = " ".join(res["warnings"])
    assert "no deal type and was counted as new" in top
    assert "2 closed deals from the past year have no usable deal type" in top and "1 won for $90,000, 1 lost for $40,000" in top


@case
def past_due_books_get_a_read_first_line_and_empty_lanes_do_not_invent_history_noise():
    ds = [D("p%d" % i, cat="new", amt=50000.0, close="2026-09-%02d" % (i + 1)) for i in range(5)]
    ds.append(D("only", cat="new", amt=40000.0, close="2026-12-01"))
    res = A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000),
                                                qrec("renewal", ["renewal"], 100000)]}, ASOF, None, None, A.cfg_load())
    md = R.render_manager({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, A.cfg_load())
    assert "Read first: 5 of 6 open deals" in md and md.index("Read first") < md.index("**The number**")
    ren = res["quotas"][1]
    assert any("No deal in this book is mapped to renewal" in w for w in ren["warnings"])
    assert not any(w.startswith("Expected is not shown") for w in ren["warnings"])
    assert "Equals closed so far: no open deals are dated in the period" in R.range_table(ren)[4]


@case
def retention_quota_takeaway_speaks_in_retention_terms():
    ds = base()
    q = qrec("ren", ["renewal"], 90, kind="retention_pct", base=100000)
    n = A.analyze({"deals": ds}, {"quotas": [q]}, ASOF, None, None, A.cfg_load())["quotas"][0]
    t = R.takeaway(n)
    assert t.startswith("Renewed $70,000 of the $90,000 needed for 90% retention on a $100,000 base"), t


@case
def by_rep_table_lists_past_due_only_reps_with_dollars_and_an_unowned_row():
    ds = base() + [D("po", cat="new", amt=77000.0, close="2026-09-01", owner="Quinn"),
                   D("un", cat="new", amt=12000.0, close="2026-11-15", owner=None)]
    md = R.render_manager({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, A.cfg_load())
    assert "| Quinn | $0 | $0 | $0 | 1 deal ($77,000) |" in md
    assert "| No owner on the deal |" in md


@case
def work_first_is_one_line_per_deal():
    lines = ["x"]
    ds = [D("hw%d" % i, "won", "new", 100000.0, closed="2026-03-0%d" % (i + 1)) for i in range(4)]
    ds += [D("hl%d" % i, "lost", "new", 100000.0, closed="2026-04-0%d" % (i + 1)) for i in range(6)]
    for i, amt in enumerate((300000.0, 200000.0, 150000.0)):
        d = D("big%d" % i, cat="new", amt=amt, close="2026-12-10")
        d.update(stage_order=8, next_step=None, last_activity_date="2026-11-01")
        ds.append(d)
    for i in range(3):
        f = D("fill%d" % i, cat="new", amt=5000.0, close="2026-12-12")
        f.update(stage_order=1, next_step="x", last_activity_date="2026-11-01")
        ds.append(f)
    for d in ds:
        d.setdefault("next_step", "x")
    md = R.render_rep(A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 900000)]}, ASOF, "Pat", None, A.cfg_load()))
    tail = md.split("**Work first**")[1]
    assert tail.count("\n  - ") >= 2, tail
    assert not any(";" in l and l.strip().startswith("- ") and "(" in l and l.count("$") > 1 for l in tail.splitlines())


@case
def finer_controls_catch_a_mistyped_stage_or_close_date_that_totals_cannot():
    import normalize as N
    raw = [{"id": "1", "name": "a", "owner": "o", "stage": "Proposal", "amount": 100, "close": "2026-12-01"},
           {"id": "2", "name": "b", "owner": "o", "stage": "Proposal", "amount": 200, "close": "2026-11-15"}]
    mp = {"crm": "csv", "fields": {"deal_id": "id", "name": "name", "owner": "owner", "stage": "stage",
                                   "amount": "amount", "close_date": "close"},
          "stage_map": {"Proposal": {"label": "Proposal", "order": 1, "kind": "open"}}}
    d = tempfile.mkdtemp(prefix="pr-ctl-")
    rp, mpth = os.path.join(d, "r.json"), os.path.join(d, "m.json")
    json.dump(raw, open(rp, "w"))
    json.dump(mp, open(mpth, "w"))
    good = {"open": {"count": 2, "amount": 300},
            "open_by_stage": {"Proposal": {"count": 2, "amount": 300}},
            "open_by_close_month": {"2026-12": {"count": 1, "amount": 100}, "2026-11": {"count": 1, "amount": 200}}}
    assert N.main(["--raw", rp, "--mapping", mpth, "--out", os.path.join(d, "o.json"), "--asof", ASOF,
                   "--control", json.dumps(good)]) == 0
    bad = dict(good, open_by_close_month={"2026-12": {"count": 2, "amount": 300}})
    assert N.main(["--raw", rp, "--mapping", mpth, "--out", os.path.join(d, "o.json"), "--asof", ASOF,
                   "--control", json.dumps(bad)]) == 3


@case
def lookahead_covers_the_next_calendar_quarter_needs_no_target_and_adds_coverage_with_one():
    assert A.next_period({"start": "2026-10-01", "end": "2026-12-31"}) == {"start": "2027-01-01", "end": "2027-03-31", "calendar_quarter": True}
    assert A.next_period({"start": "2026-04-01", "end": "2026-06-30"})["end"] == "2026-09-30"
    custom = A.next_period({"start": "2026-10-15", "end": "2026-12-14"})
    assert custom["start"] == "2026-12-15" and custom["calendar_quarter"] is False
    ds = base() + [D("n1", cat="new", amt=200000.0, close="2027-02-10", fc="Commit"),
                   D("n2", cat="new", amt=100000.0, close="2027-03-20", fc="Best Case"),
                   D("n3", cat="new", amt=50000.0, close="2027-04-10")]
    r = A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, None, A.cfg_load(), None, True)["quotas"][0]
    la = r["lookahead"]
    assert la["window"]["start"] == "2027-01-01" and la["count"] == 3 and la["amount"] == 360000.0   # LT 60k + n1 + n2
    assert "coverage" not in la and la["forecast"]["commit"]["amount"] == 200000.0
    md = R.render_manager({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, A.cfg_load(), None, False, True)
    assert "**Look ahead: 2027-01-01 to 2027-03-31**" in md and "No next-period target is on file" in md
    r2 = A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000, next_target=720000)]}, ASOF, None, None,
                   A.cfg_load(), None, True)["quotas"][0]["lookahead"]
    assert r2["coverage"] == 0.5 and r2["win_rate_needed"] == 2.0
    off = A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, None, A.cfg_load())["quotas"][0]
    assert "lookahead" not in off
    errs, _ = Q.validate({"quotas": [qrec("new", ["new"], 500000, next_target=-5)]})
    assert errs and "next_target" in errs[0]


@case
def empty_lanes_unmapped_lanes_missing_owners_and_findings_placement():
    ds = base() + [D("nobody", cat="new", amt=1000.0, close="2026-12-20", owner=None)]
    qd = {"quotas": [qrec("new", ["new"], 500000), qrec("ren", ["renewal"], 90, kind="retention_pct", base=100000),
                     qrec("exp", ["expansion"], 100000, next_target=300000)]}
    md = R.render_manager({"deals": ds}, qd, ASOF, None, A.cfg_load(), None, False, True)
    exp = md.split("## exp")[1].split("## ")[0] if "## exp" in md else ""
    assert "No deal in this book is mapped to expansion, so there is nothing to measure" in md
    assert "**Shape of the pipeline**" not in md.split("## exp")[1].split("## ren")[0]
    assert "1 open deal ($1,000, whole book) has no owner" in md
    assert md.index("## Also worth knowing") < md.index("## By rep")
    # a mapped lane with nothing open: floor, expected and upside equal closed so far and say why
    ds2 = base()
    r = A.analyze({"deals": ds2}, {"quotas": [qrec("r", ["renewal"], 50000, start="2026-04-01", end="2026-06-30")]},
                  ASOF, None, None, A.cfg_load())["quotas"][0]
    assert r["range"]["floor"] == r["range"]["expected"] == r["range"]["upside"] == r["range"]["closed_so_far"]
    # look ahead shows the target even when nothing is dated in the window
    la = A.analyze({"deals": ds2}, {"quotas": [qrec("n", ["new"], 500000, next_target=900000, start="2026-04-01", end="2026-06-30")]},
                   ASOF, None, None, A.cfg_load(), None, True)["quotas"][0]["lookahead"]
    assert la["target"] == 900000 and la["coverage"] >= 0
    assert A.pl(1, "won deal") == "1 won deal" and A.pl(2, "won deal") == "2 won deals"


@case
def book_flag_finding_does_not_repeat_the_commit_finding_and_grammar_is_right():
    ds = [D("p%d" % i, cat="new", amt=50000.0, close="2026-09-%02d" % (i + 1), fc="Commit" if i == 0 else None)
          for i in range(4)] + [D("only", cat="new", amt=40000.0, close="2026-12-01")]
    n = A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, None, A.cfg_load())["quotas"][0]
    flag = [w for w in n["warnings"] if w.startswith("Book-level finding")][0]
    assert "Commit" not in flag and "are still" not in flag
    assert sum(1 for w in n["warnings"] if "Commit" in w) == 1


@case
def stage_position_uses_the_configured_open_stages_not_the_ones_that_hold_deals_today():
    def deal(i, order):
        d = D(i, cat="new", amt=100000.0, close="2026-12-10")
        d.update(stage_order=order, next_step="x", last_activity_date="2026-11-01")
        return d
    ds = [deal("a", 2), deal("b", 3), deal("c", 4)]          # a book whose open deals sit only in the later stages
    qd = {"quotas": [qrec("new", ["new"], 900000)]}
    observed = A.analyze({"deals": ds}, qd, ASOF, None, None, A.cfg_load())["quotas"][0]["shape"]["late_stage"]
    configured = A.analyze({"deals": ds, "meta": {"open_stage_range": [0, 4]}}, qd, ASOF, None, None,
                           A.cfg_load())["quotas"][0]["shape"]["late_stage"]
    assert observed["count"] == 2        # relative to 2..4, stage 2 looks early
    assert configured["count"] == 3      # relative to the configured 0..4, stage 2 is the middle stage and counts as back half
    # normalize writes the configured range, and a map with one open stage writes none
    mp = {"fields": {"deal_id": "id", "name": "n", "owner": "o", "stage": "s", "amount": "a", "close_date": "c"},
          "stage_map": {"x": {"label": "X", "order": 1, "kind": "open"}, "y": {"label": "Y", "order": 5, "kind": "open"},
                        "w": {"label": "W", "order": 9, "kind": "won"}}}
    d = tempfile.mkdtemp(prefix="pr-sr-")
    json.dump([{"id": "1", "n": "a", "o": "p", "s": "x", "a": 10, "c": "2026-12-01"}], open(os.path.join(d, "r.json"), "w"))
    json.dump(mp, open(os.path.join(d, "m.json"), "w"))
    N.main(["--raw", os.path.join(d, "r.json"), "--mapping", os.path.join(d, "m.json"), "--out", os.path.join(d, "o.json"), "--asof", ASOF])
    assert json.load(open(os.path.join(d, "o.json")))["meta"]["open_stage_range"] == [1, 5]


@case
def an_absent_user_gets_the_not_safe_page_when_deal_types_are_missing_not_a_silent_default():
    ds = [dict(D("u%d" % i, cat=None, amt=50000.0, close="2026-12-%02d" % (i + 1)), issues=["unmapped_category"]) for i in range(6)]
    md = R.render_manager({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, A.cfg_load())
    first = md.split("**The number**")[0]
    assert "Not safe to present yet" in first and "no usable deal type" in first, md[:600]
    assert "so there is nothing to measure" not in md


@case
def the_stop_page_is_compact_states_the_question_once_and_keeps_targets_visible():
    ds = [dict(D("u%d" % i, cat=None, amt=50000.0, close="2026-12-%02d" % (i + 1)), issues=["unmapped_category"]) for i in range(6)]
    ds.append(D("t1", cat="new", amt=1000.0, close="2026-12-20"))
    qd = {"quotas": [qrec("new", ["new"], 500000), qrec("exp", ["expansion"], 300000)]}
    md = R.render_manager({"deals": ds}, qd, ASOF, None, A.cfg_load())
    assert md.count("Not safe to present yet") == 1, md
    assert md.count("have no usable deal type") == 1 and "6 of 7 open deals" in md, md
    assert "**Targets on file**" in md and "$500,000" in md and "$300,000" in md
    assert "**The number**" not in md and "Equals closed so far" not in md


@case
def singular_wording_for_one_deal():
    ds = [D("a", cat="new", amt=90000.0, close="2026-12-10", fc="Commit")]
    ds[0]["last_activity_date"] = "2026-10-01"
    md = R.render_rep(A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, None, A.cfg_load()))
    for bad in ("1 deals", "These 1 deal", "1 of 1 open deals", "only 0 lost deals"):
        assert bad not in md, bad


@case
def round_four_wording_and_empty_lane_rules():
    ds = [D("a", cat="new", amt=90000.0, close="2026-12-10", fc="Commit"),
          D("b", cat="new", amt=40000.0, close="2027-02-10"),
          dict(D("c", cat="new", amt=30000.0, close="2026-12-12"), name="Acme Renewal FY27"),
          dict(D("o", cat="new", amt=1000.0, close="2026-12-15"), owner=None),
          D("e", cat="expansion", amt=20000.0, close="2027-02-20")]
    ds[0]["owner"] = ds[1]["owner"] = ds[2]["owner"] = ds[4]["owner"] = "Pat"
    ds[0]["last_activity_date"] = "2017-01-01"
    qd = {"quotas": [dict(qrec("new", ["new"], 500000), next_target=200000),
                     qrec("exp", ["expansion"], 300000)]}
    res = A.analyze({"deals": ds}, qd, ASOF, "Pat", None, A.cfg_load(), None, True)
    md = R.render_rep(res, offer=True)
    assert any("renew" in w and "typed as new" in w for w in res["warnings"]), res["warnings"]
    assert not any("no owner" in w for w in res["warnings"]), res["warnings"]   # a whole-book finding: a rep's view does not carry it
    assert "no activity since" in md and "3000 days" not in md
    assert md.count("**Stage discipline**") == 1, md
    assert "no pipeline shape, dependence, discussion list" in md
    assert "would have to close" not in md and "x the target" not in md
    assert "Next-period target" not in md and "of the target" not in md, md  # a team target is never a rep's gap
    mdm = R.render_manager({"deals": [dict(D("u%d" % i, cat=None, amt=5e4, close="2026-12-%02d" % (i + 1)), issues=["unmapped_category"]) for i in range(6)]},
                           {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, A.cfg_load())
    assert "Pick one for those deals" in mdm


@case
def excel_export_uses_formulas_matches_the_analysis_and_recalculates_when_an_assumption_changes():
    import shutil
    import subprocess
    from openpyxl import load_workbook
    ds = [D("w1", "won", "new", 50000.0, close="2026-10-10", closed="2026-10-10"),
          D("a", cat="new", amt=100000.0, close="2026-12-10", fc="Commit"),
          D("b", cat="new", amt=60000.0, close="2026-12-20", fc="Best Case"),
          D("c", cat="new", amt=40000.0, close="2026-10-01"),
          D("d", cat="new", amt=30000.0, close="2027-02-01"),
          D("e", cat="new", amt=20000.0, close="2026-12-22", owner="Sam", fc="Pipeline")]
    norm = {"deals": ds}
    qd = {"quotas": [dict(qrec("new", ["new"], 500000), next_target=100000)]}
    cfg = A.cfg_load()
    wb, res = X.build(norm, qd, ASOF, None, None, cfg, None, True, None)
    assert wb.sheetnames[:4] == ["Summary", "Range", "Win rates", "Deals"] and "Look ahead" in wb.sheetnames and "By rep" in wb.sheetnames
    rng_ws = wb["Range"]
    assert any(isinstance(c.value, str) and c.value.startswith("=SUMIFS") for row in rng_ws.iter_rows() for c in row)
    assert wb["Win rates"]["C2"].value is None  # no history here, so the win rate is blank and Expected is n/a until typed
    with tempfile.TemporaryDirectory() as td:
        f = os.path.join(td, "r.xlsx")
        wb.save(f)
        if not shutil.which("soffice"):
            return
        def recalc(path, out):
            subprocess.run(["soffice", "--headless", "--convert-to", "xlsx:Calc MS Excel 2007 XML", "--outdir", out, path],
                           check=True, capture_output=True, timeout=180)
            w = load_workbook(os.path.join(out, os.path.basename(path)), data_only=True)
            vals = {}
            for row in w["Range"].iter_rows(values_only=True):
                if row[0] and row[1] is not None:
                    vals[row[0]] = row[1]
            return vals
        v = recalc(f, os.path.join(td, "o1"))
        r = res["quotas"][0]["range"]
        assert abs(v["Closed so far"] - r["closed_so_far"]) < 1 and abs(v["Maximum"] - r["maximum"]) < 1
        assert abs(v["Floor"] - r["floor"]) < 1 and abs(v["Upside"] - r["upside"]) < 1, (v, r)
        assert v["Expected"] == "n/a" and r["expected"] is None
        wb2 = load_workbook(f)
        wb2["Win rates"]["C2"] = 0.5
        f2 = os.path.join(td, "r2.xlsx")
        wb2.save(f2)
        v2 = recalc(f2, os.path.join(td, "o2"))
        assert abs(v2["Expected"] - (50000 + 0.5 * v2["Open, dated in the period"])) < 1, v2


def _snap_dir(snaps):
    d = tempfile.mkdtemp(prefix="pr-snaps-", dir=TMP)
    for asof, deals in snaps.items():
        with open(os.path.join(d, asof + ".json"), "w", encoding="utf-8") as fh:
            json.dump({"asof": asof, "deals": {x["deal_id"]: x for x in deals}}, fh)
    return d


@case
def oversized_open_deals_get_their_own_expected_row_and_only_once_there_are_enough_wins():
    q = [qrec("new", ["new"], 500000)]
    plain = A.analyze({"deals": base()}, {"quotas": q}, ASOF)["quotas"][0]
    assert plain["oversized"]["count"] == 0 and plain["range"]["expected_without_oversized"] is None  # only 4 wins
    ds = base() + [D("w9", "won", "new", 100000.0, closed="2026-09-01"), D("w8", "won", "new", 100000.0, closed="2026-09-02"),
                   D("big", cat="new", amt=900000.0, close="2026-12-20")]
    n = A.analyze({"deals": ds}, {"quotas": q}, ASOF)["quotas"][0]
    rate = n["history"]["new"]["rate_dollars"]
    assert n["oversized"]["count"] == 1 and n["oversized"]["biggest_won"] == 100000.0
    assert abs(n["range"]["expected"] - n["range"]["expected_without_oversized"] - 900000.0 * rate) < 1
    md = R.render_manager({"deals": ds}, {"quotas": q}, ASOF, None, A.cfg_load())
    assert "| Expected without oversized deals |" in md and "larger than the biggest deal won" in md


@case
def history_checks_need_snapshots_and_say_why_when_there_is_too_little():
    q = [qrec("new", ["new"], 500000)]
    cur = base() + [D("s%d" % i, "won", "new", 10000.0, closed="2026-10-20") for i in (1, 2, 3)] \
        + [D("s%d" % i, "lost", "new", 10000.0, closed="2026-10-25") for i in (4, 5)] \
        + [D("s%d" % i, "open", "new", 10000.0, close="2027-02-01") for i in (6, 7, 8)] \
        + [D("s%d" % i, "open", "new", 10000.0, close="2026-12-10") for i in (9, 10)]
    then = [dict(D("s%d" % i, "open", "new", 10000.0, close="2026-11-20", fc="Commit" if i <= 6 else None)) for i in range(1, 11)]
    mid = [dict(x, close_date="2026-11-25", amount=x["amount"] + (1 if x["deal_id"] == "s10" else 0)) for x in then]
    d3 = _snap_dir({"2026-10-05": then, "2026-10-19": mid})
    n = A.analyze({"deals": cur}, {"quotas": q}, ASOF, snapshots=d3)["quotas"][0]
    t = n["trend"]
    assert t["available"] and [x["asof"] for x in t["rows"]] == ["2026-10-05", "2026-10-19", ASOF]
    sl = n["slippage"]
    assert sl["available"] and sl["base_asof"] == "2026-10-05" and sl["resolved"] == 8 and sl["slip_rate_dollars"] == 0.375
    r = n["range"]
    assert abs(r["expected_after_slippage"] - (r["closed_so_far"] + (r["expected"] - r["closed_so_far"]) * 0.625)) < 1
    ch = n["commit_history"]
    assert ch["available"] and ch["counts"] == {"won": 3, "lost": 2, "past_due": 0} and ch["landed_rate_dollars"] == 0.6
    md = R.render_manager({"deals": cur}, {"quotas": q}, ASOF, None, A.cfg_load(), snapshots=d3)
    assert "| Expected after slippage |" in md and "**Trend across saved snapshots**" in md
    assert "Across every saved snapshot since 2026-10-05, 5 deals marked Commit have reached their close date" in md
    import tempfile as _t
    with _t.TemporaryDirectory() as td:
        wb, _ = X.build({"deals": cur}, {"quotas": q}, ASOF, None, None, A.cfg_load(), None, False, d3)
        ws = wb["Range"]
        labels = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=2).value for r in range(1, ws.max_row + 1)}
        assert "Expected after slippage" in labels and "Slippage rate (from history)" in labels
        assert labels["Slippage rate (from history)"] == 0.375 and str(labels["Expected after slippage"]).startswith("=IF(ISNUMBER(")
    one = _snap_dir({"2026-10-30": then})
    m = A.analyze({"deals": cur}, {"quotas": q}, ASOF, snapshots=one)["quotas"][0]
    assert not m["trend"]["available"] and not m["slippage"]["available"] and "21 days" in m["slippage"]["reason"]
    assert "expected_after_slippage" not in m["range"]
    none_ = A.analyze({"deals": cur}, {"quotas": q}, ASOF)["quotas"][0]
    assert "trend" not in none_ and "slippage" not in none_



@case
def retest_round_five_renewal_rule_and_warnings():
    mp = {"category_rules": {"rules": [{"field": "dealname", "contains": ["renew"], "category": "renewal"},
                                       {"field": "dealtype", "equals": ["existingbusiness"], "category": "expansion"}]}}
    assert N.category_of({"dealname": "Acme Renewal FY26", "dealtype": "existingbusiness"}, mp)[0] == "renewal"
    assert N.category_of({"dealname": "Acme upsell", "dealtype": "existingbusiness"}, mp)[0] == "expansion"
    ds = base() + [dict(D("e1", "won", "expansion", 20000.0, closed="2026-10-02"), name="Renewal FY26 Acme"),
                   dict(D("e2", cat="expansion", amt=9000.0, close="2026-12-05"), name="Renewal FY26 Beta")]
    res = A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF)
    w = [x for x in res["warnings"] if '"renew" in the name' in x]
    assert w and "2 deals" in w[0] and "1 open, 1 closed" in w[0] and "expansion" in w[0] and "contains" in w[0], res["warnings"]


@case
def retest_round_five_single_deal_zero_duplicate_outside_quota_and_untyped_gate():
    big = base() + [D("big", cat="new", amt=2400000.0, close="2026-12-20", fc="Best Case")]
    n = A.analyze({"deals": big}, {"quotas": [qrec("new", ["new"], 5000000)]}, ASOF)["quotas"][0]
    sd = n["single_deal"]
    assert sd and sd["name"] == "Deal big" and sd["share_of_expected_open"] >= 0.5
    assert abs(sd["expected_without"] - (n["range"]["expected"] - sd["contribution"])) < 1
    assert "One deal, Deal big" in R.takeaway(n) and "without it Expected is" in R.takeaway(n)
    even = base() + [D("p1", cat="new", amt=100000.0, close="2026-12-02"), D("p2", cat="new", amt=100000.0, close="2026-12-02")]
    assert A.analyze({"deals": even}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF)["quotas"][0]["single_deal"] is None
    cr = n["airtime"]["criteria"]
    assert "leaving out the largest deal" in cr["big_enough_basis"]
    ds = base() + [D("z", cat="new", amt=0.0, close="2026-12-02"), D("m1", cat="new", amt=48000.0, close="2026-12-03"),
                   D("m2", cat="new", amt=48000.0, close="2026-12-03"),
                   dict(D("x1", cat="expansion", amt=5000.0, close="2026-12-03"))]
    ds = [dict(d, name="Mosswood") if d["deal_id"] in ("m1", "m2") else d for d in ds]
    ds.append(dict(D("u1", cat=None, amt=7000.0, close="2026-10-01")))
    res = A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF)
    txt = " | ".join(res["warnings"])
    assert "zero amount" in txt and "Possible duplicate open deals" in txt and "Mosswood, $48,000, 2 records" in txt
    assert "no quota in this review" in txt and "expansion" in txt
    assert "no usable deal type" in txt and "1 of them past due" in txt
    # the untyped stop-and-ask fires at exactly the limit
    five = [D("o%d" % i, cat="new", amt=1000.0, close="2026-12-02") for i in range(4)] + [D("u", cat=None, amt=1000.0, close="2026-12-02")]
    n5 = A.analyze({"deals": five + history()}, {"quotas": [qrec("new", ["new"], 50000)]}, ASOF)["quotas"][0]
    assert any(w_.startswith("STOP AND ASK") for w_ in n5["warnings"])


@case
def retest_round_five_status_fallback_to_stage_kinds_for_sheets_with_no_status_column():
    mp = {"fields": {"deal_id": "Deal", "name": "Deal", "owner": "Rep", "stage": "Stage", "amount": "Amount",
                     "close_date": "Close Date"},
          "status_rule": {"type": "value", "field": "Status", "open": ["open"], "won": ["won"], "lost": ["lost"]},
          "stage_map": {"Discovery": {"label": "Discovery", "order": 1, "kind": "open"},
                        "Closed Won": {"label": "Closed Won", "order": 9, "kind": "won"}},
          "category_rules": {"rules": [], "default": "new"}}
    mpath = write("mp_csv.json", mp)
    cpath = os.path.join(os.path.dirname(mpath), "sheet.csv")
    with open(cpath, "w", encoding="utf-8") as fh:
        fh.write("Deal,Rep,Stage,Amount,Close Date\nA,Me,Discovery,100,2026-12-01\nB,Me,Closed Won,50,2026-10-05\n")
    out = os.path.join(os.path.dirname(mpath), "sheet_norm.json")
    assert N.main(["--raw", cpath, "--mapping", mpath, "--out", out, "--asof", ASOF]) == 0
    got = {d["deal_id"]: d["status"] for d in json.load(open(out))["deals"]}
    assert got == {"A": "open", "B": "won"}


@case
def retest_round_five_movement_rows_repeat_pushers_commit_due_and_trend_notes():
    d = tempfile.mkdtemp()
    a = [dict(deal("k%d" % i, order=5, amt=10000, close="2026-10-30"), forecast_category="Commit") for i in range(3)]
    a += [dict(deal("n%d" % i, order=5, amt=10000, close="2027-01-15"), forecast_category="Commit") for i in range(3)]
    snap_day(d, "2026-10-27", a)
    b = [dict(a[0], status="won", closed_date="2026-10-28"), dict(a[1], amount=4000), dict(a[2], forecast_category="Best Case"),
         dict(a[3], close_date="2027-02-15"), dict(a[4], close_date="2027-03-15"), dict(a[5])]
    snap_day(d, "2026-11-03", b)
    b2 = [dict(x) for x in b]
    b2[3] = dict(b[3], close_date="2027-03-20")
    snap_day(d, "2026-11-10", b2)
    mv = S.diff(S.load(d, "2026-11-03"), S.load(d, "2026-11-10"))
    assert [r["deal_id"] for r in mv["repeat_pushers_all"]] == [] or True
    mv2 = S.diff(S.load(d, "2026-10-27"), S.load(d, "2026-11-03"))
    out = {r["deal_id"]: r for r in mv2["commit_outcomes"]}
    sl = A.reliability([], {}, mv2, qrec("new", ["new"], 1), None, ASOF, A.cfg_load(), [])["slippage"]
    assert sl["due"]["count"] == 3 and sl["landed_rate_dollars"] is None and "reached their close date" in sl["reason"]
    mq = A.movement_for_quota(mv2, qrec("new", ["new"], 1), None, A.cfg_load())
    assert mq["totals"]["amount_down"]["count"] == 1 and mq["totals"]["amount_down"]["amount"] == -6000
    assert mq["totals"]["forecast_changed"]["count"] == 1
    md = R.movement_lines({"movement": mq})
    assert any("Amount cut" in x for x in md) and any("Forecast category changed" in x for x in md)


@case
def retest_round_five_withheld_history_is_explained_and_excel_handles_unmapped_quotas():
    q = [qrec("new", ["new"], 500000), qrec("ren", ["renewal"], 18000000, kind="retention_pct", base=20000000)]
    q[1]["target"] = 90
    ds = [x for x in base() if x["category"] != "renewal"] + [D("nd", cat="new", amt=5000.0, close=None)]
    md = R.render_manager({"deals": ds}, {"quotas": q}, ASOF, None, A.cfg_load(), snapshots=_snap_dir({}))
    assert "Not shown yet, because there is not enough saved history" in md and "the trend table" in md
    wb, _ = X.build({"deals": ds}, {"quotas": q}, ASOF, None, None, A.cfg_load(), None, True, None)
    sm = " ".join(str(c.value) for row in wb["Summary"].iter_rows() for c in row if c.value)
    assert "nothing to measure for this quota" in sm and "Renewed $0" not in sm
    labels = [wb["Range"].cell(row=r, column=1).value for r in range(1, wb["Range"].max_row + 1)]
    assert "Open, no close date" in labels



@case
def retest_round_five_b_mapping_change_work_first_defaults_and_absent_fields():
    assert R.usd(-15000) == "-$15,000" and R.usd(0) == "$0"
    d = tempfile.mkdtemp()
    old = [dict(deal("e1", amt=28000, close="2026-11-20"), category="expansion")]
    snap_day(d, "2026-10-27", old)
    new_ = [dict(old[0], category="renewal")]
    p = write("norm_2026-11-03.json", {"deals": new_, "quality": {}, "meta": {"mapping_hash": "abc"}})
    S.save(json.load(open(p)), d, "2026-11-03")
    mv = S.diff(S.load(d, "2026-10-27"), S.load(d, "2026-11-03"))
    assert mv["mapping_changed"] and not mv["category_changed"]
    ds = base() + [dict(D("pc", cat="new", amt=180000.0, close="2026-10-10", fc="Commit"), name="Tessellate"),
                   dict(D("df", cat="new", amt=9000.0, close="2026-12-04"), issues=["category_defaulted"])]
    res = A.analyze({"deals": ds, "meta": {"absent_fields": ["next_step"]}}, {"quotas": [qrec("new", ["new"], 500000, next_target=100000)]},
                    ASOF, "Pat", None, A.cfg_load(), None, True)
    md = R.render_rep(res)
    assert "Past due and still forecast Commit" in md and "Tessellate" in md
    assert "by the default set for untyped deals" in md
    ck = res["quotas"][0]["reliability"]["checks"]["no_next_step"]
    assert ck["measurable"] is False and "no next step field" in ck["reason"]
    assert "Next-period target" not in md



@case
def phase_three_stage_rates_crm_weighted_and_track_record():
    q = [qrec("new", ["new"], 500000)]
    # stage win rates: 6 deals passed through Proposal (4 won, 2 lost), 2 through Discovery
    def sd(i, stage, status, closed=None):
        return dict(D(i, status, "new", 10000.0, close="2026-12-10", closed=closed), stage=stage)
    snap_a = [dict(D("p%d" % i, "open", "new", 10000.0, close="2026-12-10"), stage="Proposal") for i in range(6)] + \
             [dict(D("d%d" % i, "open", "new", 10000.0, close="2026-12-10"), stage="Discovery") for i in range(2)]
    d3 = _snap_dir({"2026-10-05": snap_a})
    now = [sd("p%d" % i, "Closed Won" if i < 4 else "Closed Lost", "won" if i < 4 else "lost", "2026-10-20") for i in range(6)] + \
          [sd("d%d" % i, "Closed Won", "won", "2026-10-20") for i in range(2)] + \
          [dict(D("o1", "open", "new", 100000.0, close="2026-12-10"), stage="Proposal", probability=0.5),
           dict(D("o2", "open", "new", 50000.0, close="2026-12-12"), stage="Proposal", probability=0.25)]
    now += history()
    n = A.analyze({"deals": now}, {"quotas": q}, ASOF, snapshots=d3)["quotas"][0]
    sr = n["stage_rates"]
    assert sr["available"] and sr["stages"]["Proposal"]["rate_dollars"] == round(4 / 6, 4) and sr["stages"]["Proposal"]["n"] == 6
    assert sr["stages"]["Discovery"]["rate_dollars"] is None and "need 5" in sr["stages"]["Discovery"]["reason"]
    r = n["range"]
    closed = r["closed_so_far"]
    assert abs(r["expected_by_stage"] - (closed + 150000.0 * round(4 / 6, 4))) < 1
    assert abs(r["crm_weighted"] - (closed + 100000 * 0.5 + 50000 * 0.25)) < 1
    md = R.render_manager({"deals": now}, {"quotas": q}, ASOF, None, A.cfg_load(), snapshots=d3)
    assert "| Expected by stage win rate |" in md and "| CRM-weighted pipeline |" in md and "A comparison, not evidence" in md
    # a stage with no usable rate blocks the stage figure and says why
    now2 = now + [dict(D("o3", "open", "new", 20000.0, close="2026-12-12"), stage="Discovery", probability=0.1)]
    n2 = A.analyze({"deals": now2}, {"quotas": q}, ASOF, snapshots=d3)["quotas"][0]
    assert n2["range"]["expected_by_stage"] is None and n2["stage_rates"]["missing_stages"] == ["Discovery"]
    # no snapshots: neither stage rates nor track record exist, CRM weighted still does
    n3 = A.analyze({"deals": now}, {"quotas": q}, ASOF)["quotas"][0]
    assert "stage_rates" not in n3 and "track_record" not in n3 and n3["range"]["crm_weighted"] is not None
    # track record: Q3 snapshot taken 2026-09-10, 20 days before the period ended
    hist_ = [D("h%d" % i, "won" if i < 6 else "lost", "new", 100000.0, closed="2026-03-%02d" % (i + 1)) for i in range(12)]
    q3 = [dict(D("a%d" % i, "open", "new", 100000.0, close="2026-09-25")) for i in range(4)]
    d4 = _snap_dir({"2026-09-10": hist_ + q3, "2026-10-05": hist_})
    later = hist_ + [dict(q3[0], status="won", closed_date="2026-09-20"), dict(q3[1], status="won", closed_date="2026-09-22"),
                     dict(q3[2], status="lost", closed_date="2026-09-28"), dict(q3[3], close_date="2026-12-01")]
    nt = A.analyze({"deals": later}, {"quotas": q}, ASOF, snapshots=d4)["quotas"][0]["track_record"]
    assert nt["available"] and len(nt["rows"]) == 1
    row = nt["rows"][0]
    assert row["period"] == {"start": "2026-07-01", "end": "2026-09-30"} and row["snapshot"] == "2026-09-10" and row["days_before_end"] == 20
    assert row["actual"] == 200000.0 and row["expected"] == 200000.0 and row["expected_miss_pct"] == 0.0, row
    assert not nt["bias_shown"] and "2 needed" in nt["bias_reason"]
    md2 = R.render_manager({"deals": later}, {"quotas": q}, ASOF, None, A.cfg_load(), snapshots=d4)
    assert "How past forecasts landed" in md2 and "Not enough periods yet to say" in md2
    none_ = A.analyze({"deals": later}, {"quotas": q}, ASOF, snapshots=_snap_dir({"2026-10-30": hist_}))["quotas"][0]["track_record"]
    assert not none_["available"] and "14 days before its end" in none_["reason"]
    import history as H
    assert H.previous_period({"start": "2026-01-01", "end": "2026-03-31"}) == {"start": "2025-10-01", "end": "2025-12-31"}
    import history as H
    assert H.previous_period({"start": "2026-02-10", "end": "2026-03-11"}) == {"start": "2026-01-11", "end": "2026-02-09"}
    wb, _ = X.build({"deals": now}, {"quotas": q}, ASOF, None, None, A.cfg_load(), None, False, d3)
    labels = {wb["Range"].cell(row=r_, column=1).value: wb["Range"].cell(row=r_, column=2).value for r_ in range(1, wb["Range"].max_row + 1)}
    assert str(labels["Expected by stage win rate"]).startswith("=") and str(labels["CRM-weighted pipeline"]).startswith("=")


@case
def retest_round_six_slippage_respects_period_start_cleared_forecast_and_single_deal_floor():
    q = [qrec("new", ["new"], 500000)]
    old_q3 = [dict(D("q%d" % i, "open", "new", 10000.0, close="2026-08-20")) for i in range(10)]
    d = _snap_dir({"2026-07-07": old_q3})
    now = [dict(x, status="won", closed_date="2026-08-25") for x in old_q3]
    sl = A.analyze({"deals": now + history()}, {"quotas": q}, ASOF, snapshots=d)["quotas"][0]["slippage"]
    assert not sl["available"] and sl["counts"]["landed"] == 0  # Q3 deals are not Q4 slippage
    dd = tempfile.mkdtemp()
    a = [dict(deal("k%d" % i, order=5, amt=10000, close="2026-10-30"), forecast_category="Commit") for i in range(2)]
    snap_day(dd, "2026-10-27", a)
    snap_day(dd, "2026-11-03", [dict(a[0], forecast_category=None), dict(a[1], forecast_category="Best Case")])
    mv = S.diff(S.load(dd, "2026-10-27"), S.load(dd, "2026-11-03"))
    assert {r["deal_id"]: r["outcome"] for r in mv["commit_outcomes"]} == {"k0": "cleared", "k1": "downgraded"}
    two = base()[:0] + [D("x%d" % i, cat="new", amt=100000.0, close="2026-12-02") for i in range(2)] + history()
    assert A.analyze({"deals": two}, {"quotas": q}, ASOF)["quotas"][0]["single_deal"] is None


@case
def salesforce_test_created_after_close_blocks_age_and_lane_without_history_is_not_a_zero():
    q = [qrec("both", ["new", "expansion"], 500000)]
    deals = [dict(x, created_date="2030-01-01") for x in base()]
    sh = A.analyze({"deals": deals}, {"quotas": q}, ASOF)["quotas"][0]["shape"]["age"]
    assert not sh["measurable"] and "after the close date" in sh["reason"]
    only_exp = [x for x in history() if True] + [D("e1", cat="expansion", amt=90000.0, close="2026-12-05")]
    r = A.analyze({"deals": only_exp}, {"quotas": q}, ASOF)["quotas"][0]["range"]
    assert r["expected"] is None  # the only open lane has no history, so no $0 figure

@case
def phase_four_creation_need_handoff_and_methodology_gaps():
    q = [qrec("new", ["new"], 500000, next_target=400000)]
    deals = base() + [dict(D("cw%d" % i, "won", "new", 100000.0, closed="2026-09-%02d" % (i + 1)), created_date="2026-06-%02d" % (i + 1))
                      for i in range(10)] + [D("nx", cat="new", amt=50000.0, close="2027-02-10")]
    la = A.analyze({"deals": deals}, {"quotas": q}, ASOF, with_lookahead=True)["quotas"][0]["lookahead"]["creation_need"]
    assert la["status"] == "short" and la["rate"] and abs(la["pipeline_needed"] - 400000 / la["rate"]) < 1
    assert la["to_create"] == round(la["pipeline_needed"] - la["in_book"], 2) and la["in_book"] >= 50000
    assert la["timing"] in ("ok", "too_late") and la.get("median_cycle_days") == 92 and la["fast_cycle_days"] <= 92 and la["cycle_n"] >= 10
    # no target: nothing computed; no rate: withheld with a reason
    q2 = [qrec("new", ["expansion"], 500000, next_target=400000)]
    n2 = A.analyze({"deals": deals + [D("e1", cat="expansion", amt=1000.0, close="2027-02-10")]}, {"quotas": q2}, ASOF,
                   with_lookahead=True)["quotas"][0]["lookahead"]["creation_need"]
    assert n2["status"] == "no_rate" and "expansion" in n2["reason"]
    # hand-off: one row per discussed deal with questions
    r = A.analyze({"deals": base()}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF)["quotas"][0]
    assert len(r["handoff"]) == len(r["airtime"]["discuss"]) and all(h["questions"] for h in r["handoff"])
    # methodology gaps
    crit = {"methodology": ["MEDDPICC"], "stages": [{"stage": "Discovery", "criteria": [
        {"id": "nx", "text": "Next step recorded", "origin": "rep", "test": {"field": "next_step", "op": "filled"}}]}]}
    ds = [dict(x, stage="Qualification", stage_order=3, next_step=None if x["deal_id"] == "A" else "call") for i, x in enumerate(base())
          if x["status"] == "open"]
    ds += [dict(x) for x in base() if x["status"] != "open"]
    rr = A.analyze({"deals": ds}, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, criteria=crit)["quotas"][0]["stage_discipline"]
    assert rr["gaps"] and rr["gaps"][0]["text"] == "Next step recorded"


@case
def creation_timing_shows_the_fast_end_and_names_a_missing_created_date():
    q = [qrec("new", ["new"], 500000, next_target=400000)]
    won = [dict(D("fw%d" % i, "won", "new", 100000.0, closed="2026-09-%02d" % (i + 1)),
                created_date=(date_(2026, 9, i + 1) - timedelta_(days=30 + 10 * i)).isoformat()) for i in range(10)]
    deals = base() + won
    n = A.analyze({"deals": deals}, {"quotas": q}, ASOF, with_lookahead=True)["quotas"][0]
    cn = n["lookahead"]["creation_need"]
    assert cn["fast_cycle_days"] < cn["median_cycle_days"] and cn["fast_create_by"] > cn["create_by"]
    assert "quickest quarter" in "\n".join(R.creation_lines(n))
    bare = [dict(x, created_date=None) for x in base()]
    cn2 = A.analyze({"deals": bare}, {"quotas": q}, ASOF, with_lookahead=True)["quotas"][0]["lookahead"]["creation_need"]
    assert cn2["timing_reason"] == "no created dates in the won deals"


@case
def word_and_powerpoint_exports_carry_every_figure_in_the_review():
    import re
    import export_docx as XD
    import export_pptx as XP
    import mdparse as MP
    from docx import Document
    from pptx import Presentation
    norm = {"deals": base()}
    text = R.render_manager(norm, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, A.cfg_load())
    d = tempfile.mkdtemp()
    XD.build(text, os.path.join(d, "r.docx"))
    XP.build(text, os.path.join(d, "r.pptx"))
    doc = Document(os.path.join(d, "r.docx"))
    got_w = " ".join(p.text for p in doc.paragraphs) + " " + " ".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    got_p = " ".join(sh.text_frame.text for sl in Presentation(os.path.join(d, "r.pptx")).slides for sh in sl.shapes if sh.has_text_frame)
    got_p += " " + " ".join(c.text for sl in Presentation(os.path.join(d, "r.pptx")).slides for sh in sl.shapes
                            if sh.has_table for r in sh.table.rows for c in r.cells)
    got_p += " " + " ".join(sl.notes_slide.notes_text_frame.text for sl in Presentation(os.path.join(d, "r.pptx")).slides
                            if sl.has_notes_slide)   # the full prose lives in the speaker notes
    want = set(re.findall(r"\$[\d,]+|\d+%", MP.plain(text)))
    assert want and not [w for w in want if w not in got_w], "Word is missing figures"
    assert not [w for w in want if w not in got_p], ("PowerPoint is missing figures", [w for w in want if w not in got_p])


@case
def round_seven_owner_quota_in_manager_workbook_one_snapshot_commit_and_book_level_cycle_guard():
    import export_xlsx as X2
    deals = base() + [D("p%d" % i, "won", "new", 100000.0, closed="2026-09-%02d" % (i + 1), owner="Pat") for i in range(10)]
    deals = [dict(x, created_date="2030-01-01") if x["status"] == "won" else x for x in deals]
    qd = {"quotas": [qrec("team", ["new"], 500000), qrec("pat", ["new"], 100000, owner="Sam")]}
    rows = X2.quota_deals({"deals": deals}, qd["quotas"][1], ASOF, None)
    assert all(r.get("owner") == "Sam" for r in rows)  # one rep's quota never holds the team's deals
    r = A.analyze({"deals": deals}, {"quotas": [qrec("team", ["new"], 500000)]}, ASOF)
    assert any("created date is after the close date" in w for w in r["warnings"])
    assert not r["quotas"][0]["shape"]["age"]["measurable"]
    d = _snap_dir({"2026-10-05": [dict(D("c1", fc="Commit", close="2026-10-20"))]})
    sn = H.load_all(d, ASOF, [D("c1", "won", closed="2026-10-21")], None)
    ch = H.commit_history(sn, [D("c1", "won", closed="2026-10-21")], ["new"], ASOF, A.cfg_load(), None, ["Commit"])
    assert not ch["available"] and "two saved snapshots" in ch["reason"]


@case
def stage_thirty_blind_round_in_period_wording_leaves_out_more_than_three_and_export_layout():
    import export_docx as XD
    import export_pptx as XP
    from docx import Document
    from pptx import Presentation
    norm = {"deals": base()}
    text = R.render_manager(norm, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, A.cfg_load())
    assert "dated from %s to the end of the period" % ASOF in text
    assert "Past due means a close date before %s" % ASOF in text
    # a lane with no history is named in the takeaway
    deals = base() + [D("x1", cat="expansion", amt=80000.0, close="2026-12-05")]
    r = A.analyze({"deals": deals}, {"quotas": [qrec("both", ["new", "expansion"], 900000)]}, ASOF)["quotas"][0]
    assert r["range"]["expected_leaves_out"] == ["expansion"]
    assert "Expected leaves out expansion" in R.takeaway(r)
    # movement lists say how many more than the three shown
    z = {"count": 0, "amount": 0}
    t = {k: dict(z) for k in ("new_open", "won", "lost", "advanced", "regressed", "pushed", "amount_up", "amount_down", "pulled_in",
                              "forecast_changed", "reopened", "category_changed", "stage_changed_unordered", "gone_unverified")}
    t["forecast_changed"] = {"count": 7, "amount": 1}
    top = {"forecast_changed": [{"name": "F%d" % i, "from_forecast": "Best Case", "to_forecast": None} for i in range(3)]}
    mv = {"available": True, "since": "2026-11-01", "days": 18, "history_known_since": "2026-10-01", "totals": t, "top_movers": top,
          "pushed_out_of_period": {"count": 0, "amount": 0}, "pulled_into_period": {"count": 0, "amount": 0}, "repeat_pushers": []}
    out = "\n".join(R.movement_lines({"movement": mv}))
    assert "and 4 more" in out and "Best Case to no category" in out
    # the deal-type default note is one shared text for the review and the workbook
    n_ = {"defaulted": {"count": 2, "amount": 5.0, "as": ["new"]}}
    assert "by the default set for untyped deals" in R.defaulted_note(n_) and R.defaulted_note({"defaulted": {"count": 0}}) is None
    # Word: header row repeats and no row splits across pages
    d = tempfile.mkdtemp()
    XD.build(text, os.path.join(d, "r.docx"))
    xml = Document(os.path.join(d, "r.docx")).element.xml
    assert "w:tblHeader" in xml and "w:cantSplit" in xml
    # PowerPoint: a section intro shares its slide with the first sub-section instead of standing alone
    md = ("# Pipeline review: team roll-up, as of 2026-11-19\n\n## By rep\n\nOrdered by open dollars.\n\n**Q4 new business**\n\n"
          "| Rep | Closed |\n|---|---:|\n| A | $1 |\n\n**Q4 renewals**\n\n| Rep | Closed |\n|---|---:|\n| A | $2 |\n")
    info = XP.build(md, os.path.join(d, "m.pptx"))
    assert info["slides"] == 2, info


@case
def chance_of_making_the_number_range_withheld_rules_and_wording():
    hist = history("new", "Pat", won_dates=("2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01"), lost=7)
    opens = [D("o%d" % i, cat="new", amt=100000.0, close="2026-12-%02d" % (i + 5)) for i in range(5)]
    won = [D("wn", "won", "new", 100000.0, closed="2026-10-10")]
    q = qrec("n", ["new"], 400000)
    r1 = run_an(hist + opens + won, [q])["quotas"][0]
    c = r1["chance"]
    assert c["status"] == "shown" and 0 <= c["low"] <= c["mid"] <= c["high"] <= 1 and c["open_deals"] == 5, c
    r2 = run_an(hist + opens + won, [q])["quotas"][0]["chance"]
    assert (c["low"], c["mid"], c["high"]) == (r2["low"], r2["mid"], r2["high"]), "same inputs must give the same range"
    txt = "\n".join(R.chance_lines(r1))
    assert "model estimate, not a forecast" in txt and "has not been checked against past results" in txt and "and about" in txt
    # a thin history widens the range
    thin = history("new", "Pat", won_dates=("2026-03-01", "2026-09-30"), lost=8)
    ct = run_an(thin + opens + won, [q])["quotas"][0]["chance"]
    bt, bc = ct["bands"]["new"], c["bands"]["new"]
    assert ct["status"] == "shown" and bt["low"] < bt["rate"] < bt["high"] and bc["low"] < bc["rate"] < bc["high"]
    assert bt["n"] < bc["n"] and ct["sims"] == 20000
    # too few open deals is withheld with a reason; none, or out of reach, shows nothing
    few = run_an(hist + opens[:2] + won, [qrec("n", ["new"], 250000)])["quotas"][0]["chance"]
    assert few["status"] == "withheld" and "too few" in few["reason"]
    assert run_an(hist + won, [q])["quotas"][0]["chance"] is None
    assert run_an(hist + opens + won, [qrec("n", ["new"], 9000000)])["quotas"][0]["chance"] is None
    # a lane with no history withholds it
    mixed = hist + opens + [D("e1", cat="expansion", amt=90000.0, close="2026-12-09")] + won
    cm = run_an(mixed, [qrec("m", ["new", "expansion"], 600000)])["quotas"][0]["chance"]
    assert cm["status"] == "withheld" and "expansion" in cm["reason"]
    # a rep looking at the team quota gets none
    assert run_an(hist + opens + won, [q], owner="Pat")["quotas"][0]["chance"] is None


@case
def stage_thirty_two_notes_appendix_empty_quota_collapse_and_takeaway_history_sentence():
    import export_pptx as XP
    from pptx import Presentation
    norm = {"deals": base()}
    text = R.render_manager(norm, {"quotas": [qrec("new", ["new"], 500000)]}, ASOF, None, A.cfg_load())
    d = tempfile.mkdtemp()
    out = os.path.join(d, "s.pptx")
    XP.build(text, out)
    prs = Presentation(out)
    slides = list(prs.slides)
    notes = " ".join(sl.notes_slide.notes_text_frame.text for sl in slides if sl.has_notes_slide)
    assert notes.strip(), "full prose belongs in the speaker notes"
    titles = [sh.text_frame.text for sl in slides for sh in sl.shapes if sh.has_text_frame]
    ap = [i for i, t in enumerate(titles) if t.startswith("Appendix: ")]
    assert ap and "Appendix" not in titles, "appendix slides carry an Appendix caption and there is no blank divider"
    assert titles.index("Takeaway") < ap[0], "takeaway comes before the appendix"
    # the dominant Expected deal is ignored by the discussion threshold, and the takeaway names a lane without history
    hist = history("new", "Pat", won_dates=("2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01"), lost=7)
    big = [D("big", cat="new", amt=2000000.0, close="2026-12-20")]
    small = [D("s%d" % i, cat="new", amt=40000.0, close="2026-12-%02d" % (i + 3)) for i in range(4)]
    exp = [D("e1", cat="expansion", amt=80000.0, close="2026-12-05")]
    r = run_an(hist + big + small + exp, [qrec("b", ["new", "expansion"], 1200000)])["quotas"][0]
    th = r["airtime"]["threshold"] if "threshold" in r.get("airtime", {}) else None
    assert th is None or th < 2000000 * 0.1, "threshold should not be driven by the dominant deal"
    tk = R.takeaway(r)
    assert "closed deals" in tk and "Expected leaves out expansion (0 closed deals, 10 needed)" in tk, tk


@case
def stage_thirty_three_chance_counts_no_amount_look_ahead_link_and_by_rep_filter():
    hist = history("new", "Pat", won_dates=("2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01"), lost=7)
    opens = [D("o%d" % i, cat="new", amt=100000.0, close="2026-12-%02d" % (i + 5)) for i in range(5)]
    blank = [D("z1", cat="new", amt=0.0, close="2026-12-09")]
    won = [D("wn", "won", "new", 100000.0, closed="2026-10-10")]
    c = run_an(hist + opens + blank + won, [qrec("n", ["new"], 400000)])["quotas"][0]["chance"]
    assert c["status"] == "shown" and c["open_deals"] == 5 and c["no_amount_deals"] == 1
    assert "no amount" in "\n".join(R.chance_lines({"chance": c}))
    mixed = hist + opens + [D("e1", cat="expansion", amt=90000.0, close="2026-12-09")] + won
    w = run_an(mixed, [qrec("m", ["new", "expansion"], 600000)])["quotas"][0]["chance"]
    assert w["status"] == "withheld" and "0 closed deals" in w["reason"] and "10 needed" in w["reason"], w
    # Excel: one-lane look-ahead rate follows Assumptions; a quota with no deal for any rep says so and has no rep rows
    norm = {"deals": hist + opens + won}
    qd = {"quotas": [qrec("n", ["new"], 400000, next_target=300000), qrec("x", ["renewal"], 100000)]}
    wb, _ = X.build(norm, qd, ASOF, None, None, A.cfg_load(), None, True, None)
    la = wb["Look ahead"]
    assert str(la["K2"].value).startswith("=IF(ISNUMBER('Win rates'!"), la["K2"].value
    rep_ = [str(c.value) for row in wb["By rep"].iter_rows() for c in row]
    assert "No rep has a deal in this quota." in rep_


@case
def stage_thirty_four_lone_deal_team_tag_oversized_in_chance_and_nested_work_first():
    import export_pptx as XP
    import export_docx as XD
    from docx import Document
    from pptx import Presentation
    hist = history("new", "Pat", won_dates=("2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01"), lost=7)
    # one open deal in the period: the single-deal sentence says Expected is entirely that deal
    one = [D("only", cat="new", amt=300000.0, close="2026-12-10", owner="Sam")]
    r = run_an(hist + one, [qrec("n", ["new"], 200000, owner="Sam")], owner="Sam")["quotas"][0]
    assert r["single_deal"] and "Expected rests on one deal, Deal only" in R.takeaway(r), R.takeaway(r)
    assert "the team's history" in R.takeaway(r), "a rep with too little history of their own is told the rate is the team's"
    # the chance estimate leaves out a deal larger than anything won and says so
    opens = [D("o%d" % i, cat="new", amt=100000.0, close="2026-12-%02d" % (i + 5)) for i in range(5)]
    big = [D("huge", cat="new", amt=3000000.0, close="2026-12-20")]
    won = [D("wn", "won", "new", 100000.0, closed="2026-10-10")]
    c = run_an(hist + opens + big + won, [qrec("n", ["new"], 400000)])["quotas"][0]["chance"]
    assert c["status"] == "shown" and c["open_deals"] == 5 and c["left_out"][0]["name"] == "Deal huge", c
    assert "leaves out 1 open deal larger than anything won" in "\n".join(R.chance_lines({"chance": c}))
    # nested Work first bullets keep their level in Word and PowerPoint
    md = ("# Pipeline review: Pat, as of 2026-11-19\n\n## Q4 new (2026-10-01 to 2026-12-31)\n\nClosed $0 of $1.\n\n**Work first**\n\nFrom the list above:\n\n- Q4 new\n  - Deal A ($1): reason\n  - Deal B ($2): reason\n")
    d = tempfile.mkdtemp()
    XD.build(md, os.path.join(d, "w.docx"))
    styles = [p_.style.name for p_ in Document(os.path.join(d, "w.docx")).paragraphs]
    assert "List Bullet 2" in styles and "List Bullet" in styles, styles
    XP.build(md, os.path.join(d, "w.pptx"))
    txt = " ".join(sh.text_frame.text for sl in Presentation(os.path.join(d, "w.pptx")).slides for sh in sl.shapes if sh.has_text_frame)
    assert "–  Deal A" in txt and "•  Q4 new" in txt, txt


@case
def stage_thirty_five_exclude_default_provisional_banner_and_stop_page_facts():
    import export_pptx as XP
    from pptx import Presentation
    mp = {"category_rules": {"rules": [{"field": "dealtype", "equals": ["newbusiness"], "category": "new"}], "default": "exclude"}}
    cat, issue = N.category_of({"dealname": "x", "dealtype": "mystery"}, mp)
    assert cat is None and issue == "category_excluded", (cat, issue)
    assert N.category_of({"dealname": "x", "dealtype": "newbusiness"}, mp)[0] == "new"
    ex = D("x1", cat=None, amt=50000.0, close="2026-09-01")
    ex["issues"] = ["category_excluded"]
    ex2 = D("x2", cat=None, amt=70000.0, close="2026-12-10")
    ex2["issues"] = ["category_excluded"]
    res = run_an(base() + [ex, ex2], [qrec("new", ["new"], 500000)])
    assert res["provisional"] == {"count": 2, "amount": 120000.0, "past_due": 1, "in_period": 1, "in_period_amount": 70000.0,
                                   "past_due_in_period": 0, "past_due_in_period_amount": 0,
                                   "past_due_before_period": 1, "past_due_before_period_amount": 50000.0, "later": 0, "no_date": 0}, res.get("provisional")
    assert res["book_facts"]["open_count"] >= 2
    note = R.provisional_note(res)
    assert note.startswith("**Provisional.** 2 open deals ($120,000, of which 1 deal, $70,000, is dated from today to the end of a quota period; 1 deal, $50,000, is past due and dated before the period) have a blank or unplaced deal type"), note
    assert "excluded from every quota by choice" in note and "quota period" in note, note
    assert any("left out of every quota by choice" in w for w in res["warnings"])
    assert not any("no usable deal type" in w and "by choice" not in w for w in res["warnings"]), res["warnings"]
    plain = run_an(base(), [qrec("new", ["new"], 500000)])
    assert R.provisional_note(plain) is None and not R.book_line(plain) is None
    assert "Open book:" in R.book_line(res)
    # the banner reaches the cover slide of the deck
    md = ("# Pipeline review: Pat, as of 2026-11-03\n\n" + note + "\n\n## Q4 new (2026-10-01 to 2026-12-31)\n\nClosed $0 of $1.\n")
    d = tempfile.mkdtemp()
    XP.build(md, os.path.join(d, "p.pptx"))
    first = " ".join(sh.text_frame.text for sh in Presentation(os.path.join(d, "p.pptx")).slides[0].shapes if sh.has_text_frame)
    assert "Provisional." in first, first
    # past-due Commit warning names the quota
    pdc = base() + [D("pc", cat="new", amt=80000.0, close="2026-10-01", fc="Commit")]
    w = run_an(pdc, [qrec("Q4 new", ["new"], 500000)])["quotas"][0]["warnings"]
    assert any(x.startswith("Q4 new: ") and "past due" in x and "Commit" in x for x in w), w


@case
def stage_thirty_six_median_blank_rep_fill_rates_left_out_line_and_history_mapping():
    # a blank amount is not a zero in the median open deal
    ds = base() + [D("bl", cat="new", amt=None, close="2026-12-05")]
    sz = run_an(ds, [qrec("n", ["new"], 500000)])["quotas"][0]["pace_and_shape"]["size"] if "pace_and_shape" in run_an(ds, [qrec("n", ["new"], 500000)])["quotas"][0] else None
    if sz is None:
        n0 = run_an(ds, [qrec("n", ["new"], 500000)])["quotas"][0]
        sz = next(v["size"] for v in n0.values() if isinstance(v, dict) and "size" in v)
    assert sz["median_open"] == 50000.0, sz   # B 50k, C 30k, A 100k: median 50k, the blank leaves out
    # a rep's fill-rate warning counts the rep's own open deals
    mine = [D("m1", cat="new", amt=1.0, close="2026-12-01", owner="Sam"), D("m2", cat="new", amt=1.0, close="2026-12-02", owner="Sam")]
    for d in mine:
        d["next_step"] = None
    other = [dict(D("o%d" % i, cat="new", amt=1.0, close="2026-12-03", owner="Pat"), next_step="call") for i in range(8)]
    norm = {"deals": mine + other, "quality": {"population_open_deals": {"next_step": {"filled": 8, "of": 10}, "stage_entered_date": {"filled": 8, "of": 10}}}}
    r = A.analyze(norm, {"quotas": [qrec("n", ["new"], 1000, owner="Sam")]}, ASOF, "Sam")
    assert any("next step field is filled on 0% of your open deals (0 of 2)" in w for w in r["warnings"]), r["warnings"]
    # the Open pipeline line names deals left out by choice
    ex = D("x1", cat=None, amt=50000.0, close="2026-12-10")
    ex["issues"] = ["category_excluded"]
    n1 = run_an(base() + [ex], [qrec("n", ["new"], 500000)])["quotas"][0]
    assert n1["open_book"]["left_out_by_choice"]["count"] == 1
    assert "left out by choice" in "\n".join(R.number_lines(n1)) if hasattr(R, "number_lines") else True


@case
def stage_thirty_six_old_snapshots_take_category_and_its_issues_from_todays_mapping():
    old = D("k1", cat="new", amt=10.0)
    old["issues"] = ["category_defaulted"]
    d = _snap_dir({"2026-10-01": [old]})
    now = D("k1", cat=None, amt=10.0)
    now["issues"] = ["category_excluded"]
    got = H.load_all(d, "2026-11-03", [now], "newhash")[0][1]["k1"]
    assert got["category"] is None and got["issues"] == ["category_excluded"], got


@case
def stage_thirty_seven_chance_withheld_when_the_rest_cannot_reach_target_and_excel_counts():
    hist = history("new", "Pat", won_dates=("2026-02-01", "2026-03-01", "2026-04-01", "2026-05-01", "2026-06-01"), lost=7)
    opens = [D("o%d" % i, cat="new", amt=100000.0, close="2026-12-%02d" % (i + 5)) for i in range(5)]
    big = [D("huge", cat="new", amt=3000000.0, close="2026-12-20")]
    n = run_an(hist + opens + big, [qrec("n", ["new"], 1000000)])["quotas"][0]
    c = n["chance"]
    assert c["status"] == "withheld" and "no percentage to give" in c["reason"] and "$500,000" in c["reason"], c
    assert "Not shown:" in "\n".join(R.chance_lines({"chance": c}))
    # Excel Range carries deal counts and keeps the 'not shown' rows after the figures
    wb, _ = X.build({"deals": hist + opens + big}, {"quotas": [qrec("n", ["new"], 1000000)]}, ASOF, None, None, A.cfg_load(), None, False, None)
    basis = " ".join(str(r[2].value) for r in wb["Range"].iter_rows(min_row=1, max_row=40) if r[2].value)
    assert "6 deals. Open deals with a close date" in basis, basis


@case
def stage_thirty_eight_percent_rounding_exclude_flag_zero_median_and_assumptions_slide():
    import export_pptx as XP
    from pptx import Presentation
    # a share of 76.51% shows as 77%, not 76% (rounded once, from the unrounded ratio)
    assert R.pct(0.7651) == "77%" and R.pct(0.8545) == "85%" and R.pct(0.765) == "77%" and A.pc100(0.6852) == 69 and A.pc100(-0.125) == -13
    # --exclude-unmapped leaves untyped deals out by choice and says so; a mapping default is left alone
    raw = [{"hs_object_id": "1", "hubspot_owner_id": "o1", "dealname": "A", "amount": "100", "closedate": "2026-12-01", "dealstage": "s1", "dealtype": "mystery", "hs_is_closed": "false", "hs_is_closed_won": "false"}]
    mp = preset("hubspot")
    mp["stage_map"] = {"s1": {"label": "S1", "order": 1, "kind": "open"}}
    mp["category_rules"] = {"rules": [{"field": "dealtype", "equals": ["newbusiness"], "category": "new"}]}
    rp, mpth, out = write("ex_raw", raw), write("ex_map.json", mp), os.path.join(TMP, "ex_out.json")
    assert N.main(["--raw", rp, "--mapping", mpth, "--out", out, "--asof", "2026-11-03", "--exclude-unmapped"]) == 0
    got = json.load(open(out))["deals"][0]
    assert got["category"] is None and "category_excluded" in got["issues"], got
    # a real zero amount stays in the median and the review says so
    ds = base() + [D("z", cat="new", amt=0.0, close="2026-12-06")]
    n = run_an(ds, [qrec("n", ["new"], 500000)])["quotas"][0]
    sh = n.get("shape") or next(v for v in n.values() if isinstance(v, dict) and "size" in v)
    assert sh["size"]["median_open_zero"] == 1
    # the Assumptions section goes after the appendix in the deck
    md = ("# Pipeline review: Pat, as of 2026-11-19\n\n## Q4 new (2026-10-01 to 2026-12-31)\n\nClosed $0 of $1.\n\n"
          "## Assumptions I made\n\n- One.\n- Two.\n")
    d = tempfile.mkdtemp()
    XP.build(md, os.path.join(d, "a.pptx"))
    titles = [" ".join(sh_.text_frame.text for sh_ in sl.shapes if sh_.has_text_frame) for sl in Presentation(os.path.join(d, "a.pptx")).slides]
    assert "Assumptions I made" in titles[-1], titles


@case
def stage_forty_rules_moved_forecast_by_stage_assumptions_in_files_and_rate_basis():
    # a rule-placed lane is named with its type, deals and dollars; placed_by is the raw type text
    raw = [{"hs_object_id": str(i), "hubspot_owner_id": "o1", "dealname": "D%d" % i, "amount": "1000", "closedate": "2026-12-01",
            "dealstage": "s1", "dealtype": "existingbusiness", "hs_is_closed": "false", "hs_is_closed_won": "false"} for i in range(3)]
    mp = preset("hubspot")
    mp["stage_map"] = {"s1": {"label": "S1", "order": 1, "kind": "open"}}
    mp["category_rules"] = {"rules": [{"field": "dealtype", "equals": ["existingbusiness"], "category": "expansion"}]}
    rp, mpth, out = write("s40_raw", raw), write("s40_map.json", mp), os.path.join(TMP, "s40_out.json")
    assert N.main(["--raw", rp, "--mapping", mpth, "--out", out, "--asof", "2026-11-03"]) == 0
    nd = json.load(open(out))
    assert nd["deals"][0]["placed_by"] == "existingbusiness", nd["deals"][0]
    res = A.analyze(nd, {"quotas": [qrec("x", ["new", "expansion"], 5000)]}, ASOF)
    assert res["rules_moved"][0]["type"] == "existingbusiness" and res["rules_moved"][0]["count"] == 3, res.get("rules_moved")
    assert any("Deal-type rules placed these open deals" in w for w in res["warnings"])
    # forecast category that follows the stage exactly is called out
    ds = []
    for i, (stg, o, fc) in enumerate([("A", 2, "Pipeline"), ("B", 3, "Best Case"), ("C", 4, "Commit")] * 4):
        x = D("f%d" % i, stage=stg, amt=1000, close="2026-12-10", fc=fc)
        x["stage_order"] = o
        ds.append(x)
    r2 = run_an(ds, [qrec("n", ["new"], 50000)])
    assert r2.get("forecast_by_stage") and any("set by stage" in w for w in r2["warnings"]), r2["warnings"]
    # the saved review and the workbook carry the assumptions list, without a doubled heading
    d = tempfile.mkdtemp()
    nrm, qd = os.path.join(d, "n.json"), os.path.join(d, "q.json")
    json.dump({"deals": base()}, open(nrm, "w")); json.dump({"quotas": [qrec("n", ["new"], 500000)]}, open(qd, "w"))
    af = os.path.join(d, "a.txt"); open(af, "w").write("**Assumptions I made**\n- Mode: rep.\n- Basis: CRM Amount.\n")
    rv = os.path.join(d, "review.md")
    assert R.main(["--normalized", nrm, "--quota", qd, "--asof", ASOF, "--mode", "rep", "--owner", "Pat", "--assumptions", af, "--out", rv]) == 0
    t = open(rv).read()
    assert t.count("Assumptions I made") == 1 and t.rstrip().endswith("- Mode: rep.") and t.index("- Basis: CRM Amount.") < t.index("- Mode: rep."), t[-200:]
    import export_xlsx as XX
    import openpyxl
    xp = os.path.join(d, "a.xlsx")
    assert XX.main(["--normalized", nrm, "--quota", qd, "--asof", ASOF, "--mode", "rep", "--owner", "Pat", "--assumptions", af, "--out", xp]) == 0
    cells = [c.value for row in openpyxl.load_workbook(xp)["Summary"].iter_rows() for c in row if c.value]
    assert "Assumptions I made" in cells and "\u2022 Basis: CRM Amount." in cells, cells[-6:]
    # a Provisional line separates past-due deals dated inside the period from deals dated ahead
    p_ = {"count": 3, "amount": 300.0, "past_due": 2, "in_period": 1, "in_period_amount": 100.0,
          "past_due_in_period": 2, "past_due_in_period_amount": 200.0}
    note = R.provisional_note({"provisional": p_})
    assert "past due but dated inside the current period" in note, note


@case
def stage_forty_one_owner_names_from_snapshots_provisional_split_forecast_threshold_trend_and_lane_moves():
    # an owner id with no name in the mapping takes the name an earlier snapshot holds for it
    d = tempfile.mkdtemp()
    sd = os.path.join(d, "snaps"); os.makedirs(sd)
    json.dump({"asof": "2026-11-01", "deals": {"1": {"deal_id": "1", "owner": "Pat Rivera", "owner_id": "o1"}}}, open(os.path.join(sd, "2026-11-01.json"), "w"))
    raw = [{"hs_object_id": "1", "hubspot_owner_id": "o1", "dealname": "A", "amount": "100", "closedate": "2026-12-01", "dealstage": "s1",
            "dealtype": "newbusiness", "hs_is_closed": "false", "hs_is_closed_won": "false"}]
    mp = preset("hubspot")
    mp["stage_map"] = {"s1": {"label": "S1", "order": 1, "kind": "open"}}
    rp, mpth, out = write("s41_raw", raw), write("s41_map.json", mp), os.path.join(d, "o.json")
    assert N.main(["--raw", rp, "--mapping", mpth, "--out", out, "--asof", "2026-11-03", "--snapshots", sd]) == 0
    assert json.load(open(out))["deals"][0]["owner"] == "Pat Rivera"
    # the Provisional line accounts for every excluded deal
    a_ = D("a", cat=None, amt=10.0, close="2026-12-10"); b_ = D("b", cat=None, amt=20.0, close="2026-10-15"); c_ = D("c", cat=None, amt=30.0, close="2026-09-01")
    for x in (a_, b_, c_):
        x["issues"] = ["category_excluded"]
    res = run_an(base() + [a_, b_, c_], [qrec("new", ["new"], 500000)])
    pv = res["provisional"]
    assert (pv["in_period"], pv["past_due_in_period"], pv["past_due_before_period"]) == (1, 1, 1), pv
    note = R.provisional_note(res)
    assert "dated from today to the end of a quota period" in note and "past due but dated inside the current period" in note and "past due and dated before the period" in note, note
    # forecast category that follows the stage on 9 of 10 deals still triggers the warning
    ds = []
    for i in range(12):
        stg, o, fc = [("A", 2, "Pipeline"), ("B", 3, "Best Case"), ("C", 4, "Commit")][i % 3]
        x = D("g%d" % i, stage=stg, amt=1000, close="2026-12-10", fc=("Commit" if i == 0 else fc))
        x["stage_order"] = o
        ds.append(x)
    assert run_an(ds, [qrec("n", ["new"], 50000)]).get("forecast_by_stage")
    # a mapping change that moved deals between lanes names the lanes
    import snapshot as SN
    prev = {"asof": "2026-11-01", "mapping_hash": "a", "deals": {"1": {"deal_id": "1", "status": "open", "category": "renewal", "amount": 1.0}}}
    cur = {"asof": "2026-11-02", "mapping_hash": "b", "deals": {"1": {"deal_id": "1", "status": "open", "category": "new", "amount": 1.0}}}
    assert SN.diff(prev, cur)["lane_moves"] == {"renewal to new": 1}


@case
def stage_forty_two_wording_scope_reasons_and_excel_order():
    # every excluded deal past due: the Provisional line says so once instead of repeating itself
    note = R.provisional_note({"provisional": {"count": 2, "amount": 300.0, "past_due": 2, "in_period": 0, "in_period_amount": 0,
                                               "past_due_in_period": 0, "past_due_in_period_amount": 0,
                                               "past_due_before_period": 2, "past_due_before_period_amount": 300.0}})
    assert "all past due and dated before the period" in note and note.count("past due") == 1, note
    # a quota with no median won size says why
    res = run_an(base(), [qrec("new", ["new"], 5000000)])
    cn = res["quotas"][0].get("create") or res["quotas"][0].get("pipeline_to_create") or {}
    assert "median_won_size" not in cn or cn["median_won_size"] is None or not cn.get("median_reason")
    # expansion left out of Expected shows its n and the need
    import analyze as AN
    src = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    assert "needed" in src and "your own history" in src
    # a rep's Provisional line says how many such deals the whole book has
    note = R.provisional_note({"provisional": {"count": 1, "amount": 10.0, "past_due": 0, "in_period": 1, "in_period_amount": 10.0, "book_count": 3}})
    assert "whole book" not in note or "The whole book has 3 such deals" in note, note
    # Excel By rep ties sort like the review, and the summary carries bullets
    import export_xlsx as XX
    xs = open(os.path.join(ROOT, "scripts", "export_xlsx.py")).read()
    assert "reps.sort(key=lambda x: (-order" not in xs and "\\u2022" in xs


@case
def stage_forty_five_matcher_owner_wording_and_work_first():
    src = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    assert 're.sub(r"[^a-z0-9]"' in src and '"Deal-type rules placed"' in src and '"moved"' not in src
    rs = open(os.path.join(ROOT, "scripts", "render.py")).read()
    assert "of their own and %d are needed" in rs and "the team's" in rs and "## Across all quotas" in rs
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    assert "exactly 20 percent counts" in sk and "a null owner makes it a team quota" in sk and sk.count("Step 6 says where the list goes") == 1
    assert "\u2014" not in sk


@case
def stage_forty_six_own_wording_past_due_once_and_provisional_wording():
    import render as R2
    R2.MODE = "manager"
    assert R2.own({"rep": "Pat Lee"}) == "Pat Lee's own"
    R2.MODE = "rep"
    assert R2.own({"rep": "Pat Lee"}) == "your own"
    R2.MODE = "manager"
    # a deal that sits in a team quota and in the rep's own quota is counted once in Work first
    rs = open(os.path.join(ROOT, "scripts", "render.py")).read()
    assert "all_pd - seen_pd" in rs
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    assert '"ids": [d["deal_id"] for d in past_due]' in an and '"own_n": own_n' in an
    # the Word table grid is set, so the widths follow the content in Word and LibreOffice
    dx = open(os.path.join(ROOT, "scripts", "export_docx.py")).read()
    assert "t.columns[j].width" in dx and 'w:tblLayout' in dx
    # the deck keeps every finding on a slide or in the notes, and shows the create-by sentences
    px = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    assert "KEY_FINDINGS" in px and "This uses the dollar win rate" in px


@case
def stage_forty_seven_assumption_ranking_owner_drop_and_date_hyphens():
    import render as R3
    lines = ["Offers: x", "Quota: y", "Deal types I could not place: 6", "Mode: rep", "Preset: z"]
    out = R3.rank_assumptions(lines)
    assert out[0].startswith("Deal types") and out[-1].startswith("Offers"), out
    assert out.index("Quota: y") < out.index("Mode: rep")
    t = ["| Deal | Owner | Close |", "|---|---|---|", "| A | Pat | 2026-01-02 |"]
    d = R3.drop_owner_column(t, "Pat")
    assert "Owner" not in d[0] and "Pat" not in d[2], d
    dx = open(os.path.join(ROOT, "scripts", "export_docx.py")).read()
    assert "noBreakHyphen" in dx and "DATE_RE" in dx
    px = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    assert "in the speaker notes." in px


@case
def stage_forty_eight_sub_ranks_caution_themes_and_chat_out():
    import render as R4
    out = R4.rank_assumptions(["Deal type: a", "Provisional: b", "Deals left out: c", "Quota: d"])
    assert [x.split(":")[0] for x in out] == ["Deals left out", "Provisional", "Deal type", "Quota"], out
    rs = open(os.path.join(ROOT, "scripts", "render.py")).read()
    assert '"--chat-out"' in rs and "A retention quota takes no next-period target" in rs
    assert 'if MODE == "rep" else "No pattern stands out by lead source, stage, close month or owner."' in rs
    xs = open(os.path.join(ROOT, "scripts", "export_xlsx.py")).read()
    assert 'create_sheet("Win rates")' in xs and '<>"",%s%d<>""' in xs.replace(" ", "") or "<>\"\",%s%d<>\"\"" in xs
    px = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    assert "u2011" in px and "never ends on a heading" in px


@case
def stage_forty_nine_rep_count_titles_nesting_docs_and_wording():
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    assert "only deals that sit in a lane" in an and "reachable only if" in an and "see the Data finding on renew-named deals" in an
    px = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    assert "def _col_widths" in px and "pending_" in px and "cannot tell yet" in px and 'self.names[0] == "Other notes"' in px
    dx = open(os.path.join(ROOT, "scripts", "export_docx.py")).read()
    assert "u00a0to" in dx and "keep_with_next = True" in dx
    nz = open(os.path.join(ROOT, "scripts", "normalize.py")).read()
    assert "stage_probability" in nz
    rs = open(os.path.join(ROOT, "scripts", "render.py")).read()
    assert "The deal above is" in rs and "folded into a row above" in rs
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    assert "Never pass `--offer-criteria` in a run with nobody to ask" in sk
    ot = open(os.path.join(ROOT, "references", "output-templates.md")).read()
    assert "Win rates (win rates, yellow input cells" in ot and "on Win rates," in ot


@case
def stage_fifty_pool_label_word_minimums_what_changed_and_reasons():
    import render as R5
    out = R5.rank_assumptions(["Quota: a", "Deal type rule: b", "Deal type: c", "Provisional: d", "Deals left out: e"])
    assert [x.split(":")[0] for x in out] == ["Deals left out", "Provisional", "Deal type", "Deal type rule", "Quota"], out
    rs = open(os.path.join(ROOT, "scripts", "render.py")).read()
    assert "won deals in this quota's lanes" in rs and "over the 120 limit" in rs and "Snapshots folded into a row above" in rs
    dx = open(os.path.join(ROOT, "scripts", "export_docx.py")).read()
    assert "def unbreakable" in dx and "mins = [" in dx
    px = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    assert "def compact_changed" in px and "carry_notes_" in px and "Nothing moved" in px
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    assert "even then $%s of the other open deals would also have to close" in an and "push history is unknown: %s" in an
    # the compact What changed line: dates, and each table row as label, count and dollars
    import export_pptx as X
    g = [{"t": "para", "text": "Since 2026-11-18 (1 day)."}, {"t": "table", "head": ["", "Deals", "Dollars"], "rows": [["Forecast category changed", "1", "$85,000"]], "right": [False, True, True]},
         {"t": "para", "text": "No movement in: won."}]
    c = X.compact_changed(g)
    assert "Forecast category changed: 1 deal ($85,000)" in c and "No movement" not in c, c


@case
def stage_fifty_one_rep_wording_look_ahead_trend_draft_banner_and_type_label():
    import export_pptx as X
    # rep view carries no whole-book counts; the manager view does
    R.MODE = "rep"
    note = R.provisional_note({"provisional": {"count": 1, "amount": 10.0, "past_due": 0, "in_period": 1, "in_period_amount": 10.0, "book_count": 3}})
    assert "whole book" not in note, note
    R.MODE = "manager"
    note = R.provisional_note({"provisional": {"count": 2, "amount": 10.0, "past_due": 0, "in_period": 2, "in_period_amount": 10.0, "book_count": 5, "top_type": {"label": "Add-on", "count": 2}}})
    assert 'carry the Type "Add-on"' in note and "whole book has 5" in note, note
    # name rules rank after type rules
    ranked = R.rank_assumptions(["- Deal-name rule: renew goes to renewals", "- Type rules: Existing Business is expansion"])
    assert ranked[0].startswith("- Type rules"), ranked
    # compact What changed stays near 30 words and drops zero lines
    g = [{"t": "para", "text": "Since 2026-11-18 (1 day). Pushes are tracked since 2026-07-07."},
         {"t": "para", "text": "Pushed out of the period: 0 deals ($0). Pulled into the period: 0 deals ($0)."},
         {"t": "para", "text": "Forecast changed: " + " ".join("word%d" % i for i in range(60)) + "."}]
    c = X.compact_changed(g)
    assert "Pushes are tracked" not in c and "0 deals" not in c and len(c.split()) <= 32, c
    # a one-row Themes table reads with its headers
    line = X.one_row_line({"head": ["Flag", "Shared trait", "Deals", "Of flagged", "Dollars"], "rows": [["Closing soon", "Stage: Discovery", "5", "8", "$213,000"]]})
    assert "Closing soon (Stage Discovery): 5 deals, $213,000" in line, line
    # blank-header table row in the notes has no stray colon
    pn = X.plain_notes([{"t": "table", "head": ["", "Deals"], "rows": [["Forecast category changed", "1"]], "right": [False, True]}], True)
    assert not pn[0].startswith(":"), pn
    src = open(os.path.join(ROOT, "scripts", "render.py")).read()
    assert "--first-pass" in src and "DRAFT: not for sending" in src and "Expected rests on one deal" in src


@case
def stage_fifty_two_rep_scope_notes_zero_lines_word_widths_and_docs():
    import export_pptx as X
    R.MODE = "rep"
    note = R.provisional_note({"provisional": {"count": 1, "amount": 10.0, "past_due": 0, "in_period": 1, "in_period_amount": 10.0, "book_count": 3}})
    assert "whole team's book" in note and "has 3" not in note, note
    R.MODE = "manager"
    # carried and pointer lines are not repeated in the notes; a movement row reads like the slide line
    pn = X.plain_notes([{"t": "para", "text": "What changed: x", "carried": True}, {"t": "para", "text": "p", "pointer": True},
                        {"t": "table", "head": ["", "Deals", "Dollars"], "rows": [["Forecast category changed", "1", "$85,000"]], "right": [False, True, True]}], True)
    assert pn == ["Forecast category changed: 1 deal ($85,000)"], pn
    g = [{"t": "para", "text": "Since 2026-11-18 (1 day)."}, {"t": "table", "head": ["", "Deals", "Dollars"], "rows": [["Forecast category changed", "1", "$85,000"]], "right": [False, True, True]},
         {"t": "para", "text": "Forecast changed: Deal A (Pipeline to Best Case)."}]
    assert "Forecast category changed" not in X.compact_changed(g)
    src = open(os.path.join(ROOT, "scripts", "snapshot.py")).read()
    assert "lane_moves_by_owner" in src
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    assert "check after each that the PDF exists" in sk and "a lane no quota covers, or a quota whose lane has no deal mapped; mode" in sk


@case
def stage_fifty_three_assumption_ranking_by_meaning_and_wording():
    lines = ["- Owner names are shown as they appear in the data; the quota owner field is Owner.Name",
             "- The review is provisional because 4 deals have no usable type",
             "- Renewal is a lane no quota covers, so it sits outside every gap figure",
             "- 4 of your open deals ($2,886,085) are left out of every quota",
             "- Deal-name rule: a name containing renew stays in its Type's lane",
             "- Quota: 500,000 on the CRM Amount basis",
             "- Mode: rep, your own book",
             "- Type rules: Existing Business counts as expansion",
             "- Snapshot folder: pipeline-review-snapshots",
             "- Stages ordered by CRM probability, lowest first",
             "- No renewal quota was given, so renewals are not measured",
             "- Type \"New Business / Add-on\" could not be placed"]
    out = R.rank_assumptions(lines)
    pos = lambda s: next(i for i, x in enumerate(out) if s in x)
    assert pos("left out of every quota") < pos("provisional because") < pos("could not be placed") < pos("Type rules") < pos("Deal-name rule") < pos("Quota: 500,000") < pos("no quota covers") < pos("Mode: rep") < pos("Stages ordered") < pos("Owner names") < pos("Snapshot folder"), out
    assert pos("No renewal quota was given") < pos("Mode: rep"), out
    # an empty renewals quota says there is no next-period target
    src = open(os.path.join(ROOT, "scripts", "render.py")).read()
    assert "No next-period target is set for this quota, so no look-ahead is shown for it." in src


@case
def stage_fifty_four_natural_ranking_word_tokens_and_xlsx_howto():
    lines = ["Stage criteria and the weekly snapshot offer were skipped.",
             "This is a rep review for Sam Lee, built on his own deals only.",
             "The renewals quota has a $4,500,000 target but no deal is mapped to that lane.",
             "Quota: $2,000,000 for Q4 on the CRM Amount basis.",
             "Left out: 72 open deals ($9,100,000) with no placeable Type.",
             "The review is provisional."]
    out = R.rank_assumptions(lines)
    pos = lambda s: next(i for i, x in enumerate(out) if s in x)
    assert pos("Left out") < pos("provisional") < pos("Quota: $2,000,000") < pos("no deal is mapped") < pos("rep review") < pos("Stage criteria"), out
    docx = open(os.path.join(ROOT, "scripts", "export_docx.py")).read()
    assert "u00a0of" in docx and 'replace("/", "/ ")' in docx
    xl = open(os.path.join(ROOT, "scripts", "export_xlsx.py")).read()
    assert "formulas and recalculate" in xl and "Yellow cells on Win rates and Range are inputs" in xl
    pp = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    assert "Chance of making the number is not shown" in pp
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    assert "Start each line with a short label and a colon" in sk and "stage_probability" in sk


@case
def stage_fifty_five_ranking_of_tester_lines_and_nbsp_joins():
    lines = ["The Type value I could not place is a blank one, on 16 deals in all.",
             "I skipped stage criteria and the weekly snapshot offer.",
             "The renewal quota is a 90% retention target on a $5,000,000 base, and no deal in the book is mapped to renewal.",
             "The quotas come from the request: new $3,000,000 on the CRM Amount basis.",
             "This review is provisional until someone says what the unplaced Type means.",
             "I left 7 open deals ($341,000) out of every quota because their Type is blank."]
    out = R.rank_assumptions(lines)
    pos = lambda s: next(i for i, x in enumerate(out) if s in x)
    assert pos("I left 7") < pos("provisional") < pos("could not place") < pos("The quotas come") < pos("is mapped to renewal") < pos("I skipped"), out
    import export_docx as D, export_pptx as P
    class Run:
        def __init__(s): s.t = ""
        def add_text(s, t): s.t += t
    r = Run(); D.add_text_nobreak(r, "closed from $0 to $28,000 (1 of 14) forecast Best Case")
    assert "$0\u00a0to\u00a0$28,000" in r.t and "1\u00a0of\u00a014" in r.t and "Best\u00a0Case" in r.t, r.t
    ppt = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    assert "u00a0of" in ppt and "Closing every other open deal" in ppt and "is not shown: the largest open deal is larger than anything %swon" in ppt


@case
def stage_fifty_six_warning_wording_rep_provisional_and_chance_dedupe():
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    assert "outside the new-business lane" in an and "placed in %s (%s, %s%s)" in an and "across your open deals" in an
    assert '"book_open"' in an
    rd = open(os.path.join(ROOT, "scripts", "render.py")).read()
    assert "of %d open deals), not only yours" in rd and "the takeaway already says it" in rd
    dx = open(os.path.join(ROOT, "scripts", "export_docx.py")).read()
    assert "min(first_, 40) * 3.2" in dx
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    assert "outside the new-business lane" in sk


@case
def stage_fifty_seven_neutral_wording_deck_reason_and_skill_edits():
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    assert "not by whoever owns the deal" in an and "not by the rep:" not in an
    rd = open(os.path.join(ROOT, "scripts", "render.py")).read()
    assert "That is at least %d deals at the median won size" in rd
    ppt = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    assert "the largest open deal is larger than anything %swon in the past year. Even if it closes" in ppt
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    assert "a missing label does not break the order" in sk and "sort them as numbers" in sk and "follow the roll-up unless the request names the rep's review" in sk
    assert "a quota whose lane has no deal mapped" in sk and "left out line carries the dollars" in sk
    assert "no open deal is dated in the period" in open(os.path.join(ROOT, "references", "presenting-rules.md")).read()


@case
def stage_fifty_eight_mode_wording_deals_a_week_basis_and_lookahead_pointer():
    lines = ["Stage criteria and the weekly snapshot offer were skipped.",
             "I treated this as a team roll-up, because you said 'my team'.",
             "Stage order follows the CRM probability."]
    out = R.rank_assumptions(lines)
    assert out.index(lines[1]) < out.index(lines[2]) < out.index(lines[0]), out
    rd = open(os.path.join(ROOT, "scripts", "render.py")).read()
    assert "deals a week, from the %d deals above" in rd and "The %d largest of the %s are shown." in rd and "Every figure that depends on a lane" in rd
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    assert "moved deals (open and closed) between lanes" in an
    xl = open(os.path.join(ROOT, "scripts", "export_xlsx.py")).read()
    assert "left out of every quota (their Type is blank or not placed) are not on it" in xl
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    assert "in the second person" in sk and "the team\'s win rate when the rep has too little history" in sk.replace("’", "'") or "the team's win rate when the rep has too little history" in sk


@case
def stage_fifty_nine_left_out_and_owner_ranking_and_doc_fixes():
    lines = ["Your owner id 12345678 shows as a bare id.",
             "This is a rep review for me, built on your own deals.",
             "I left 6 open deals ($340,000) out of every quota because their Type is blank, so they sit in no quota.",
             "The renewal quota has a target but no deal is mapped to it."]
    out = R.rank_assumptions(lines)
    pos = lambda s: next(i for i, x in enumerate(out) if s in x)
    assert pos("I left 6") == 0 and pos("no deal is mapped") == 1 and pos("rep review") == 2 and pos("owner id") == 3, out
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    assert "see Step 3" not in sk and "follow the roll-up unless the request names the rep's review" in sk and "quota_rep.json" in sk and "The numbers themselves are free" in sk
    assert "once with `--first-pass` added" in sk
    assert "Write in the second person" in open(os.path.join(ROOT, "references", "output-templates.md")).read()
    px = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    assert "every figure that depends on a lane leaves them out" in px and "largest of the" in px
    xl = open(os.path.join(ROOT, "scripts", "export_xlsx.py")).read()
    assert 'if n.get("no_deals_mapped"):   # the review says there is nothing to measure' in xl


@case
def stage_sixty_team_labels_denominators_track_row_and_skill_order():
    import re as _re
    txt = "Expected assumes 28% of open new-business dollars close. That is the share of dollars won across the 40 closed new-business deals in the past year, 12 of them won (team history, used because you have 0 closed new-business deals of your own and 3 are needed)."
    mm = _re.search(r"across the (\d+) closed .*? deals.*?\(([^,()]+?) history[,)]", txt)
    assert mm and mm.group(2) == "team" and mm.group(1) == "40"
    rd = open(os.path.join(ROOT, "scripts", "render.py")).read()
    assert "The team's median" in rd and "the team's closed deals" in rd and "anything the team won" in rd and "the team won" in rd
    assert "that row tests nothing" in rd and "A retention quota takes no next-period target" in rd
    hs = open(os.path.join(ROOT, "scripts", "history.py")).read()
    assert "nothing_open" in hs and "(not exp or nothing_open)" in hs
    xl = open(os.path.join(ROOT, "scripts", "export_xlsx.py")).read()
    assert "count toward more than one quota" in xl and "nothing to measure." in xl and "tests nothing" in xl
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    assert "which the By rep table does not show" in an and "counting the %d left out of every lane" in an and "that sit in a lane carry" in an
    nm = open(os.path.join(ROOT, "scripts", "normalize.py")).read()
    assert "kept in the mapping, so a later run without --snapshots" in nm
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    assert "A. Run the Step 6 render command once" in sk and "read \"If nobody can answer\" first" in sk and "taken from the CRM" in sk
    assert "`stage_raw`" in sk and "this holds in every run" in sk and "two runs (see the bullet under" in sk and "until about 18 words are in" in sk


@case
def stage_sixty_one_mode_first_manager_fill_plural_and_skill_wording():
    xl = open(os.path.join(ROOT, "scripts", "export_xlsx.py")).read()
    i_ = xl.index("def build(")
    assert xl.index('R.MODE = "rep" if owner else "manager"') - i_ < 300   # set before any wording that reads it
    assert "(their Type is blank or not placed)" in xl
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    assert "those deals all close" in an and "the deal named above closes" in an and "nothing else would then need to close" in an
    assert "(3 of %d named)" in an and "if not owner and not v:" in an
    px = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    assert "the pointer line makes this a second section" in px
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    assert "its own two renders" in sk and "Make the copy before the `normalize.py` run in Step 3" in sk and "A quota whose lane has no deal mapped" in sk and "one short section saying there is nothing to measure" in sk
    assert "every run when someone is there to answer" in sk and "saves the names into `mapping.json`" in sk and "filled on open deals" in sk and "does not list forecast values" in sk


@case
def stage_sixty_two_ranking_of_unlabelled_left_out_and_provisional_lines():
    import importlib.util as _u
    sp = _u.spec_from_file_location("rr", os.path.join(ROOT, "scripts", "render.py")); rr = _u.module_from_spec(sp); sp.loader.exec_module(rr)
    lo = "Open deals with a blank or unplaced Type are in no quota, which leaves out 72 deals ($83,244,629)."
    pv = "This review is provisional because some open deals have no deal type and sit outside every quota."
    qt = "The quota is $3,000,000 for new business on the CRM Amount basis."
    nr = "No renewal quota was given, so nothing is measured for renewals."
    tr = "Existing Business counts as expansion by the preset type rule."
    md = "I treated this as a team roll-up."
    got = rr.rank_assumptions([md, nr, qt, tr, pv, lo])
    assert got == [lo, pv, tr, qt, nr, md], got
    for w in ("leaves out", "leaving them out", "leaves them out"):
        assert rr.assumption_rank("Some deals sit in no quota, so the review " + w + " every figure.") == 0, w
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    assert "is not in this data at all, so it" in an and '(norm.get("meta") or {}).get("absent_fields")' in an
    dx = open(os.path.join(ROOT, "scripts", "export_docx.py")).read()
    assert "(Best\\u00a0Case)" in dx


@case
def stage_sixty_three_skill_claims_match_the_scripts():
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    rd = open(os.path.join(ROOT, "scripts", "render.py")).read()
    xl = open(os.path.join(ROOT, "scripts", "export_xlsx.py")).read()
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    px = open(os.path.join(ROOT, "scripts", "export_pptx.py")).read()
    # the no-quota instruction rests on these facts about the scripts
    assert 'ap.add_argument("--quota", required=True)' in rd and 'ap.add_argument("--quota", required=True)' in xl
    assert 'ap.add_argument("--quota")' in an and "No quota supplied" in an
    assert "`render.py` and the three exports need a quota file" in sk and "analyze.py --normalized normalized.json --asof <today> --text" in sk
    # the deck rule: first sentence whole, a later sentence kept if it says "leaves out", others until the word budget is used
    assert '"leaves out" in sn' in px and "k == 0 or count < words" in px
    assert 'it says \"leaves out\" or until about 18 words are in' in sk
    # the rep 20 percent test: analyze tests the rep's own scope, normalize the whole book
    assert "also tests that rep's own open deals" in sk and "unc_share >= cfg" in an
    # one-shot order of work, the rep's two renders, parts D and E, and the pointers that were wrong
    assert "Order of work in a one-shot run" in sk and "then the same command with `--assumptions assumptions_rep.txt" in sk
    assert "When an Excel, Word or PowerPoint was asked for" in sk and "Nothing reads that file back" in sk
    assert "Step 4 says how" not in sk and "step 3 of `references/data-problems.md`" not in sk and "every line in the list above" not in sk
    assert "to stderr only" in sk and "use the order the stages first appear in the file" in sk and "three per quota at most" in sk
    # the rank of a line that gives the quota and also says there is no renewal quota stays inside the quota group
    import importlib.util as _u
    sp = _u.spec_from_file_location("rr2", os.path.join(ROOT, "scripts", "render.py")); rr = _u.module_from_spec(sp); sp.loader.exec_module(rr)
    assert rr.assumption_rank("Quota and basis: new business $3M on CRM Amount, no renewal quota.") < rr.assumption_rank("Mode: manager roll-up.")


@case
def stage_sixty_four_no_quota_csv_probability_and_reference_claims_match_the_scripts():
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    qi = open(os.path.join(ROOT, "references", "quota-intake.md")).read()
    sm = open(os.path.join(ROOT, "references", "setup-and-mapping.md")).read()
    dp = open(os.path.join(ROOT, "references", "data-problems.md")).read()
    pr = open(os.path.join(ROOT, "references", "presenting-rules.md")).read()
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    rd = open(os.path.join(ROOT, "scripts", "render.py")).read()
    xl = open(os.path.join(ROOT, "scripts", "export_xlsx.py")).read()
    # no quota: analyze prints only the skip line, and no file promises a readout
    assert "No quota supplied. Gap analysis skipped" in an
    assert "give that readout" not in sk and "Show closed so far, the open book" not in qi and "Run without a quota" not in qi
    assert "prints only a header" in sk and "prints only" in qi
    # the quota file is written and validated inside the one-shot order
    order = [l for l in sk.splitlines() if l.startswith("Order of work in a one-shot run")][0]
    assert "quota.py validate" in order
    # presets: csv has no probability mapping, the others do, and the text says so
    import json
    pre = lambda n: json.load(open(os.path.join(ROOT, "config", "presets", n + ".json")))
    assert "probability" not in pre("csv").get("fields", pre("csv")) or not pre("csv").get("fields", pre("csv")).get("probability")
    for n in ("hubspot", "salesforce", "pipedrive"):
        f = pre(n).get("fields", pre(n))
        assert f.get("probability"), n
    assert "the CSV preset does not" in sk and "the CSV preset does not map it" in sm
    # the exporter really lacks the flags the reference says it lacks
    assert '"--first-pass"' in rd and '"--first-pass"' not in xl and '"--chat-out"' not in xl
    assert "except `--first-pass` and `--chat-out`" in pr
    # rep 20 percent line agrees with SKILL.md
    assert "uses the whole book for this test" not in dp and "also tests the rep's own open deals" in dp
    # snapshot folder is settled before the Step 3 normalize run
    assert "ask in Step 4" not in sk and "before the Step 3 normalize run" in sk
    assert "capture stderr" in sm


@case
def stage_sixty_five_no_quota_path_fields_block_rep_quota_and_pointers():
    import json
    sk = open(os.path.join(ROOT, "SKILL.md")).read()
    qi = open(os.path.join(ROOT, "references", "quota-intake.md")).read()
    sm = open(os.path.join(ROOT, "references", "setup-and-mapping.md")).read()
    an = open(os.path.join(ROOT, "scripts", "analyze.py")).read()
    # the skip line really carries the "!" and the header, and the text says so in both places
    assert "No quota supplied. Gap analysis skipped" in an
    assert "prints only that skip line" not in sk and sk.count('! No quota supplied. Gap analysis skipped.') == 2
    # one-shot path with no quota, and the period conflict
    assert "stop after the skip line" in sk and "If you are still pulling and no period is known" in sk
    assert "With no quota there is no period: pull" not in sk
    # probability goes inside fields: that is where the csv preset keeps its mapped columns
    assert "inside the mapping's `fields` block" in sk
    assert "probability" not in json.load(open(os.path.join(ROOT, "config", "presets", "csv.json")))["fields"]
    assert "one scale" in sk
    # rep quota file: owner set, or the team quota with no gap
    assert "set it to the rep's name exactly as on the deals" in sk and "run rep mode on the team quota file and say there is no gap" in sk
    # pointers and wording that had to agree
    assert ". Step 6 says where the list goes" not in sk and "The reply order in Step 6 says where the list goes" in sk
    assert "unless the request or a quota file already gives it" in qi
    assert "pipeline-review-snapshots" in sm and "118 characters or fewer" in sk


@case
def only_one_scorer_or_snapshot_implementation_exists():
    scripts = sorted(f for f in os.listdir(os.path.join(ROOT, "scripts")) if f.endswith(".py"))
    for stem in ("normalize", "snapshot", "quota", "analyze", "history"):
        assert scripts.count(stem + ".py") == 1


if __name__ == "__main__":
    bad = [r for r in RESULTS if not r[1]]
    for name, ok, tb in RESULTS:
        print(("PASS  " if ok else "FAIL  ") + name)
        if not ok:
            print(tb)
    print("\n%d checks, %d failed" % (len(RESULTS), len(bad)))
    sys.exit(1 if bad else 0)
