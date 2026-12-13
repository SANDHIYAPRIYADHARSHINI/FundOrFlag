# Architecture

## Modules

| Path | Responsibility |
| --- | --- |
| `src/fundorflag/tools/` | Read briefs and scoped campaign evidence. Cache SQL results and send compact tables to the agent. |
| `src/fundorflag/engine/` | Join data, calculate metrics, enforce eligibility and caps, rank by lower confidence bound, and allocate deterministically. |
| `src/fundorflag/verifier/` | Check candidate plans and evidence deterministically. Allow one repair attempt, then recheck the entire plan. |
| `src/fundorflag/agent/` | Route tools, inspect creative assets, write explanations, and record provider, model, and input/output token counts per call. Python performs numerical calculations. |
| `src/fundorflag/features/` | Give each implemented feature its own module. |
| `src/fundorflag/io/` | Validate JSON and write the output CSV. |
| `evaluation/` | Evaluate evidence, reasoning, and decisions and generate case verdicts and usage reports. |
| `app/` | Host the dashboard and evidence explorer. |
| `scripts/` | Run sample cases, run the full dataset, and package the submission. |
| `tests/` | Cover data access, cutoff behavior, decision constraints, and stress cases. |

## Tool list

| Tool | Evidence or asset |
| --- | --- |
| `brief` | Campaign brief |
| `scope` | Case scope, ad eligibility, and limits |
| `deliveries` | Delivery reports |
| `outcomes` | Outcome reports |
| `secondary` | Secondary-metric reports |
| `ab_tests` | A/B test setup and results |
| `video_segments` | Video segment metrics |
| `creative_inspect` | Original creative and source timestamps |

## Data tools API

Construct `fundorflag.tools.Dataset(dataset_path)` as a context manager, then call `dataset.case(case_id, sample=True)` for a sample or omit `sample` for a scored case. `dataset.requests()` lists parsed requests in source order. The case object supplies `brief()`, `scope()`, `deliveries()`, `outcomes()`, `secondary()`, `ab_tests()`, `video_segments()`, and `creative_inspect(ad_id)`. Evidence records retain source IDs and can be projected with `dict(row)`.

The case object caches immutable SQL results for repeated tool calls. Pass `include_peers=True` for comparable-evidence candidates. Peer scopes are returned separately from client scopes. Outcome and secondary lookups return the latest snapshot known at the cutoff. Ad limits use the most recent effective record among rows published and in effect by the cutoff. A/B lookups require two visible arms, while reported outcomes can still be pending. The creative tool supplies original asset paths and timestamp evidence for later visual inspection.


## Data flow

1. Read the request, campaign brief, budget, constraints, and `as_of` cutoff.
2. Fetch scoped source data and filter reports by publication time. Keep original evidence identifiers with the records.
3. Run the Python engine to calculate metrics, rank options, and allocate within constraints. Pass compact results to the agent for qualitative recommendations and rationale.
4. Verify plans and evidence. When repair is needed, try once and reverify before writing.
5. Validate JSON fields, write `output.csv`, then evaluate one verdict per `case_id`. Aggregate provider and model usage into `evaluation/usage_report.md`, including calls, input and output tokens, totals, averages per request, and estimated cost.
6. Compare results for the 37 sample requests against `sample_output.csv` before running the 500-case file.

## Output schema

CSV column order follows the supplied specification.

| CSV column | Expected content |
| --- | --- |
| `case_id` | Case identifier |
| `allocations_json` | Funded ads, scopes, and amounts |
| `unallocated_budget_usd` | Remaining campaign budget in USD |
| `decision_metrics_json` | Metrics supporting the plan |
| `creative_recommendations_json` | Creative edits or test recommendations |
| `comparisons_json` | Comparison claims and supporting evidence |
| `evidence_refs_json` | Source IDs for cited evidence and numerical claims |
| `rationale` | Explanation of funding, rejected options, and evidence that could change the plan |

The supplied `dataset/output_json.md` defines the nested fields. JSON cells hold arrays of objects. Metric statuses distinguish settled values, pending results, unavailable data, partial windows, and forecasts. The output writer and verifier must implement these fields and validate case coverage.
