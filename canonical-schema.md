# Canonical deal schema

Every CRM is mapped into this shape by `scripts/normalize.py`. All later steps read only this shape.

| Field | Required | Notes |
|---|---|---|
| `deal_id` | yes | String. Duplicates are flagged and skipped in snapshots. |
| `name` | yes | |
| `owner` | yes | Display name where the CRM provides one, otherwise the id |
| `stage` | yes | Label after `stage_map`. `stage_order` is the position in the sales process, used to tell advance from regress. |
| `status` | derived | `open`, `won`, `lost`, or `unknown`. `unknown` is reported, never defaulted. |
| `category` | derived | `new`, `expansion`, `renewal`, or null when no rule matches |
| `amount` | yes | The analysis amount: the home-currency amount when mapped, otherwise the raw amount. `amount_raw` keeps the original. |
| `close_date` | yes | ISO date |
| `created_date`, `closed_date` | optional | `closed_date` falls back to `close_date` for won or lost deals and says so in `closed_date_source` |
| `forecast_category` | optional | The rep's call, as the CRM stores it |
| `last_activity_date`, `last_inbound_date` | optional | Inbound-only recency is more trustworthy than any-activity recency, because outbound and automated activity move the any-activity date |
| `next_step`, `next_step_date` | optional | |
| `stage_entered_date` | optional | When the CRM has it. Snapshots track it otherwise. |
| `source`, `currency`, `contacts_count`, `account`, `lost_reason`, `probability`, `pipeline` | optional | |
| `extra` | optional | Free mapping for qualification or methodology fields, keyed by whatever name the user chooses |

## Issue flags written on each deal

`missing_amount`, `zero_amount`, `negative_amount`, `missing_close_date`, `past_due`, `missing_owner`, `unmapped_stage:<value>`, `unmapped_category`, `category_defaulted`, `unknown_status`, `missing_deal_id`, and parse problems such as `unparseable_date:<field>`, `ambiguous_date_format:<field>`, `unparseable_amount:<field>`, `ambiguous_number_format:<field>`.

Flags describe the record. They are not scores.

## Counts that are easy to get wrong

- A blank amount and a zero amount are different findings. Both are shown. Neither is treated as a small deal.
- Contact counts measure whether contact records were created, not whether the deal is threaded. Treat them as a hygiene input only.
- Any-activity dates overstate engagement. Prefer inbound or completed-meeting dates when the CRM offers them.
