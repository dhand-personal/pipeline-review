# Analysis modules

Implemented in `scripts/analyze.py`. Every number below can be traced to a deal in `normalized.json`. Thresholds live in `config/thresholds.json`.

## The number, as a range

Computed per quota, over deals whose category the quota includes. A rep's own quota filters to that rep.

| Measure | Definition |
|---|---|
| Closed so far | Won deals with a closed date from the period start to today |
| Floor | Closed so far plus open in-period deals the rep forecast as Commit |
| Expected | Closed so far plus open in-period dollars times the win rate from the user's own closed history, by category |
| Upside | Floor plus open in-period deals forecast Best Case or Likely |
| Maximum | Closed so far plus every open in-period deal. The ceiling if all of it lands. |

"In period" means an open deal dated from today through the period end. Open deals dated before today are **past due** and are never counted. Open deals dated after the period end are reported as closing later. Deals with no close date are reported separately.

**Win rate.** Dollar-weighted, from deals closed in the trailing 365 days in the same category: won dollars divided by won plus lost dollars. The count-based rate is reported beside it. A rep's own history is used when there are at least the minimum number of closed deals, otherwise the team's, and the output says which. Below the minimum there is no rate and no expected value. This is a win rate on closed deals, so it ignores deals still open and slow ones.

**Oversized deals.** Once at least 5 deals have been won in the trailing year, any open in-period deal larger than the biggest deal won in that window is called oversized. The range then adds a row, Expected without oversized deals, which is Expected minus those deals at the win rate. The oversized deal stays in Maximum and in Floor or Upside when it is marked Commit or Best Case, so nothing is hidden. The win rate says nothing about a deal bigger than anything the team has closed, which is why the extra row exists.

**Slippage (needs snapshots).** Pass `--snapshots <folder>`. The check looks at snapshots that are at least 21 days old, takes the oldest of them with enough resolved deals (8; if none has enough, the one with the most is reported), and looks at the open deals dated in the period on that day. Each is now won in the period (landed), lost, slipped (close date moved past the period end or is now past due, or it was won after the period), still open and dated in the period (unresolved), or missing. The slippage rate is slipped dollars over landed, lost and slipped dollars. With at least 8 such deals the range adds Expected after slippage: closed so far plus Expected open dollars times one minus the rate. Below 8 the page says how many it has and shows no adjusted figure. The lost dollars are already in the win rate, so the adjustment counts only what the win rate cannot see, which is deals that do not close in the period at all.

**Trend (needs snapshots).** With at least three snapshots including today, a table shows for each one the closed, open-in-period, Commit and Expected figures as that snapshot's own book would have produced them. It is a record of how the number moved, not a forecast.

**Forecast labels.** Commit labels and upside labels are configurable. Floor and upside are withheld when the forecast category is filled on fewer than half of the open in-period deals.

**What has to be true.** Remaining to target divided by open in-period dollars is the win rate the pipeline needs. It sits beside the historical rate. Above 100 percent the gap cannot be met from the pipeline as dated, and the output says so. Coverage is open in-period dollars divided by remaining.

## Warnings that gate the output

- **STOP AND ASK:** 20 percent or more of open deals have no usable deal type.
- **Book-level finding:** more than 30 percent of open deals or open dollars are past due. Reported once, with count, dollars, oldest date, and how many carry a Commit or Best Case forecast. Not listed deal by deal.
- **Quota period ended or not started.**
- **Won deals with no closed date**, and deals won since the last snapshot whose closed date is earlier than that snapshot.
- **Open deals with no amount** add no dollars and are left out of medians (blank is not zero); a real zero stays in and the review says so.
- **Movement file ends on a different date** from the review date.

## Concentration

Over the open in-period deals: share of dollars in the top 1, 3, and 5 deals, how many deals it takes to cover the remaining gap if they all close, the top deals with their expected impact (amount times win rate), and the split by owner and by account. With fewer than five deals it says concentration shows dependency, not a pattern. If every open deal would not cover the gap, it says so.

## Movement

From the snapshot comparison, scoped to the quota's categories and owner: new, won, lost, advanced, regressed, pushed, and gone-unverified, each with count and dollars. Pushes are split into those that cross the period end (pipeline leaving the period) and those that stay inside, and pulls into the period are counted. Repeat pushers are listed using the tracked push count, which starts at the first snapshot. The open-book start and end come from the lane walks and are omitted for a single rep, because the walk is not owner-aware.

## Forecast reliability

Over the open in-period deals the rep forecast as Commit. Two parts.

**Hygiene of today's Commit deals.** Each check shows the number failing out of the Commit deals, the dollars, and examples. A check that cannot be measured says why and is never treated as a pass.

| Check | Fails when | Measurable when |
|---|---|---|
| Early stage | Stage position is in the lower half of the open stages (configured stages when available) (threshold in config) | Stage order exists and the book has more than one stage |
| No next step | The next step is blank | Next step is filled on at least half of open in-period deals |
| Stale activity | No activity, or none in the last 21 days | Last activity is filled on at least half of open in-period deals |
| Repeated pushes | Pushed more than once since snapshots began | A snapshot comparison exists |

**What happened to last snapshot's Commit.** From the snapshot comparison: every deal that was Commit last time is tracked to won, lost, still Commit, downgraded, or gone unverified, and whether its close date moved later. A landing rate (won dollars over last time's Commit dollars) is shown only with at least 5 Commit deals. Forecast category changes between snapshots are also listed. The first run has no earlier snapshot and says so.

**Commit landing across history (needs snapshots).** Every deal that was marked Commit while open on any saved snapshot is followed to today. Those that have won, been lost, or are still open with a close date already passed are counted, and the landing rate is won dollars over those three. It needs 5 such deals, otherwise the page gives the count and says it is not enough. Deals still dated in the future are left out because they have not had the chance to land.

This is a statement about the data on the deals and about observed movement. It is not a verdict on the forecast and not a score on the rep. Stage-driven forecast categories (where the CRM sets Commit from the stage) make the early-stage check uninformative, and the page should say so when Commit tracks stage exactly.

## Airtime triage

Decides which open in-period deals get discussion time. Each deal lands in exactly one tier and carries its reasons.

A deal is **discussed** only when all three hold:

1. **Big enough.** Amount at least the lower of 15 percent of the remaining gap and 10 percent of open in-period dollars (thresholds in config). Using the lower of the two stops a gap far larger than the pipeline from making every deal look small. With no gap, 10 percent of open dollars.
2. **Uncertain on the data.** At least one of: Commit with a failing hygiene check, no next step, no recent activity, a close date pushed since the last snapshot (or pushed repeatedly), closing within 30 days from an early stage, a stage in the back half of the process that is not forecast Commit, or forecast Best Case or Likely. Checks that cannot be measured on this data are not counted as flags.
3. **Still changeable.** Not closing in under 3 days, and not an early-stage deal with nothing to act on.

A Commit deal with no failing check is **confirmed** in one line. Everything else is **skipped** and counted with the reason, never listed. The discussed list is capped (default 5) and ranked by dollars, with the overflow counted. It says what share of open in-period dollars the list covers.

Reasons are traceable to the deal's own fields. The list is about dollars and data, not about who owns the deal or how they performed. Stage position runs from 0 (first open stage in the stage map) to 1 (last open stage), using the stages configured in the mapping when the normalized file carries them and the stages that hold open deals otherwise. The back half is position 0.5 or higher, so the middle stage of an odd number of stages counts as back half. The test is only as good as the stage order mapping.

## Pipeline shape

Over the open in-period deals for the quota. Each part is compared with the team's own closed history in the trailing window, and withheld with a reason when there is not enough of it.

- **Stage.** Deals and dollars by stage in process order, and the share of dollars in the back half of the process, with that dollar amount as a multiple of the remaining gap.
- **Timing.** Dollars by close month, and the share dated in the last 30 days of the period. Half or more, with at least three deals, is called back-loaded.
- **Size.** Median open deal against the median won deal, and how many open deals are larger than the largest deal won in the window. Needs at least 10 won deals.
- **Age.** Median days from creation to close on won deals, and how many open deals are more than twice that old. Needs 10 won deals with both dates and a created date on at least half of the open deals.

Shape reports where the pipeline sits. It does not say whether that is good. The reader draws that line, with the remaining gap and the history beside it.

## Themes across deals

Patterns across deals from structured fields only. Association, not cause.

- **Flag clusters.** For each data flag used in airtime triage (no next step, no recent activity, pushed, Commit in an early stage, closing soon from an early stage), the module looks for a shared trait among the flagged deals: lead source, stage, close month, and owner. Owner is checked only in a manager or team view. A cluster needs at least four flagged deals, at least three of them sharing the trait, at least half of the flagged deals, and a share at least 1.5 times the trait's share of all open in-period deals.
- **Lost reasons.** Counts and shares of the lost reason on deals lost in the trailing window. Shown only with at least 8 lost deals and the reason filled on at least half of them.
- **Win rate by lead source.** Dollar-weighted win rate on the team's closed history by source, against the overall rate. A source with fewer than 8 closed deals is left out and counted.
- **Not read here.** Themes in call, email, and note content. Those go through unified-communication for the deals chosen for discussion.

## Look ahead

Optional, off by default. For each quota it looks at the open deals dated in the window after the period (next calendar quarter after a calendar quarter, otherwise a same-length window). Figures: count and dollars, stage mix, forecast category (only when filled on at least half of them), the share in the back half of the process, top five deals, and implied dollars at the closed-history win rate when every lane with open dollars has a usable rate. With a `next_target` on the quota it adds coverage (open dollars over target) and the win rate needed. Without one there is no gap. Past-due deals are never placed in the window.

## Stage discipline

Opt-in. Without a saved criteria file the section says criteria are not set up, and nothing else changes. With one, each confirmed criterion that has a field test is checked on the open in-period deals that sit in a later stage than the criterion's stage. The result per criterion is the number of deals past the stage, the number failing, the dollars, and examples. Setup, the file format, and the rules are in `references/stage-criteria.md`.

Failing a scored criterion is a data flag. It adds to airtime triage and can form a cluster in themes. It is not a grade on the deal or the rep.

## Round five additions

- **Single-deal dependence.** If the largest open in-period deal supplies half or more (`concentration.expected_single_deal_share`) of the Expected pipeline dollars, the takeaway names it and gives Expected without it.
- **Discussion-time threshold and outliers.** When one deal is half or more of open in-period dollars (`airtime.outlier_share_of_open`), the size threshold is set from the rest of the book, and the table says so.
- **Silent drops.** Data findings now cover open deals with a zero amount, likely duplicates (same name and amount), open deals typed to a lane with no quota, open deals with no type (with how many are past due), and deals named "renew" typed as new or expansion.
- **Last time's Commit.** The landing rate counts only Commit deals that closed or reached their close date, and flags a snapshot that showed deals open after they had closed.
- **Trend table.** Snapshots identical to the one before are left out and listed. Each row uses the win rate as of its date.

## Phase 3: stage rates, CRM-weighted, track record

- **Stage win rates** (`history.stage_rates`, needs `--snapshots`). Each deal counts once per stage, in the first snapshot where it sat in that stage while open. Only deals that have since closed count, so deals still open are left out and a stage needs `stage_rates.min_resolved` closed deals (5) to show a rate. Dollars use the amount the deal carries now. `expected_by_stage` is closed so far plus each open in-period deal at its stage rate, and is withheld, with the missing stages named, unless every stage holding open deals has a rate.
- **CRM-weighted** (`range.crm_weighted`). Closed so far plus each open in-period deal times the probability field, read as a percent when any value is above 1. Shown only when the field is filled on at least half of the open in-period deals. It reflects the system's configuration, not this team's results.
- **Track record** (`history.track_record`). For up to `track_record.max_periods` earlier periods (the prior calendar quarter, or a window of the same length), take the latest snapshot at least `min_days_before_end` days before the period ended, recompute floor, expected and upside as of that snapshot, and set them against what closed in the period from today's data. Average miss is shown only across `min_periods_for_bias` periods or more.

## Phase 4: creation need, hand-off, methodology gaps

- **Creation need** (`lookahead.creation_need`, needs `next_target`). Pipeline needed is target divided by the closed-history dollar win rate (the quota's single lane, or the lane mix of the open deals in the window; withheld when a lane in use has no rate). Still to create is that less the open dollars dated in the window. Deals at the median won size uses `history.min_closed_deals` won deals. Timing: the median days from created to closed on won deals in the history window gives a create-by date (window end less that median); weeks left from today give dollars and deals per week, and under one week the page says the cutoff has passed. Withheld when fewer than `history.min_closed_deals` won deals have both dates or the created date is after the close date on `history.max_created_after_close_share` or more of them.
- **Hand-off** (`handoff`). One row per discussed deal (max `handoff.max_deals`), with up to `handoff.max_questions` questions chosen by flag: no activity, no next step, close date pushed, Commit in an early stage, closing soon, late stage with no Commit call, Best Case, and each failed stage criterion.
- **Methodology gaps** (`stage_discipline.gaps`, `multi_gap`). Scored criteria with failures ranked by share of deals past the stage, and the count and dollars of deals failing two or more.
- **Fast cycle.** `fast_cycle_days` is the 25th percentile of won-deal cycles in the same set as the median, with `fast_create_by` the window end less that many days.

## Stage 32 additions

- **Chance of making the number** (`chance_of_target`): each open in-period deal is an independent Bernoulli draw at its lane's closed-history dollar win rate. Range from the Wilson 80% interval on that rate using the closed deal count, common random numbers, seed 2026, 20,000 simulations (`chance` block in `config/thresholds.json`). Rounded to the nearest 5%, shown as "under 5%" or "over 95%". Returns nothing when the target is out of reach, no deal is open, the number is met or the period is not in progress. Withheld with a reason (with the closed-deal counts) when a lane lacks history, when fewer than 3 open deals are in period, or when the target cannot be reached even if every other open deal closes once deals larger than anything won are left out (the reason then says the number is reachable only if those deals close). Deals with no amount are left out and counted. Not checked against past results.
- **Dominant deal in the discussion threshold:** the airtime outlier test ignores a deal that is at least `outlier_share_of_open` of open dollars or the single deal carrying at least half of Expected.
- **Win rates are unrounded** in the analysis, so Excel formulas tie to the review.
- **Lane mix fallback:** pipeline to create weights lanes by closed-won dollars when no deal is dated in the window, and the page says so.
- **Expected leaves out** any lane without usable history; the takeaway says so.
