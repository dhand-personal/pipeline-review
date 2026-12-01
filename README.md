# Pipeline Review

A Claude Skill that runs a pipeline review around one question: will the number be made, and what decides it. It does not start from a list of deals. Deals show up only as evidence for the answer. It works for a rep reviewing their own book or a first-line manager rolling up a team.

## What it does

- Asks for the quota every run (period, new business and renewal targets, how expansion counts). It never reads the quota from the CRM.
- Shows the result as a range: closed so far, a floor, an expected figure and an upside, with what has to be true for the number to be made.
- Compares against saved snapshots to show what changed, how the forecast has moved, how much of Commit actually closed, win rates by stage, and how past forecasts landed.
- Lists the few deals that decide the period, with questions for the discussion.
- Keeps new business, expansion and renewal separate. It never merges them.
- Withholds a figure when the history is too thin, and says why. It does not fall back on assumed win rates.
- Reports data problems once, at book level (past-due close dates, deals with no usable Type, a sparse forecast field).
- Exports to Excel (live formulas and input cells), Word and PowerPoint when asked.
- Reads only. It never writes to your CRM.

## When nobody can answer

A scheduled or one-shot run has no one to ask, so it goes ahead on written defaults and lists every one under "Assumptions I made". If 20 percent or more of open deals have no usable Type, it excludes them and marks the review provisional rather than guessing a lane. A run with no quota stops after saying gap analysis is skipped.

## Supported sources

Salesforce, HubSpot, Pipedrive, or a pasted or exported CSV or Excel file. Presets for each are in `config/presets/`. Treat a preset as a starting point to verify against your own account.

## Requirements

- Claude with skills enabled (Claude Code or the Claude apps).
- Python 3. The scripts use the standard library.
- `openpyxl` for the Excel export, `python-docx` for Word and `python-pptx` for PowerPoint. Only needed if you ask for those files.
- A CRM connector for live pulls, or an export you paste or attach. Optional.
- Optional companion skills, not in this repo: `deal-review` (one deal in depth), `crm-deal-updater` (CRM changes, only on request) and `unified-communication` (account history for the deals chosen for discussion).

## Read this before you rely on it

- **Tested on a dev org and on exports.** It was built and tested against Salesforce and HubSpot dev orgs and exported files. It has not been run against a production book.
- **The chance of making the number is a model, not a track record.** It is not calibrated against past results, and the review says so on the line. It is withheld when there are too few closed deals, fewer than three open deals in the period, or one deal larger than anything won.
- **Not run against live systems:** the Pipedrive preset, importing criteria from a crm-deal-updater config, reading Salesforce Path, and the fallback stage order for a CSV with no probability column.
- Stage exit criteria are opt-in and not shipped. Without a saved file, the review says so.

## Structure

```
pipeline-review/
  SKILL.md          the instructions Claude follows
  scripts/          normalize, snapshot, analyze, render and the three exporters
  config/           thresholds and CRM presets
  references/       data problems, quota intake, output templates, analysis definitions
  tests/run.py      134 checks, no network or CRM needed
  LICENSE
  README.md
```

Run the checks with `python3 tests/run.py`.

## Installation

Clone or download this repo into your skills folder as `pipeline-review`, for example `~/.claude/skills/pipeline-review/` for Claude Code. For the Claude apps, use the packaged `pipeline-review.skill` file from the Releases page where your plan accepts custom skills. Then ask for a pipeline review, a forecast review, the gap to quota, or what changed in the pipeline. The full run order is in `SKILL.md`.

## License

MIT. See `LICENSE`.
