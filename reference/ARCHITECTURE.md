# Architecture

## Modules

| Path | Responsibility |
| --- | --- |
| `src/fundorflag/tools/` | Read briefs and scoped campaign evidence. Cache SQL results and send compact tables to the agent. |
| `src/fundorflag/engine/` | Join data, calculate metrics, enforce eligibility and caps, rank flexible spend by lower confidence bound, and select indivisible bookings using whole projected outcomes from the matched delivery. |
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


## Engine and verifier API

Use `fundorflag.verifier.verify_or_repair(case_tools)` to build a verified plan. The optional `proposed` argument validates an existing plan and rebuilds it from source evidence once if it fails. `verify_plan(case_tools, plan)` returns the individual violations.

The engine groups campaign deliveries by ad and scope. It sums the requested qualifying outcome and its associated spend, and checks the requested secondary metric using reviewed counts and the exact case operator. Candidate records include metrics, scope and ad caps, capacity, blockers, source IDs, and any expected settlement dates. Pending or partial evidence keeps funds on hold. Amounts use decimal arithmetic at cent precision, with ad capacity converted at the observed outcome rate and shared scope caps decremented across funded variants. When the request lists two variants under a dated shared cap, the allocator also tracks their combined spend across scopes. The verifier applies the latest effective revision and the exported rationale and evidence cite the request.

The allocator ranks on a one-sided 95% Poisson score lower bound. Cost and outcome objectives use the conservative outcomes-per-dollar rate. Net value applies the unit contribution after incentives and subtracts spend. The verifier reconstructs candidate metrics and checks eligibility, evidence IDs and cutoff, ad and scope caps, projected secondary limits, and total budget before output generation.


## Agent and CSV generation

`fundorflag.agent.run_case(case_tools)` builds a verified plan, prepares a structured row, and records evidence, placements, validation status, and explanation mode for the evaluator. The comparison reviewer checks completed test membership, served settings, copy, and recorded controls at cutoff. It reports exact delivery cohorts and pools only audited compatible batches. Numeric benchmark checks require comparable audience, placement, offer, metric definition, and review window. Benchmark evidence and comparison reviews also appear in the trace. Creative inspection produces served timelines, verified source clips, and storyboards. Experiment design evaluates dated quotes, separate post-rollout budget, enrollment, and readout timing. Passing a Responses API adapter enables an optional qualitative sentence on the verified plan without altering its structured fields.

`fundorflag.agent.batch.run_batch(..., sample=True)` writes the CSV, per-case JSONL traces, model usage JSONL, and a run manifest containing the CSV checksum. The CSV writer validates each field against the published layout, checks exact case coverage and budget reconciliation, and atomically replaces the file. Generated outputs are ignored by Git.


## Creative evidence and test edits

The creative tools measure the original video stream with PyAV and bind visually reviewed cases to source asset hashes. A reviewed cue only satisfies a signed video clearance when its sampled frame falls inside a report window for that ad and scope available at cutoff. Still-image cues are checked against the served original. The allocator and verifier withhold placements when their explicit current cue cannot be confirmed.

Reported segment intervals remain visible in the creative timeline, with out-of-bounds intervals marked. Source clips and storyboards are constrained to the measured original duration. The agent ranks candidate clip windows by CTA clicks per 100 playbacks and uses this signal to nominate edits for testing. The optional renderer replaces the opening with an equal-length clip and copies the original audio stream. Creative clearance and qualifying outcome evidence control current funding.


## Experiment planning

Experiment proposals use the request, the approved control placement, and creative or comparison evidence. They isolate a single change and state the primary improvement and secondary limit required to switch. Requests conditional on a measured zero use the newest eligible cohort for the named variant before recommending a test.

The planner reads test prices and enrollment from the active signed note when present. It computes the readout from the start date plus complete delivery days and review days. When multiple slots meet the budget, enrollment, and readout constraints, the planner favors the larger required sample. Experiment costs and any shortfall are reported with the proposal. The verified rollout balance is separate.


## Unallocated budget

The explanation uses the verified allocations to detect binding scope caps, ad limits, remaining capacity, request-level shared caps, and one-block restrictions. Ineligible placements and missing primary, secondary, or creative evidence have placement-specific actions. Use only settlement dates visible at cutoff and flag dates after the decision deadline. The CSV includes the short explanation. The trace records every action and supporting source ID, which the evaluator replays.

## Evaluation

`fundorflag.evaluation.evaluate_run(dataset_dir, run_dir, sample=...)` reads a generated run, checks artifact checksums and case coverage, and replays the evidence, decision metrics, and verified allocations at the original cutoff. It checks recorded arm membership and source-derived arm metrics, checks stated test prices against the remaining rollout balance, and screens for missing requested creative or experiment content. Creative source interpretation and nuanced prose claims can require human review.

The evaluator emits one verdict per expected case and writes a Markdown case report, a per-model usage report, and a filterable browser dashboard under the run directory's `evaluation/` folder. Each evaluated case without a hard failure links to a standalone page with the budget, placement calculations, limit checks, budget holds, comparisons, and cutoff-visible cited source records. The original generated CSV remains intact. The command exits with an error on hard failures or run integrity errors after writing the reports.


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

For an explicit whole-booking request, the verifier rechecks the effective signed block price, eligibility, budget, caps, and settled secondary rate. The evaluator replays each booking forecast from the quote and delivery and checks the selected block against eligible alternatives.

For an explicit Stripe routing audit with a fixed cohort, match the Spanish delivery and latest visible secondary report to the reconciler's handoff. The raw report remains pending. The decision row carries both endpoints and additional-misroute tolerance. Allocation and verification apply the worst-case numerator to the fixed denominator under the request limit.

The optional frontend build lives in `app/` and uses Vite, React, TypeScript, and Tailwind. Reusable shadcn components are in `app/components/ui/`. If the local bundle is available, evaluation copies it once beside the dashboard and mounts a fixed Velaris backdrop on the dashboard, evidence pages, and browser reports. The evidence and verdicts are rendered by Python, with a static gradient available without the bundle.
