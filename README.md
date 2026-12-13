# FundOrFlag

Every dollar has a receipt.

FundOrFlag recommends campaign ad allocations and records the evidence behind each decision.

Start with [the project reference](reference/README.md) before working on a task. Place the supplied CSVs, SQLite databases, campaign briefs, media, and JSON field guide in `dataset/`.

Follow the data tools, planner, evaluator, and dashboard in [the progress log](reference/PROGRESS.md).

## Run the data-tool tests

Use Python 3.11 or newer from the repository root. Set `FUNDORFLAG_DATASET` to the supplied checkout's `dataset/` directory to include the integration test, or leave it unset to run only the SQLite fixture tests.

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
$env:FUNDORFLAG_DATASET = 'C:\path\to\kickoff\dataset'
python -m unittest discover -s tests -v
```
