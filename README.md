# FundOrFlag

Every dollar has a receipt.

FundOrFlag recommends campaign ad allocations and records the evidence behind each decision.

Start with [the project reference](reference/README.md) before working on a task. Place the supplied CSVs, SQLite databases, campaign briefs, media, and JSON field guide in `dataset/`.

Follow the data tools, planner, evaluator, and dashboard in [the progress log](reference/PROGRESS.md).

## Reproduce the scored CSV

Install Python 3.11 or later and run `python -m pip install -e .` from the extracted solution directory. With the unchanged kickoff dataset available, run this command from that directory.

```powershell
python main.py --dataset "C:\path\to\kickoff\dataset"
```

The generated CSV is `output/scored/output.csv`. Add `--output-dir .` to write the CSV and run records at the root instead. The default mode is deterministic and offline. The packaged run made zero model calls and cost USD 0. The `traces/run.json` manifest binds the submitted CSV to the recorded traces and model usage.

## Generate the sample CSV

Install the package from the repository root, then use the supplied challenge dataset.

```powershell
python -m pip install -e .
$env:FUNDORFLAG_DATASET = 'C:\path\to\kickoff\dataset'
python scripts/run_sample.py
```

The sample run writes `output/samples/output.csv`, `case_traces.jsonl`, `model_usage.jsonl`, and `run.json`. It uses deterministic explanations by default and makes no model calls. The CSV is validated against the challenge field guide and contains one row per sample case.

For optional model-assisted explanations, export `OPENAI_API_KEY` and `FUNDORFLAG_MODEL` in your shell and run `python scripts/run_sample.py --mode openai --output-dir output/model-samples`. Set `FUNDORFLAG_INPUT_USD_PER_MILLION` and `FUNDORFLAG_OUTPUT_USD_PER_MILLION` if you want per-call estimated costs. Missing costs and unreported token counts are recorded as unknown. An unsuccessful model response leaves the verified deterministic explanation in place. Budget arithmetic and verification run locally. [OpenAI Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create)


## Render an opening test

The creative output includes original video timestamps and opening test recipes. Install the optional renderer and use the generated sample CSV to export the Starbucks Seattle variant.

```powershell
python -m pip install -e ".[render]"
python scripts/run_sample.py
python scripts/render_test_edit.py --case case_34 --output output/samples/case_34-opening-test.mp4
```

The renderer uses FFmpeg to trim original footage and keep the audio stream. The new MP4 is generated outside the dataset. [FFmpeg trim filter documentation](https://ffmpeg.org/ffmpeg-filters.html#trim)


## Review comparisons

Completed comparisons cite the delivered arms and report the qualifying outcome and secondary limit for each cohort. The reviewer checks audience, placement, offer, served copy, CTA, and media before granting credit to one change. Multi-delivery arms are pooled only when the assignment audit and measurements support it. Language checks compare the served copy with the recorded audience locale. Copy language detection covers the English, Spanish, Marathi, and Telugu patterns in the supplied catalog and can return unknown.

When a request names a benchmark extract, the review explains whether its offer, audience, placement, metric definition, and reporting window support a target. A mismatched peer creative can still supply an idea for a client test.

## Explain unallocated budget

For a positive rollout balance, the rationale shows the applicable cap or evidence hold and the next action. The matching case trace has a `budget_review` with all placement-level holds, supporting IDs, and recorded settlement dates. The evaluator rechecks the explanation against source evidence and the verified spend.

## Evaluate a run

Generate the scored development run and replay it against the source data.

```powershell
python scripts/run_all.py
python evaluation/main.py --run-dir output/scored --split scored
```

To replay the sample CSV, use `python evaluation/main.py --run-dir output/samples --split sample`. The evaluator writes `evaluation.md`, `usage_report.md`, and a filterable `dashboard.html` in the run's `evaluation/` folder. Open a case from the dashboard to inspect its placement decisions, calculations, limits, and source records. Evidence pages are available for runs with valid artifact checksums and cases without hard failures. The reported call, token, and cost totals are tied to the run's manifest. A failure exit leaves the reports available for debugging.

The offline development runs passed the local evaluator for all 37 sample and 500 scored cases. Requests for a single signed rollout block compare projected qualifying outcomes from the matching settled delivery and fund at most one full quote. Live model usage and the official HackerRank score are unverified.


## Build the animated dashboard

The dashboard, case evidence, and browser reports use a dark theme with a full-page Velaris backdrop when the optional React bundle is available. From the checkout, install Node.js 20.19+ or 22.12+ and run:

```powershell
npm ci --prefix app
npm run build --prefix app
python evaluation/main.py --run-dir output/scored --split scored
```

Open `output/scored/evaluation/dashboard.html` or load that report through the local preview. A static dark backdrop is available without the frontend build or WebGL support. The animation pauses offscreen and honors reduced-motion settings.

The Vite application is in `app/`. Reusable components reside in `app/components/ui/`, including `velaris.tsx`. The `ui` alias in `app/components.json` keeps shadcn-generated imports consistent. The Tailwind entry point is `app/styles/dashboard.css`. To add a shadcn component, run `npx shadcn@latest add <component>` from `app/`. [shadcn Vite setup](https://ui.shadcn.com/docs/installation/vite) ? [Tailwind Vite setup](https://tailwindcss.com/docs/installation/using-vite)

## Run the tests

After installing the package with Python 3.11 or newer, run the tests from the repository root. Set `FUNDORFLAG_DATASET` to include the official dataset integration tests.

```powershell
$env:FUNDORFLAG_DATASET = 'C:\path\to\kickoff\dataset'
python -m unittest discover -s tests -v
```
