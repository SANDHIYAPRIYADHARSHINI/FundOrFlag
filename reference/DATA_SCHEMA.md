# Data schema

Inspected the supplied HackerRank Orchestrate December 2026 checkout on 2026-12-13. Its `dataset/` contains eight SQLite databases, four CSVs, the JSON field guide, 30 campaign briefs, and 88 media files. All eight databases passed SQLite `quick_check`. Each SQLite filename below has one table with the same stem.

`?` marks a nullable column. Column types are listed as declared in SQLite.

| Database | Rows | Keys and columns |
| --- | ---: | --- |
| `case_scopes.sqlite` | 1,239 | TEXT `scope_id` (PK), `case_id?`, `country`, `region?`, `audience`, `platform`, `channel`, `device?`, `os?`, `language?`, `age_band?`; INTEGER `eligible?`; REAL `max_spend_usd?`. |
| `ad_limits.sqlite` | 792 | TEXT `limit_id` (PK), `scope_id`, `ad_id`, `effective_on`, `reported_on`, `reason`; REAL `max_spend_usd?`; INTEGER `remaining_capacity?`. At least one cap is present. |
| `ads.sqlite` | 221 | TEXT `ad_id` (PK), `campaign_id`, `ad_copy?`, `cta?`, `media_path`, `ad_source`, `brand`. `ad_source` is `campaign` or `peer`. |
| `delivery_report.sqlite` | 2,155 | TEXT `delivery_id` (PK), `scope_id`, `delivery_date`, `ad_id`; INTEGER `impressions`, `clicks`, `interactions?`, `video_starts?`; REAL `spend_usd`. |
| `outcome_reports.sqlite` | 4,571 | TEXT `report_id` (PK), `delivery_id`, `event`, `stage`, `reported_on`, `settles_on?`, `measurement_definition?`; INTEGER `count?`. Unique on `(delivery_id, event, reported_on)`. |
| `secondary_reports.sqlite` | 2,193 | TEXT `report_id` (PK), `delivery_id`, `metric`, `reported_on`, `settles_on?`; INTEGER `numerator?`, `denominator?`, `window_days`. Unique on `(delivery_id, metric, reported_on)`. |
| `ab_tests.sqlite` | 210 | TEXT `comparison_id`, `arm_id`, `delivery_id` (composite PK), `assignment_method`, `changed_element`, `held_fixed`, `reported_on`. |
| `video_segment_metrics.sqlite` | 594 | TEXT `segment_report_id` (PK), `delivery_id`, `reported_on`; INTEGER `segment_start_ms`, `segment_end_ms`, `playbacks_at_start`, `playbacks_at_end`, `cta_clicks?`. |

## Joins and cutoff fields

- Join a request to its case scopes on `case_id`, then to deliveries on `scope_id`. There are 726 eligible and 468 ineligible client scopes, plus 45 peer scopes with null case, eligibility, and cap fields.
- Join deliveries to the ad catalog on `ad_id`. Use the request and ad catalog's `campaign_id` to constrain campaign context, including peers mapped to the client campaign.
- Join limits on both `scope_id` and `ad_id`. Keep `reported_on` and `effective_on` separate. An announced limit can take effect later.
- Join outcome, secondary, A/B arm membership, and video segment rows to a delivery on `delivery_id`. Keep separate report collections to avoid multiplying delivery metrics across report types. The inspected delivery and limit references, and all four tables' delivery references, resolved.
- Delivery records provide `delivery_date`. Limits, outcomes, secondary reports, A/B rows, and segment reports provide `reported_on`. Filter evidence by the case's `as_of`; an outcome or secondary group can have multiple dated snapshots. For pending outcome or secondary rows, a nonnull `settles_on` comes with a null outcome count or secondary numerator.
- Group A/B rows by `comparison_id`, then `arm_id`. The supplied data has 98 comparisons and 196 arms. Retrieve arm outcome evidence through each linked delivery and apply the same cutoff.
- Video timestamps are milliseconds from the start of the original linked video.

## CSV, brief, and creative lookup

- Request CSVs use the same fields: `case_id`, `campaign_id`, `question`, `as_of`, `decision_deadline`, `budget_usd`, `objective`, `success_event`, `outcome_value_usd`, `incentive_cost_usd`, `secondary_metric`, `secondary_operator`, `secondary_limit_pct`. The scored file has 500 unique cases across 30 campaigns. The 37 sample request IDs match the 37 sample output IDs.
- The supplied `output.csv` is header-only. It and `sample_output.csv` have the eight columns listed in [Architecture](ARCHITECTURE.md). `output_json.md` documents that every JSON cell is an array of objects and distinguishes an unavailable value from a measured zero.
- Index the briefs by the embedded `Campaign ID` field. Brief filenames use brand slugs. There is one supplied brief for each of the 30 campaign IDs.
- `ads.media_path` contains zero or more newline-separated paths relative to the dataset root. The 88 distinct referenced assets all resolve after splitting carousel entries, including 60 JPEGs and 28 MP4s.
