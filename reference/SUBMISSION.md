# HackerRank submission requirements

Reviewed the supplied December 2026 kickoff checkout. The challenge's `README.md`, `AGENTS.md`, `SUBMISSION.md`, and `agent_trace_instructions.md` give the full requirements. The [problem statement](PROBLEM_BRIEF.md) and [data schema](DATA_SCHEMA.md) describe the agent contract and supplied inputs.

## Required root artifacts

| Artifact | Required contents |
| --- | --- |
| `output.csv` | Exactly 500 data rows covering the scored request IDs, in the published eight-column layout. Generate it through the solution API using the supplied kickoff inputs. Use UTF-8, LF line endings and compact, single-line JSON arrays of objects in each JSON cell. Use `[]` for empty arrays, `null` for pending or undefined values and numeric `0` for measured zero. Fix generation and rerun when checks fail. |
| `code.zip` | Runnable agent, tools, evaluator, prompts, dependency manifests, runtime configuration templates, solution README, scored agent traces, `evaluation/evaluation.md`, and `evaluation/usage_report.md`. Stage the solution in the challenge's `code/` layout with the two report files at those paths relative to the ZIP root. Keep the dependency environments, datasets, generated uploads, credentials, and unrelated files out of the archive. Verify it by extracting into a clean directory and checking reproducibility. |
| `chat_transcript.zip` | Exactly two root entries, `log.txt` and `agent-trace.zip`. Maintain the append-only local log beside `AGENTS.md`. Export completed coding sessions for this challenge, preserve structured traces where available, inspect staged exports for sensitive material, and document any omissions, unavailable exports, or redactions. Verify both archive levels. |

The solution README needs setup and run commands for the CSV and evaluator, comparison handling, and relevant costs or nondeterminism. Keep the three artifacts and local transcript staging out of Git. Manual browser and MCP-assisted uploads are both supported. Verify live slots and deadlines on the challenge page when preparing to upload.

## Scored run and evaluator

- Use the 37 sample requests and 37 worked plans to develop and check the solution. The full run covers 500 cases across 30 campaigns. Preserve the kickoff dataset and keep its header-only `dataset/output.csv` intact.
- Capture the scored agent's retrieval and decision traces for the full run. The evaluator checks the correct brief, scope, and cutoff, recomputes metrics from source evidence, evaluates creative and comparison claims and test feasibility, and verifies the final plan against the objective, eligibility, caps, budget, and secondary limit.
- Write one verdict per scored `case_id` with reasons and relevant steps to `evaluation/evaluation.md`. The four starter files under the supplied `code/` were empty. The evaluator and report generation need to be implemented.
- Generate `evaluation/usage_report.md` from the run that produced the submitted CSV. Include providers, models, calls, input and output tokens, totals, averages per request, estimated total cost, and estimated cost per request. Include per-model and aggregate totals for multiple models.

## Package from the FundOrFlag checkout

Install the project dependencies, then run `python scripts/package_zip.py --dataset <kickoff-dataset-path>`. The script runs the deterministic scored planner and evaluator, stages the runnable files, and writes `output.csv` and `code.zip` at the repository root. The generated CSV can be reproduced by extracting the ZIP and running the command in its README. Build the transcript archive separately from the reviewed development transcript and coding-session exports.
