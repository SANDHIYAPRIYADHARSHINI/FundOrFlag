# Data schema

**Pending database inspection on `feat/01-data-tools`.** Confirm physical database filenames, table names, columns, types, primary keys, cardinality, nullability, publication timestamps, and join paths from the supplied files.

| Expected dataset entity | Inspection focus |
| --- | --- |
| `case_scopes` | Case-to-scope mapping and eligibility fields |
| `ad_limits` | Ad and scope spend caps, units, and cap granularity |
| `ads` | Ad identifiers, creative metadata, and original media paths |
| `delivery_report` | Delivery grain, spend, placement, and publication time |
| `outcome_reports` | Outcome grain, metric fields, and publication time |
| `secondary_reports` | Secondary metric definitions, units, and publication time |
| `ab_tests` | Variant identifiers, controls, measured results, and publication time |
| `video_segment_metrics` | Original media identifiers, segment timestamps, and metric grain |

Check the roles and actual join cardinality of `ad_id`, `scope_id`, `case_id`, and `campaign_id`. Also inspect the request and output CSV headers, campaign brief lookup, media layout, and `output_json.md`.
