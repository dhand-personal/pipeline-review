---
name: pipeline-review
description: Run a pipeline review that answers whether the number will be made and what decides it, instead of listing deals. Works for a rep reviewing their own book or a first-line manager rolling up a team. Reads Salesforce, HubSpot, Pipedrive, or pasted and exported data, asks for the quota, and compares against saved snapshots to show what changed, how the forecast has moved, how much of Commit has actually closed, win rates by stage, and how past forecasts landed. Can also produce an Excel workbook, a Word brief or a PowerPoint read-out. Use for pipeline review, forecast review, gap to quota, coverage, how much pipeline to create for next quarter, commit versus upside, what changed in the pipeline, trend or slippage, which deals decide the quarter, an Excel, Word or PowerPoint export of the review, or prep for a forecast call. Not for a deep dive on one deal (use deal-review), a premortem or postmortem, or CRM updates (use crm-deal-updater).
---

# Pipeline Review

A pipeline review is about the pipeline, not about each deal. The unit of analysis is the book: can it make the number, how reliable is the forecast on it, what changed since last time, and which few deals decide the outcome. Deals appear as evidence for those answers. The full deal list is an appendix, never the lead.

The scripts do the arithmetic and the checks. Your job is to run them in order, read what they report, and present it faithfully. Do not replace the scripts' figures with your own, and do not add conclusions the output does not carry.

## Modes

- **Rep mode.** One person's own book against their own quota. Plain, written to the rep ("your book" is fine; the rendered text is relayed as is), ends with a short "Work first" list: up to three deals per quota, taken from the discussion-time table, then any past-due deals still forecast Commit as a separate group (three per quota at most; the rest go in the other-past-due line), because they are not in the range and need their dates corrected, then one line counting the other past-due deals.
- **Manager mode.** A team roll-up with a by-rep coverage table, plus a separate rep-mode view for any rep the manager asks about. Cross-rep comparisons appear only in the roll-up. A rep's own view never ranks them against peers.

Pick the mode from the request. If it is unclear who the review is for and someone can answer, ask once.

## Inputs

| Input | Source | If missing |
|---|---|---|
| Open deals, full book | CRM connector or export | Cannot run. Ask for the data. |
| Closed deals in the quota period | CRM | Run, and say closed business is unknown so the gap to number is unreliable |
| Closed deals, trailing 12 months | CRM | Run, withhold the expected figure and anything built on win rates, and say why in one line. No default rates. |
| Quota | Ask the user, every run when someone is there to answer, unless the request or a quota file already gives it (Step 2) | If the user declines, there is no rendered review or export (they need a quota file): say gap analysis is skipped, and ask again (`analyze.py --text` prints a header and "! No quota supplied. Gap analysis skipped." without a quota, so it is not a readout). Never invent a number. |
| Previous snapshot | The snapshot folder the user chose in Step 4 | First run: no change analysis, and say so |

## If nobody can answer

A run with no one to ask (a scheduled run, a one-shot request) still goes ahead, with these defaults. List every one under "Assumptions I made", one line each, in this order: the deals left out, with their dollars; that the review is provisional; which Type value or blank could not be placed (the left out line carries the dollars; the provisional line and the Type line carry no dollars, and a deal count is fine on any of them); type rules; name rules; quota and basis; a lane no quota covers, or a quota whose lane has no deal mapped; mode; stage order; forecast field; owner names; snapshot folder; last, that stage criteria and the snapshot offer were skipped. The deck shows the top five with all of them in the notes. The reply order in Step 6 says where the list goes.

Start each line with a short label and a colon ("Left out:", "Mode:", "Quota:"): `render.py` ranks by the label first, so that keeps the order. A line with no label is still ranked, by its wording (a line that says deals are left out, or that the review is provisional, ranks as such even if it also says "in no quota"), so a missing label does not break the order.

The review uses a few team figures on purpose and labels each one as the team's: the whole-book 20 percent test for a blank Type, the team's win rate when the rep has too little history of their own, and the team's won-deal sizes (including the largest win behind the oversized-deal cutoff), cycle time, lead sources, lost reasons and created-after-close share in the Shape section. Do not add other team figures to the assumptions. For a rep view built from a manager request, write the assumptions again for that rep, in the second person ("your own deals") or without the name: mode rep, the rep's own dollars and quota.

Order of work in a one-shot run: Step 1 items 1 and 2 (source, preset); Step 2 (write `quota.json` from the request and check it with `scripts/quota.py validate --file quota.json`; with no quota, see "Quota not given" below); Step 3 items 1 to 3 (pull and control totals); `normalize.py --discover` on that pull, then set `stage_map` and `category_rules` from the defaults below; settle the snapshot folder (its bullet below); Step 3 item 4 (normalize); Step 4 (snapshot and compare); Step 5 (analyze); then parts A to E below with the Step 6 command.

- Mode not clear: "my team" or a request about several reps means manager mode, "my book" or "my pipeline" means rep mode, a request that names one rep means a rep view (inside a manager run when a manager asks), and anything else is manager.
- Quota not given: `render.py` and the three exports need a quota file and stop without one, so do not render. Run `scripts/analyze.py --normalized normalized.json --asof <today> --text` (it needs no quota, and prints only a header and the line "! No quota supplied. Gap analysis skipped."), say that gap analysis is skipped and why, and ask for the quota. Do not work out a book, closed or expected figure by hand to fill the gap. If you are still pulling and no period is known, pull the full open book and the trailing 12 months of closed deals. With no one to ask (a scheduled or one-shot run), stop after the skip line: still save and diff the snapshot (Step 4 needs no quota), give the "Assumptions I made" list as a plain reply with "no quota supplied" as its quota line, and relay no figures. Never invent a number or a period.
- Target basis (annual or total contract value) not given: assume the CRM Amount basis.
- Stage order not available: the CRM's own stage probability, lowest to highest. When the pull has no probability (the HubSpot, Salesforce and Pipedrive presets map it; the CSV preset does not, so if a pasted file has a Probability column, add `"probability": "<that column>"` inside the mapping's `fields` block, next to `stage` and `amount`, and run `--discover` again; a key placed anywhere else is ignored without an error, so check that `stage_probability` now prints), use the order the stages first appear in the file and say in the assumption that it may be wrong. `--discover` prints `stage_probability` and `stage_values` separately (a file has no CRM list). The probabilities can be text such as "0.1" or "100.0": sort them as numbers, after checking the file uses one scale (0.1 next to 50.0 sorts without a warning, so convert or say so in the assumption). Sort the open stages by probability and break ties by the `stage_values` order, which is first appearance in the pull (it includes the won and lost stages, so skip those). A different pull order can change a tie, so list the tied stages in "Assumptions I made".
- In `stage_map` for any CRM, number the open stages in that order, then the won stage, then the lost stage. The numbers themselves are free: a saved snapshot may start at 2, and the order is what counts.
- HubSpot pull with only stage ids: take the labels from the newest saved snapshot (each deal record there holds the stage id as `stage_raw` and its label as `stage`) and order them by the probability in the pull, not by the snapshot's own order number.
- A manager request that gives a rep their own quota is two runs: one roll-up (manager mode, the team quota file, with the rep's own quota as its own section) and one rep-mode run for that rep (that rep's quota file only, no team quota), each with its own assumptions, and say so. To make the rep's file, copy `quota.json`, keep only that rep's quota (its `owner` field names the rep) and save it as `quota_rep.json`. If a quota that is the rep's own has `owner` set to null, set it to the rep's name exactly as on the deals (see `references/quota-intake.md`). If the rep has no quota of their own, run rep mode on the team quota file and say there is no gap. The Excel, Word and PowerPoint, when asked for, follow the roll-up unless the request names the rep's review; the rep's files are made only when asked.
- In a one-shot run the rep run has its own two renders, because counts such as the rep's own Existing Business deals come from its first-pass render, not from the roll-up: first `render.py --normalized normalized.json --quota quota_rep.json --asof <today> --mode rep --owner "<rep>" --first-pass` (plus the same `--movement`, `--snapshots`, `--lookahead` flags as the roll-up), then the same command with `--assumptions assumptions_rep.txt --out review_rep.md --chat-out review_rep_chat.md` instead of `--first-pass`. Send its chat text after the roll-up's, under its own heading.
- Forecast field not named: use the field the preset or mapping already names. With none, look in the raw records for the field that holds Commit, Best Case or Pipeline style values (`normalize.py --discover` does not list forecast values: it prints stage values and probabilities, the Type field's values, pipelines, statuses and currencies), map it as `forecast_category`, and list the choice under "Assumptions I made". Once it is mapped, its fill rate is in the quality report's "filled on open deals" line.
- Owner names: use `owner_names` from the mapping or the CRM owner lookup when either exists, then names that saved snapshots hold for the same owner id (`normalize.py --snapshots <folder>` does this, prints a note and saves the names into `mapping.json` as `owner_names`); otherwise show the owner as it appears in the data (a bare id for HubSpot) and say so, because history rows keyed to a name will not match it. A CRM that already returns names (Salesforce) needs nothing: write "Owner names: taken from the CRM." and do not mention ids.
- Snapshot folder not chosen: a snapshot folder the user supplied is read-only data: copy it into `pipeline-review-snapshots` and write the new snapshot there, and say so (this holds in every run, not only when nobody can answer). Make the copy before the `normalize.py` run in Step 3 (item 4), so `--snapshots` points at the copy. When no folder was supplied, use `pipeline-review-snapshots` in the connected local folder, or the working folder when none is connected, and look for that folder before creating it on a later run.
- Deal Type values you cannot place: never choose a lane. When 20 percent or more of the open deals in the whole book (exactly 20 percent counts, even in a rep's run) are in that state (the STOP AND ASK case), run `normalize.py` once without it to see the report, then again with `--exclude-unmapped`, which leaves those deals out of every quota by choice (a mapping that already sets a default type is left alone). The review opens with a "Provisional" line that says they are excluded, and you say so in the reply. `normalize.py` tests the whole book; in a rep run `analyze.py` also tests that rep's own open deals and prints its own STOP AND ASK at the same 20 percent, and either one means `--exclude-unmapped`. Details are under "Missing or unmapped deal type" in `references/data-problems.md`.
- A quota whose lane has no deal mapped (a renewal quota when no deal in the data is typed as renewal): list one line saying the quota was given, that no deal is mapped to it, and that nothing is measured for it; the review gives it one short section saying there is nothing to measure, and the workbook shows no input cell for it.
- Preset type rules (for example Existing Business as expansion) stand, because nobody can say otherwise. List each one under "Assumptions I made" with the open deals and dollars it moves (in a rep run take the rep's own count and dollars from that rep's first-pass render; the review's warning "Deal-type rules placed these open deals outside the new-business lane" has them), and say that a Type that mixes labels may belong in another lane. Write the Type as the CRM labels it ("Existing Business"); the warning prints the stored value, which can read "existingbusiness".
- A deal-name rule (for example a name containing "renew" is a renewal) is a lane decision: do not add one, even where `references/setup-and-mapping.md` describes the rule for when someone can answer. Saved snapshots are read under today's mapping, so their lane categories are not evidence for a lane. Say in "Assumptions I made" that renewal-named deals follow their Type, with the count and dollars when the review warns about them.
- Stage criteria and the weekly snapshot offer: skip (never pass `--offer-criteria`).

Some lines need figures that exist only after a first render (dollars a rule moves, deals left out). Do this after Steps 1 to 5 have produced `normalized.json`, `quota.json`, the snapshot and the analysis, using the render command and flags given in Step 6. Work in these five parts (lettered, so they are not mistaken for Steps 1 to 6):

A. Run the Step 6 render command once with `--first-pass` added. It puts a "DRAFT: not for sending" banner above the review so it cannot be mistaken for the final one (the banner prints on screen only, not in a saved `--out` file). Do not send this render.
B. Write the list to `assumptions.txt` (in a rep run the rep's list goes to `assumptions_rep.txt`; part E appends it to `notes.md` under its own heading) from the warnings: one bullet per line, plain text, 118 characters or fewer (`render.py` warns above 120 on the line as written, and the deck counts the leading "- " too). A longer line only prints a warning on stderr and the files are still written, but nothing shortens it for you: the deck keeps a line's first sentence whole, keeps a later sentence only if it says "leaves out" or until about 18 words are in, so write each line as one short sentence. `render.py` adds the bullets and puts them in the order given at the top of this section.
C. Run the Step 6 command again with the same flags and save `review.md` with `--assumptions assumptions.txt --out review.md --chat-out review_chat.md`. It appends an "Assumptions I made" section at the end of `review.md`, because Word and PowerPoint are built from that file. `review_chat.md` has the list first and is the text to send in chat; the order of the chat reply is in Step 6.
D. When an Excel, Word or PowerPoint was asked for, build it from the same files (Output formats says how). Pass the same `--assumptions` file to `export_xlsx.py`, which puts it at the bottom of the Summary tab (the tab named Win rates holds the win-rate inputs, not this list). The deck puts the section last, after the appendix.
E. Save the same list to `notes.md` in the working folder, so a later reader can see what was assumed. Nothing reads that file back.

## Step 1: Connect and map (first run only)

Read `references/setup-and-mapping.md` (Step 1). In short:

1. Identify the source: a CRM connector, or a pasted or attached CSV or Excel export. Do not assume a CRM.
2. Copy the matching preset from `config/presets/` to `mapping.json`. Presets are starting points to verify, not facts about the account. Pipedrive is untested against a live account.
3. Pull the data (Step 3 items 1 and 2), run `scripts/normalize.py --discover` on it, then fill `stage_map` (label, order, kind open, won or lost, for every raw stage value) and `category_rules` with the user. Never guess a stage order from opaque ids when someone can answer; when no one can, the probability default in "If nobody can answer" applies and goes in "Assumptions I made".
4. Ask which forecast field the team actually maintains, and check how often it is filled.
5. Categories are `new`, `expansion` and `renewal`, each deal in exactly one. When someone can answer, ask what each Type value means before mapping it, and treat preset rules as proposals to confirm. With no one to ask, "If nobody can answer" decides. What to do with values nobody can place is in `references/data-problems.md`.
6. Save the finished mapping locally and reuse it.

## Step 2: Ask for the quota

With no one to ask, use the defaults under "If nobody can answer". Otherwise run `normalize.py --discover` on the pull from Step 3 first (pull before you ask), so the Type values and stages in question 7 are real ones, then ask in one message every run, and wait for the answer, unless the request or a quota file already gives it: then read it back in one line (period, lanes, target, whose quota) and ask only for what is missing or what they want to change. In a rep-mode run the quota's `owner` is that rep, written exactly as it shows on the deals (a null owner makes it a team quota with no gap): when owner names are resolved (see "If nobody can answer"), a HubSpot rep quota uses the name, not the id, or the run finds no quota for that rep. A file they point to counts as the answer for what it contains, and so do quotas stated in the request itself (save them to `quota.json`, then ask only for what is missing, such as whether a target is annual or total contract value).

> Before I run this I need the quota. Please tell me:
> 1. The period it covers (for example Q4 2026, or Oct 1 to Dec 31).
> 2. The new business target and the renewal target, separately if they differ, in dollars on the same basis as the CRM Amount field (annual or total contract value).
> 3. Where expansion and upsell deals count: toward new, toward renewal, neither, or their own quota with its own target.
> 4. Whether the renewal target is a dollar amount or a retention percentage, and if a percentage, on what base.
> 5. Whether this is your own quota, the team's, or both.
> 6. Whether you also want a look at the next period (for example the current quarter and the next), and the target for it if there is one. The target is optional, but without it there is no coverage and no "pipeline to create" figure.
> 7. What each deal Type value means (new, expansion or renewal), if the data has values I cannot place, and whether the stage order I found is right.

If the user wants the next period, pass `--lookahead` to `analyze.py` and `render.py`, and save any next-period target as `next_target` on the quota it belongs to, since each quota has its own. Save the answers to the local `quota.json` and run `scripts/quota.py validate --file quota.json`. Details and the file shape are in `references/quota-intake.md`.

- A rep's own quota inside a manager run is its own section, measured on that rep's deals only, and its workbook block holds only those deals. Those deals also stay in the team quota's figures because they are part of the team's book. The two sections are two views of the same deals, so never add them together. The bullet "A manager request that gives a rep their own quota" under "If nobody can answer" says how the rep's own review is run.
- New and renewal are separate quotas. Never merge them into one number unless the user supplies a total.
- A retention percentage is converted to dollars as base times target, and the page says so ("Renewed $X of the $Y needed for 90% retention on a $Z base").
- The period decides what counts as closed so far. Pull closed business from the first day of the period, not from today.
- If a quota period has ended or has not started, say so and ask whether the user meant a different one.
- Percent of the period gone counts today as a day gone (Nov 5 is day 36 of the 92 days in Q4, so 39% of the period is gone).
- In period means an open deal with a close date from today to the end of the period. Past due means a close date before today, even when it falls inside the period. Past-due deals are always pulled and reported, and never counted in the range.

## Step 3: Pull and normalize

Read `references/crm-pulls.md` (verified recipes and pitfalls) and `references/setup-and-mapping.md` (Step 3).

1. Pull the full open book, closed business inside the quota period, and closed deals for the trailing 12 months. Scope is applied at analysis time, so pull the whole open book, not a quarter view.
2. Put each tool response into a file exactly as returned. Never retype deal data into a script.
3. Get control totals from a second, independent query (record count and summed amount, open and closed).
4. Run `scripts/normalize.py --raw ... --mapping mapping.json --out normalized.json --asof <today> --snapshots <snapshot folder> --control '<json>'`. Settle the snapshot folder first (the snapshot-folder bullet under "If nobody can answer", or ask now, before this run, not after it); a folder that does not exist yet is fine and means no history, and the script says so. Exit code 3 means the file does not match the CRM: stop and find out why.
5. Read the quality report before anything else. `normalize.py` exits 0 even when it prints STOP AND ASK, and it prints the quality report (STOP AND ASK included) to stderr only: `normalized.json` keeps the quality block but not that text. Capture stderr and read it, not just the exit code. A review built on a bad mapping is worse than no review.

## Step 4: Snapshot and compare

Read `references/setup-and-mapping.md` (Step 4). Where snapshots live is asked once, before the Step 3 normalize run (this step uses that answer), and on later runs look for the saved folder before asking again (with no one to ask, use the default under "If nobody can answer"). After the final normalize run (so any `--exclude-unmapped` setting is in it), copy `mapping.json` into `<snapshot folder>/config/` (a copy of what this run used, so one-shot runs do it too; later runs inherit its exclusions). Then `scripts/snapshot.py save --normalized normalized.json --dir <folder> --asof <today>` and `scripts/snapshot.py diff --dir <folder> --out movement.json`, and pass `--movement movement.json` onward. History before the first snapshot is unknown: the review says "Pushes are tracked since <date>"; never write "never pushed". A deal that disappeared is "gone, unverified" until a closed record confirms it.

## Step 5: Analyze

`scripts/analyze.py --normalized normalized.json --quota quota.json --asof <today> [--owner "<rep>"] [--movement movement.json] [--snapshots <snapshot folder>] [--criteria criteria.json] [--lookahead]` analyses each quota separately and prints JSON (`--text` prints a plain readout). It covers the range, what has to be true, concentration, movement, forecast reliability, discussion-time triage with questions per deal, pipeline shape and themes. It adds stage discipline when criteria are saved, the look-ahead with pipeline to create when asked and a next-period target exists, and, with snapshots, trend, Commit landing, win rates by stage and past forecast track record. Use it to inspect the numbers. What you present comes from Step 6. Definitions are in `references/analysis-modules.md` and thresholds are in `config/thresholds.json`.

How to read it:
- **Lead with the range and what has to be true.** "Needs 62 percent of open dollars to close, and history says 34 percent" is the finding. A target and a total are not.
- **Read every warning before writing anything.** A warning that says STOP AND ASK means the range is not safe to present until the user answers. When nobody can answer, re-run `normalize.py` with `--exclude-unmapped` instead and carry on provisionally.
- **Expected, floor, and upside are withheld, not estimated,** when history is too thin or the forecast field is too sparse. Say why in one line and show what is available.
- **Rep mode** uses the rep's own closed history only when there is enough of it, and says when it falls back to the team's. A team quota seen from one rep shows that rep's contribution and no gap.
- **Movement** is only as current as the snapshot comparison. If its end date is not today's date, the analyzer says so. Re-run the comparison first.

## Step 6: Present

When nobody can answer, read "If nobody can answer" first: its parts A to E say when to run this command and with which flags. `scripts/render.py --normalized normalized.json --quota quota.json --asof <today> --mode rep --owner "<rep>"` for a rep, or `--mode manager` for the roll-up with a by-rep table. Pass the same flags as Step 5 (`--movement`, `--snapshots` so the history checks run, `--lookahead`, `--criteria`). For a per-rep view, run rep mode once for each rep the manager asks about. When a manager's request gives a rep their own quota, that is two runs (see the bullet under "If nobody can answer"). Excel, Word and PowerPoint follow whichever review the user asks for; ask which when it is not clear, and when nobody can answer, the request decides and otherwise the manager roll-up does. Add `--out review.md` to save a copy (with `--assumptions assumptions.txt --chat-out review_chat.md` when nobody can answer, see "If nobody can answer"), and `--offer-criteria` on a first review only when someone can answer: it adds the one-line offer to set up stage criteria. Never pass `--offer-criteria` in a run with nobody to ask. It runs the analysis itself and prints the review as markdown in the order in `references/output-templates.md`. Relay it in that order. There is no HTML dashboard.

Reply order: in a one-shot run the "Assumptions I made" list comes first, then the review exactly as rendered. `review_chat.md` already has that order, so send its text. The rendered review opens with the Provisional line when there is one, and its first finding is the takeaway. The saved `review.md` holds the same review with the Assumptions section last, because the files are built from it. Read `references/presenting-rules.md` for what to relay and how. The rules that matter most:

- **Expected stays the lead figure.** When it leaves out a lane for lack of history, relay both the takeaway sentence and the Basis column, and never describe it as covering the whole quota.
- **Withheld means withheld.** Say why in one line and show what is available. Never estimate in its place.
- **Chance of making the number** is a model estimate, never a forecast or a commitment. The printed line says it has not been checked against past results, so keep that wording and never call it likely or reliable beyond what the line says. Relay it as printed, including a "Not shown:" line with its reason (the deck prints it as "Chance of making the number is not shown: ..."), and add nothing when the section is absent.
- **One deal can carry the number.** Keep the takeaway sentence that says so, with its figure without the deal. When only one deal is in the period, the sentence says Expected rests on that deal and gives its amount as the open dollars.
- **History is observed, not forecast.** Never turn an average miss into a correction of today's figures.
- Themes are associations, not causes. Content themes come from unified-communication on the discussion deals only.

**Before you send it, check these. Fix the answer if any fails.**
1. The takeaway is the first finding in the review, after any Assumptions list and Provisional line. If a STOP AND ASK applies, it says the review is not safe to present and asks the question.
2. Every warning and data finding in the output is relayed, none dropped or softened, including "Also worth knowing".
3. Every rate shows its n, and every withheld figure says why in one line.
4. The scope used is stated. Relay the Open pipeline line as printed, not restated from memory. It carries in period, past due and dated after the period, and adds no-close-date and no-deal-type deals only when there are some, so their absence means none.
5. Nothing is added that the analysis does not carry: no ranking, no cause, no coaching. A rep's own view names no other rep.
6. In a one-shot run, the "Assumptions I made" list is in the reply and covers every default used (every line in the ordered list under "If nobody can answer", plus skipped criteria and the snapshot offer).
7. A Word, Excel or PowerPoint file carries the same figures as the review (the workbook carries the figures and the chance line; the questions and Work first are in the review, Word and PowerPoint), and you have looked at it before sending.

## Output formats

Chat is the default. Excel, Word and PowerPoint are on request, in that order, Excel first because people change the numbers. Word and PowerPoint are built from the saved review (`render.py ... --out review.md`) and compute nothing. Excel is built from `normalized.json` by the same rules, with formulas, so a withheld figure stays withheld there too. Commands, flags, tabs and layout rules are in `references/presenting-rules.md`. Each refuses to build while the review says it is not safe to present (exit code 3). Open the file or its render and look at it before sending, and render Word and PowerPoint to separate folders so the PDFs do not overwrite each other, one conversion at a time, and check after each that the PDF exists (two soffice runs at once can make one fail silently, and a run straight after another can too: if the PDF is missing, run it again). Recalculate the workbook so the values are stored in the file (the xlsx skill's `scripts/recalc.py` does this in place: `python3 recalc.py file.xlsx`; if you do not know where it is, `find / -name recalc.py`; plain LibreOffice conversion also works), confirm no error cells, and send that copy. Without a recalculation, formula cells look blank in a viewer that does not calculate.

## Optional: weekly snapshots and stage criteria

Both are opt-in. Offer a weekly scheduled snapshot once, after the first review, only when the source is a live CRM connector and the snapshots live somewhere a later session can reach. Show the exact task, wait for approval, never create it unasked (`references/scheduled-snapshots.md`, which also lists how many snapshots each history check needs). Stage criteria are never shipped: without a saved file the page says so, and setup follows `references/stage-criteria.md`. Importing criteria from a saved crm-deal-updater config and reading Salesforce Path have not been run against live systems, and a file source has neither.

## Data problems

Read `references/data-problems.md`. Report each once, at book level, never as a list of deals. The two that gate the output:

- **Most close dates have passed** (over 30 percent of open deals or dollars): the page carries a "Read first" line and a separate finding for past-due Commit deals, and the review counts only deals dated inside the period. The close dates have to be fixed in the CRM first, and the line offers crm-deal-updater for that.
- **Missing deal type** (20 percent or more of open deals in the whole book): `normalize.py` prints STOP AND ASK. Never default untyped deals on your own. The ask-or-exclude path is in `references/data-problems.md`.

## Rules that apply everywhere

- **Blank is not zero and not green.** No data is shown as no data. A zero amount on an open deal is its own flag.
- **Small samples.** State N on every rate. Do not slice a rate below a stated minimum count; say "not enough history" instead of showing a percentage on a handful of deals.
- **Baselines.** Prefer the user's own closed history. With too little, withhold the figure and say why. Never substitute assumed rates.
- **Lanes.** New, expansion, and renewal stay separate. Renewal records that a workflow created far ahead of the renewal date with no activity are coverage, not worked pipeline. Ask before treating them as forecastable.
- **Currency.** Never sum raw amounts across currencies. Use a home-currency field or say the sum is unavailable.
- **No writes.** This skill reads. CRM changes go through crm-deal-updater, and only on an explicit request.
- **Score the deal, not the person.** Say what to do next, not what was done badly.

## Hand-offs

- Single-deal depth: deal-review.
- Account communication history for the few deals chosen for discussion: unified-communication.
- Updating fields or notes in the CRM: crm-deal-updater.
