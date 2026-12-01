# Stage exit criteria (opt-in)

Processes and methodologies differ, so this skill ships no criteria of its own. The user defines them once, they are saved, and the review checks them across the book. Without them the review uses the universal signals (activity, next step, close date, stage age) and says so on the page. Never require criteria to run a review.

## When to offer

The review prints one line saying criteria are not set up. Run setup only when the user asks, or says yes to the offer.

## Setup

1. **Resolve the methodology, stopping at the first hit:** the user names it; a default they confirmed earlier; the labels of the fields mapped in `extra_fields` (run `scripts/criteria.py propose`); ask. If nothing names one, use MEDDPICC and say so in one line. Blends are normal, so record every methodology in play.
2. **Find the criteria, in this order:**
   - A saved `crm-deal-updater` config, if the user has one. Its documented location is `~/.crm-deal-updater/config.json`. Ask before reading it, and import with `scripts/criteria.py import-updater`. Imported criteria carry text only, so they are listed and not scored until a test is attached. This import was written against that skill's documented config shape and has not been run against a real saved config.
   - What the CRM exposes (Salesforce Path guidance and validation rules). Not exercised in this skill's runs. HubSpot does not expose required stage fields, so ask.
   - Ask the user for each stage's exit criteria in their own words.
   - A drafted proposal from `scripts/criteria.py propose`, which matches methodology elements to mapped fields by label and suggests an early, middle, or late stage for each. Matching is on field names only. Say that.
3. **Show one table** of stage, criterion, origin (crm, proposed, rep), and the field test if there is one. The user corrects it, moves criteria between stages, and confirms.
4. **Mark confirmed.** A proposed criterion is scored only after the user confirms it (`"confirmed": true`). Anything from the CRM or written by the user counts as confirmed.
5. **Save** `criteria.json` beside the mapping and run `scripts/criteria.py validate`.

Changes later (a renamed stage, one criterion) are edits to the saved file, not a full re-run.

## What a test can be

A criterion can be scored across a book only when it points at a field. Tests: `filled`, `equals`, `in`, `min` (a number), and `max_age_days` (a date field). Fields: canonical ones such as `next_step`, `contacts_count`, `source`, or `extra.<name>` for a mapped methodology field. A criterion about what the customer said or did (pain confirmed, champion acting) has no field. Keep it in the file without a test. It is listed and never scored, and the deal-review skill checks it for the few deals chosen for discussion.

## How the check runs

- A deal is checked against the criteria of every stage it has passed, which means every stage earlier than its own. Its current stage is never checked.
- If a tested field is filled on too few of the deals that passed the stage, the criterion is reported as not maintained and no deal is flagged for it.
- A stage with no criteria is reported as having none. It is never shown as passing.
- Criteria that name a stage the data does not have are reported, so a renamed stage does not silently drop its criteria.
- A deal that fails a scored criterion carries that as a flag into airtime triage and the themes module.
