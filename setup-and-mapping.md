# Setup, pulls and snapshots

Detail for Steps 1, 3 and 4 of SKILL.md. Read the part you are on.

## Step 1: Connect and map (first run only)
1. Identify the source. Do not assume a CRM. Check which CRM connectors are available and ask which the user wants. If none is connected, or the user does not use one, a pasted or attached forecast or export (CSV or Excel) is a valid source: use the CSV preset and map its columns with the user.
2. Copy the matching preset from `config/presets/` to `mapping.json`. The presets are starting points to verify against the real account, not facts about it. Pipedrive in particular is untested against a live account.
3. Run `scripts/normalize.py --discover --raw <pull> --mapping mapping.json` on a first pull to list the distinct stage values, deal types, and pipelines (`--discover` needs `--mapping`), then fill in `stage_map` and `category_rules` with the user. Each `stage_map` entry is keyed by the raw stage value: `"<raw value>": {"label": "Proposal", "order": 4, "kind": "open"}`, where kind is `open`, `won`, or `lost`. Stage IDs are often opaque, so map every one. When a pasted HubSpot pull carries only stage ids, do not guess the order from the ids: ask the user for the stage names and order, read `get_properties` for the deal stage if a HubSpot connector is available, or take the labels from the newest saved snapshot only (older snapshots can map one id to several labels) and say you did. When the source gives no stage order at all (a file or a paste), fall back to the CRM's own stage probability, lowest to highest, say in one line that you did and that it is the CRM's order, and ask the user to correct it only if it looks wrong. Where two stages share a probability, ask which comes first; when nobody can be asked, keep the order the stages first appear in the pull and say so in one line.
4. Ask which forecast field the team actually maintains. A field can exist and be empty. Check how often it is populated before relying on it. Confirm the probability field is mapped too (`probability` in the HubSpot, Salesforce and Pipedrive presets; the CSV preset does not map it, so add it to the mapping when the file has a Probability column); the CRM-weighted row needs it, and a sheet without one simply has no such row.
5. Save the finished mapping locally and reuse it. Re-ask only if the normalizer reports a mapped field missing.

Categories are `new`, `expansion`, `renewal`. Every deal must land in exactly one. A deal that matches no rule is reported as unmapped, never guessed.

Renewal and expansion are different things and are never combined. A CRM type such as "Existing Business" often covers both. When deals are named Renewal but carry that type, and someone can answer, put a rule first that reads the deal name column (`{"field": "dealname", "contains": ["renew"], "category": "renewal"}` for HubSpot, `Name` for Salesforce, the sheet's own header for a sheet) ahead of the type rules, or fix the type. The review warns when a deal with "renew" in its name sits in new or expansion.

Deal types, ids and status:

- **Type values.** In any CRM or sheet, ask what each Type value means before filling `category_rules`, especially mixed labels such as "New Business / Add-on" or "Existing" (expansion or renewal?). A wrong guess moves dollars between quotas, so never choose for the user. With nobody to ask, preset rules stand and are listed as assumptions, and values no rule places are left out with `--exclude-unmapped`; the path is in `data-problems.md`.
- **No ID column in a sheet.** Deal names become ids and the normalizer says so. Leave `deal_id` mapped to the preset's column name even though the sheet lacks it (the mapping check requires the line); the normalizer then falls back to the name column and numbers repeated names.
- **Duplicate ids.** A snapshot keeps one record per id, so a true duplicate is counted once in History and may differ from today's figures.
- **No status column in a sheet.** Remove `status_rule` from the CSV preset and give every stage a `kind` (open, won, lost) in `stage_map`. `normalize.py` then reads status from the stage and says so.

## Step 3: Pull and normalize
Read `references/crm-pulls.md` first. It has the verified pull recipes, control queries, and the pitfalls seen so far.

1. Pull the full open book, closed business inside the quota period, and closed deals for the trailing 12 months. One query that returns every opportunity or deal is fine, and is simpler when the account is small, because the analysis applies the windows. Separate pulls overlap, so give each closed record only once.
2. Get each tool response into a file without changing it. When the tool saves a large result to disk, use that file. When the result arrives inline (HubSpot does), write it out exactly as returned with every field kept and nothing rounded or shortened, and add the finer controls below. Never retype deal data into a script.
3. Get control totals from a second, independent query: record count and summed amount for open deals and for closed deals, using the CRM's own aggregation (SOQL aggregate, HubSpot SQL query, or the same count from the pipeline report).
4. Run `scripts/normalize.py --raw ... --mapping mapping.json --out normalized.json --asof <today> --snapshots <snapshot folder> --control '<json>'`, run it once without `--exclude-unmapped` and read the report: STOP AND ASK means 20 percent or more of the open deals in the whole book (exactly 20 percent counts, also in a rep's run) have a type no rule places. When no one can say what the types mean, run it again with `--exclude-unmapped`, which also saves `category_rules.default = "exclude"` into the mapping. Exit code 3 means the file does not match the CRM. Stop and find out why.
5. Read the quality report before anything else. `normalize.py` prints it to stderr (capture stderr; the STOP AND ASK text is not in the saved copy) and saves a copy under `quality` in `normalized.json`. Go in this order: control result, unmapped stages, unknown status, multiple currencies without a home-currency amount, duplicate ids, then the field population rates. A review built on a bad mapping is worse than no review.

For a pasted sheet, the independent control is the sheet's own row count and amount total (open and closed separately), computed from the file with a small script and not from the skill's output. Control totals check counts and amounts. If a connector result arrived inline and had to be written out by hand, also pass `open_by_stage` and `open_by_close_month` controls from a grouped query (`references/crm-pulls.md` has them), which catch a mistyped stage or date, and re-read the owner field against the tool output. Results too large for the conversation are saved to disk by the tool, which is the safer path.

Pull the full open book for snapshots, not a quarter-filtered view. Scope is applied at analysis time. Otherwise a deal that was only re-dated into another quarter would look like it vanished.

## Step 4: Snapshot and compare

Settle the folder before the Step 3 normalize run. A folder the user supplies is read-only data: copy it into `pipeline-review-snapshots` before that run, write the new snapshot there, and say so.
1. Ask once where snapshots live.
   - The default is a `pipeline-review-snapshots` folder in a connected local folder. On later runs look for that folder before asking again.
   - Offer Google Drive only when a Drive connector is available, and use it only if the user says yes. For Drive, keep the same folder name, download every snapshot from the last six months into the working folder before the diff (the trend, slippage and Commit landing checks read the whole folder, and slippage needs one at least 21 days old), and upload the new snapshot after saving.
   - With neither available, ask the user to attach the last snapshot and hand the new one back as a file.
   - After the final normalize run (so any `--exclude-unmapped` setting is in it), copy `mapping.json` by hand into a `config` subfolder of the snapshot folder, not its root, which holds only dated snapshot files. No script does this. A later or scheduled run can then reuse it. When earlier snapshots exist but there is no `config` folder, there is no saved mapping: build it from the preset as on a first run.
   - A snapshot already dated today is replaced, and the script says so. The comparison then runs against the one before it.
   - A snapshot saved under an earlier mapping is read under today's mapping, and the review says so.
2. `scripts/snapshot.py save --normalized normalized.json --dir <snapshot folder> --asof <today>` writes the dated snapshot and carries each deal's push count and stage-entry date forward.
3. `scripts/snapshot.py diff --dir <snapshot folder> --out movement.json` (then pass `--movement movement.json` to `analyze.py`, `render.py` and `export_xlsx.py`, or the review says no snapshot comparison was supplied) compares against the previous one and returns new, won, lost, advanced, regressed, pushed, pulled in, amount changes, owner and category changes, what happened to last time's Commit deals, and a pipeline walk that reconciles to zero.

- A push is a close date that moved later between two snapshots. History before the first snapshot is unknown. Say "tracked since <date>", never "never pushed".
- A deal present last time and absent now is "gone, unverified" until a closed record confirms it.
- Push counts from the CRM, where one exists, are inputs to read, not substitutes for this count.
- A deal that changes category between snapshots appears in the pipeline walk as moved between lanes, not as growth or loss.
