# Weekly snapshots

A scheduled run starts in a fresh session each time. It keeps nothing from this conversation, so everything it needs has to be in the task text or in the snapshot folder. Offer this once, after the first review, and create it only after the user approves the exact task.

## When to offer it

- The source is a live CRM connector. A pasted or attached forecast cannot be pulled again on a schedule.
- The snapshot folder is reachable later: Google Drive (the user chose it in Step 4), or a linked local folder on a computer that is on. If neither is true, say the scheduled run could not save its snapshot, and do not offer it.
- The mapping is finished and `mapping.json` is in the `config` subfolder of the snapshot folder.

## What the scheduled run does

It runs Steps 3 and 4 only. It pulls the full open book and the closed deals, normalizes them, checks the control totals, saves the snapshot with `scripts/snapshot.py save`, and stops. It does not need a quota and does not write a review. It reports one line: the date, open deals, open dollars, and anything the quality report flagged. If the control totals do not match, it saves nothing and says so.

It never writes to the CRM. It never defaults untyped deals. If the quality report prints a STOP AND ASK, it still saves the snapshot, because the snapshot stores the book as pulled, and it names the question in its one-line report.

## Task text to propose

Show the user this, filled in, before creating anything:

> Weekly pipeline snapshot. Use the pipeline-review skill. Source: <CRM name and connector>. Snapshot folder: <local folder or Drive folder name>. Read `config/mapping.json` from that folder. Pull the full open book and closed deals for the last 12 months, run `normalize.py` and confirm the control totals match, then run `snapshot.py save` for today's date. Do not run a review, do not ask for a quota, and do not write to the CRM. Reply with one line: date, open deals, open dollars, and any quality warnings. If the control totals do not match, save nothing and say why.

Default cadence: weekly, early morning in the user's time zone. Ask the day. Avoid the top of the hour.

## After creating it

Say in one sentence what it will do and when, and that it appears in their scheduled tasks. Say which approval setting it got, as the scheduling tool reports it. Remind the user that history-based checks start to fill in after the second snapshot and become useful after several.


## When the history checks start working

Most of the history-based checks need several snapshots. Pushes and last-time Commit outcomes start with the second. The trend table needs 3. The slippage adjustment needs a snapshot at least 21 days old and 8 deals from it with an outcome. Commit landing across history needs at least two snapshots and 5 Commit deals that have reached their close date. A stage win rate needs 5 deals that passed through the stage and have since closed. Track record needs a snapshot taken at least 14 days before the end of an earlier period, so a user who starts mid-quarter sees none until the next quarter, and needs two periods before it says whether Expected runs high or low. Until a threshold is met the page says what is missing, so do not promise a user a given figure by a given date. Offer a weekly scheduled snapshot once, after the first review, and only when the source is a live CRM connector and the snapshots live somewhere a later session can reach (Drive, or a linked local folder). A pasted forecast cannot be scheduled: say so and suggest saving a snapshot each time it is re-run. Follow `references/scheduled-snapshots.md`. Show the user the exact task, wait for approval, and never create it unasked.
