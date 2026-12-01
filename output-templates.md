# Output templates

`scripts/render.py` produces the chat readout. A Word brief or a PowerPoint read-out uses the same sections in the same order, built by `scripts/export_docx.py` and `scripts/export_pptx.py` from the saved review, only when the user asks. Neither recomputes anything. There is no HTML dashboard.

## Order of every quota section

Each quota (new, renewal, expansion) gets its own section. Never merge them.

1. **Takeaway.** Up to six sentences, first on the page, the finding first and the caveats after it. It carries the finding, not the setup. Cases:
   - A STOP AND ASK warning exists: say the review is not safe to present and state the question.
   - No target in scope: closed so far and the range, and why there is no gap (team quota seen by one rep, or no target on file).
   - Target met: say so.
   - Otherwise: closed against target with the share of the period gone, then the win rate the open pipeline needs against what history says, with n. If the pipeline cannot cover the gap even at 100 percent, say that instead of a rate. When one deal decides it, a second sentence says what closing every other open deal dated in the period reaches ("Closing every other open deal dated in the period reaches only $X of the $Y target"). When one deal carries half or more of the Expected pipeline dollars, add a sentence naming it and giving Expected without it.
1a. **Chance of making the number.** Right after the takeaway, when the quota has a target and the period is in progress: a range and a mid point labelled as a model estimate, or "Not shown" with the reason. On the deck a withheld estimate is one grey line under the Takeaway.
2. **The number.** The range table: closed so far, floor, expected, upside, maximum, each with its basis. With a snapshot folder it can also carry Expected without oversized deals, Expected after slippage and Expected by stage win rate, placed under Expected. Under the table come the Expected assumption line (win rate, n and whose history), the win-rate-by-stage and slippage paragraphs, and then the Open pipeline line. CRM-weighted pipeline appears when the probability field is filled, labeled as a comparison. Expected stays the lead figure. A withheld figure shows "n/a" and points to the data findings, and history that is not shown (slippage, trend) gets one line saying why.
3. **Open pipeline line.** In period, past due, after the period, each with count and dollars. When present, also no close date and no deal type (in no quota), each with count and dollars.
4. **What changed.** Only the rows that moved. Rows with nothing are listed in one line. With no earlier snapshot, say so and say when change analysis starts. With three or more snapshots, a trend table follows, headed "Trend across saved snapshots", with a note that each row uses the win rate as of its date. The table lists every move since the last snapshot: new, won, lost, stage, close date pushed or pulled, amount raised or cut, forecast category, deal type. Repeat pushers are every open deal pushed twice or more.
5. **Shape of the pipeline.** Stage mix, late-stage share against the gap, timing by month, and size and age against closed history.
6. **Where it depends.** Concentration and the top deals with their expected impact.
7. **Where to spend discussion time.** The few deals that are big enough, uncertain on the data, and still changeable, each with the reasons it is listed. Deals under the size threshold, or with nothing in the data to question, are counted as skipped with the reason, not listed.
8. **Themes across deals.** Flag clusters, lost reasons, and win rate by lead source, each shown only when there is enough data. Association, not cause.
9. **Stage discipline.** Opt-in. Criteria that deals past a stage fail, with counts, dollars, and examples, or a one-line offer to set criteria up.
10. **How far to trust the Commit call.** Commit count, dollars, and share of open dollars, then the hygiene checks, then what happened to last time's Commit (the rate counts only deals that reached their close date or closed, and the page says when the last snapshot was taken from out-of-date data), then how Commit deals have landed across all saved snapshots when there are enough, then a track-record table of earlier periods (forecast on a snapshot near the end against what closed) with the number of periods it rests on. Checks that cannot be measured say why and are never shown as passing.
11. **Data findings.** Every warning from the analysis, in full, last on the page but read before writing anything above it.

## Read first and look ahead

- **Read first.** When more than the configured share of open deals or dollars is past due, one line goes directly under the takeaway (before the chance section): how many deals, what share of dollars, and that the review uses only deals dated from today to the end of the period.
- **Look ahead.** Only when asked for (`--lookahead`). Placed after the Commit trust section and before the data findings. It covers the window after the quota period: a calendar quarter is followed by the next calendar quarter, and any other period by a window of the same length. It shows open deals dated in the window, stage mix, forecast category when filled on at least half, the share in the back half of the process, the five largest deals, and coverage only when the quota carries a `next_target`. It never shows a gap without a target. With a target it adds a "Pipeline to create for the next period" block: pipeline needed at the closed-history win rate, dollars still to create, deals at the median won size and a create-by date, each withheld with a reason when its input is missing.

## Rep mode

Write in the second person ("your book", "your deals"). The rep's own view never ranks them against peers and never names other reps. A team quota is shown as contribution with no gap. The page ends with a short "Work first" list: per quota, up to three deals from the discussion-time table, largest first, one line per deal with its listed reasons, then a separate group for past-due deals still forecast Commit (the first three per quota, in the table's order, not re-sorted), which are not counted in the range and are there to be corrected, then one line counting the other past-due deals in the rep's quotas (each deal once, even when it sits in two quotas). It nests in Word and PowerPoint.

## Manager mode

1. The team roll-up, one section per quota, in the same order as above.
2. **By rep.** A coverage table per quota: closed, open in period, Commit, past due. Every rep with a closed, open in-period, or past-due deal is shown, past due as a count and dollars, and deals with no owner get their own row. Sorted by open dollars in the period, and labeled as a coverage view, not a performance ranking. Cross-rep comparison appears only here.
3. Each rep's own view is a separate rep-mode run.

## Writing rules

- Lead with the takeaway, then the detail.
- State n beside every rate. Below the minimum, say "not enough history", not a percentage.
- Say what to do next about the deal or the data, not what a person did badly.
- A book-level data finding (past-due close dates, missing deal type, sparse forecast field) is reported once and not turned into a deal list.
- No scores, no color grades, no em dashes.
- Hygiene checks describe the data on the deals. They are not a verdict on the forecast, and the page says so.

## Trend and history rows

With `--snapshots <folder>` the range table can carry two extra rows (Expected without oversized deals, Expected after slippage), a "Trend across saved snapshots" table follows "What changed" when there are three or more snapshots, and the Commit section adds one sentence on how Commit deals have landed across history. Each is withheld with its reason when there is not enough history. Without a snapshot folder none of them appear.

## Excel workbook

Built with `scripts/export_xlsx.py` from the same analysis as the chat review, for people who want to change the numbers. Tabs: Summary (takeaway, notes, as-of date), Range (one block per quota), Win rates (win rates, yellow input cells; the "Assumptions I made" list is at the bottom of Summary), Deals (flat list with discussion flag and reason), Look ahead (only when asked), By rep (manager mode), History (when a snapshot folder is given). Range, By rep and Expected value are formulas over the Deals tab, so a changed win rate or target recalculates. Range also carries Expected without oversized deals (a formula, using the "Above largest win" column on Deals) and, when history allows, a yellow slippage rate with Expected after slippage. Figures the chat review withholds show n/a. No workbook is written while a deal-type question is open.

## Word brief

Build only on request with `scripts/export_docx.py` from the saved review markdown: title, then the sections above in the same order, every table as a Word table with a repeating header row, and the data findings kept. It computes nothing.

## PowerPoint read-out

Built only on request with `scripts/export_pptx.py` from the saved review markdown: a cover, then Takeaway, chance of making the number, the number, where it depends, discussion time, questions, what changed, commit trust and look ahead. Each slide has a headline and tables, and the full prose is in the speaker notes. Shape, Trend, Themes and Stage discipline go to the end under an "Appendix:" caption, with no divider slide. A slide that holds two sections is titled for both. A quota with nothing in it collapses to one line, a withheld "Not shown" section goes to the notes plus one grey line under the Takeaway, a long look-ahead deal list shows the rows that fit, with the rest in the notes and a pointer line, and other long tables split onto continuation slides. A read-out of the review, not a presentation script. For a polished meeting deck, use a slides tool from the review's findings.

- **Questions under the discussion list.** After the discussion table, a table of deal, account and up to three questions, then one line pointing to deal-review for the largest deal first. Stage discipline ends its scored table with one "Thinnest spot" line when criteria are scored.
- **Create-by timing.** The median won-deal cycle gives the main create-by date. The quickest quarter of won deals gives a later date for fast deals, shown beside it so the median is not read as a hard cutoff.

- **Excel helper columns and inputs.** The Deals tab carries the columns the Range rows depend on: "Above largest win" (oversized), "CRM probability" and "CRM weighted", "Stage win rate" and "At stage rate". History also lists the forecast track record. The yellow cells are the win rates on Win rates, the slippage rate on Range (when shown), and on Look ahead the next-period target, the win rate used and the cycle days.

## Chance of making the number

A short section after the takeaway: "From 40% to 65%, and about 50% at the history rate" ("From 40% to 65%, with 50% the likeliest" when the history rate equals an end) (or "About 45%" when the ends agree), then the basis in one line (model estimate, not a forecast; not checked against past results). When one deal carries most of the Expected dollars the section says the chance is mostly that one deal. When it is withheld the section gives the reason in one line (a lane with too few closed deals, with the counts, fewer than 3 open deals in period, or no way to reach the target once deals larger than anything won are left out, with the total those other deals reach) and shows nothing else. It does not appear at all when the target is already met, out of reach or the period is not in progress; the takeaway says why. Open deals dated in the period with no amount are counted in a line under the estimate.
