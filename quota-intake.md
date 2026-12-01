# Quota intake

Quota is asked for at the start of every run, unless the request or a quota file already gives it, and saved locally as `quota.json`. It is never read from the CRM, because CRM goal objects are often missing, stale, or set on a different basis than the one the team plans against.

## File shape

```json
{
  "quotas": [
    {
      "id": "q4-new-team",
      "label": "Q4 new business",
      "owner": null,
      "period": {"start": "2026-10-01", "end": "2026-12-31"},
      "includes": ["new"],
      "kind": "dollars",
      "target": 500000,
      "currency": "USD"
    },
    {
      "id": "q4-renewal-team",
      "label": "Q4 renewals",
      "owner": null,
      "period": {"start": "2026-10-01", "end": "2026-12-31"},
      "includes": ["renewal"],
      "kind": "retention_pct",
      "target": 92,
      "base": 1500000,
      "currency": "USD"
    }
  ]
}
```

- `owner`: `null` for a team quota, otherwise the rep's name exactly as it appears on the deals.
- `includes`: which deal categories count toward this quota. This is where the expansion question is answered: put `expansion` in the new quota, in the renewal quota, or in neither.
- A rep who has their own expansion target gets a second quota: `{"id": "q4-expansion-pat", "label": "Q4 expansion", "owner": null, "period": {...}, "includes": ["expansion"], "kind": "dollars", "target": 300000}`, with `expansion` left out of the new quota's `includes`. In a rep-mode run, set `owner` to that rep's name exactly as on the deals; with `null` the quota is a team quota and no gap is computed for one rep.
- `next_target`: optional, dollars only. The target for the window after `period`, used by the look-ahead for coverage. The look-ahead works without it.
- `kind`: `dollars`, or `retention_pct` with a `base` (the renewing dollars in the period). A retention target is converted to dollars as base times target. A retention quota takes no `next_target`: `quota.py validate` rejects one on a `retention_pct` quota. Leave the look-ahead coverage for it out and say so.

## Things to confirm, because they change the answer

- **Period.** Quarter, half, year, or a custom window. A fiscal year that is not the calendar year changes which closed deals count. Ask rather than assume calendar quarters, and label the assumption if the user does not say.
- **Basis.** Annual contract value versus total contract value versus bookings in period. The quota and the CRM Amount field must be on the same basis. If they are not, say so before showing a gap.
- **Credit.** Whether closed-won deals from earlier in the period count toward the gap. Normally yes.
- **Mid-period changes.** A quota raised or lowered during the period is a new record with its own dates, not an edit.

## Validation

`scripts/quota.py validate --file quota.json` rejects: an inverted period, a missing or non-positive target, an unknown category, a retention target with no base or without `renewal` in `includes`, a retention target that looks like dollars, a `next_target` that is not a positive dollar number or sits on a retention quota, and two quotas for the same owner with overlapping dates that count the same category (one deal would count twice). It warns on very short or very long periods and on dollar targets small enough to suggest a units mistake.

## When the user cannot say

Do not render. `render.py` and the exports require a quota file, and `analyze.py --text` without one prints only "No quota supplied. Gap analysis skipped." Say that gap analysis is skipped and ask for the quota. Never work out closed, open or expected figures by hand to fill the gap.
