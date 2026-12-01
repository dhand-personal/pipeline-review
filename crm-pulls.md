# CRM pulls: what was verified live

Verified against a Salesforce development org (720 opportunities) and a HubSpot development account (16 deals), read-only. Pipedrive has not been tested. Field names and picklist values in any real account will differ, so confirm with `normalize.py --discover` before trusting a mapping.

## Salesforce

- **Reaching the query endpoint.** Use the connector's discover, then describe, to find a recipe whose step reads through the standard SOQL query endpoint, and copy the path and API version from that result. Discovery for opportunities may not surface one. In a blind test the only recipe that named the endpoint was unrelated, and the path that worked was `GET /services/data/v67.0/query` through the read-only dispatch with the SOQL as the `q` parameter. Check the version against what the org returns before relying on it. Then run the query with the read-only GET.
- **Response shape.** The connector wraps results as `{status_code, body: {totalSize, done, records}, url}`. The loader unwraps this. If `done` is false, follow `nextRecordsUrl` and save each page.
- **Large results.** A 720-row result (about 530,000 characters) was too large for the conversation and was saved to disk by the tool, so the data reached the scripts untouched. Use that file as the raw input.
- **Opportunity query that worked:**
  `SELECT Id, Name, Owner.Name, StageName, Amount, CloseDate, CreatedDate, IsClosed, IsWon, Type, ForecastCategoryName, LastActivityDate, NextStep, LastStageChangeDate, LeadSource, Account.Name, Probability FROM Opportunity ORDER BY CloseDate ASC`
  Add `CurrencyIsoCode` only in a multi-currency org. That field was not tested.
- **Stage map query:** `SELECT MasterLabel, ApiName, SortOrder, IsClosed, IsWon FROM OpportunityStage ORDER BY SortOrder`. Use `MasterLabel` as the label, `SortOrder` as the order, and `IsClosed` and `IsWon` for the kind.
- **Control totals query:** `SELECT IsClosed, COUNT(Id) n, SUM(Amount) amt FROM Opportunity GROUP BY IsClosed`
- **Finer controls, for results that had to be re-typed:** `SELECT StageName, COUNT(Id) n, SUM(Amount) amt FROM Opportunity WHERE IsClosed = false GROUP BY StageName` becomes `open_by_stage`, keyed by the raw stage value, and `SELECT CALENDAR_YEAR(CloseDate) y, CALENDAR_MONTH(CloseDate) m, COUNT(Id) n, SUM(Amount) amt FROM Opportunity WHERE IsClosed = false GROUP BY CALENDAR_YEAR(CloseDate), CALENDAR_MONTH(CloseDate)` becomes `open_by_close_month`, keyed `YYYY-MM`. Each entry is `{"count": N, "amount": X}`. These have not been run against a live org.
- **Forecast category fills itself.** `ForecastCategoryName` was filled on every open opportunity because Salesforce derives it from the stage. Full population says nothing about whether the team maintains it. Look at the spread of values before relying on it for floor and upside.
- **Type picklist.** The default Type values did not include Renewal. Ask which values mean new, expansion, and renewal. Do not guess.
- **`LastStageChangeDate`** was populated on 1 of 196 open opportunities, so stage age needs snapshots.

## HubSpot

- **Stages.** Deal stage values are internal ids. Get ids, labels, and display order from the options of the `dealstage` property (`get_properties`), which worked in testing, and map every id. Pipelines can differ, so check for more than one. The `manage_*` tools write to the account. Do not call them, even to look something up. A blind test did, by mistake, and the call failed harmlessly.
- **`tool_guidance`.** It needs a non-empty `toolNames` list. Without one it errors, and the SQL tool still works.
- **Pull.** Search deals with an explicit property list, up to 200 per page, and page with the returned offset. Check the returned `total` against the number of rows collected.
- **Results arrive inline.** To get them into a file the data must be re-typed, and that is where errors enter. In the first live run one date was mistyped in a 16-record file, and it was caught only by re-reading the file against the tool output. Totals of count and amount would not have caught it. Pass the `open_by_stage` and `open_by_close_month` controls as well, which catch a wrong stage or date, and prefer small pages. Re-check the owner field by eye.
- **Control totals.** Call the tool guidance for the SQL query tool first, then run:
  `SELECT hs_is_closed, COUNT(*), SUM(amount_in_home_currency) FROM DEAL GROUP BY hs_is_closed`
  Use the home-currency amount on both sides, since the normalizer prefers it. For the finer controls, group the same open-deal query by `dealstage`, and by close month if the query tool supports it. Neither has been run against a live account; if the tool cannot group by month, use stage only.
- **Properties used:** `hs_object_id, dealname, dealstage, pipeline, dealtype, amount, amount_in_home_currency, deal_currency_code, closedate, createdate, hubspot_owner_id, hs_is_closed, hs_is_closed_won, hs_manual_forecast_category, notes_last_updated, notes_last_contacted, notes_next_activity_date, hs_next_step, hs_v2_date_entered_current_stage, hs_deal_stage_probability, closed_lost_reason`.
- **Deal Type** internal values were `newbusiness` and `existingbusiness`, and most deals had none.
- **Control file shape.** One object holds all controls: `{"open": {"count": 7, "amount": 486000}, "closed": {"count": 9, "amount": 611000}, "open_by_stage": {"<stage id>": {"count": 2, "amount": 100000}}, "open_by_close_month": {"2026-12": {"count": 1, "amount": 100000}}}`. Pass it as a file or inline JSON to `--control`. Month grouping with `DATE_TRUNC(closedate,'MONTH')` worked in the HubSpot SQL tool.
- **Forecast category** (`hs_manual_forecast_category`) returned uppercase values and was populated on 1 of 7 open deals.
- **Owner.** `hubspot_owner_id` is an id. Resolve names with the owner lookup and record them as `owner_names` in the mapping.
- **Amounts** arrive as strings. The normalizer parses them. Blank stays blank.

## A pasted or attached export (any CRM)

A JSON or CSV export is read like a connector response: save it exactly as given, copy the matching preset, run `normalize.py --discover`, and map every stage value and deal type before the first run. For HubSpot, a list of records with an id and a properties object (or the same fields flattened) works with the HubSpot preset. A pasted file has no stage-order query, so use the order rule under "If nobody can answer" in SKILL.md. Control totals are the file's own row count and amount total, computed with a small script and not from the skill's output.
