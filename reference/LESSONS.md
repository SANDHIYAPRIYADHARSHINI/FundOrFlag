# Lessons

- 2026-12-13 · `chore/00-scaffold` · The workspace protects writes to `.git`. A Git write with escalation may run under a different Windows account than `git init`. Use a repository-scoped `safe.directory` exception for that invocation if ownership checking intervenes.
- 2026-12-13: The Python launcher found no interpreter in the scaffold workspace, and the Python 3.14 shim points to a missing executable. Verify a working Python 3.11+ interpreter before running the data tools.
- 2026-12-13: A catalog media field can contain multiple newline-separated carousel paths. Split before checking files. Brief names use brand slugs, so resolve them by the embedded campaign ID.
- 2026-12-13 — The dataset contains scope records for 537 distinct case IDs across the scored and sample inputs. Preserve the latest visible snapshot and its null or zero values. Limit publication and effective dates can differ. Tests run with portable Python 3.13 in the ignored workspace temp directory.
- 2026-12-13 — Compare secondary ratios before display rounding. A measured zero with a reviewed denominator is evidence. Missing data, zero reviewed denominator, and partial windows leave the limit unverified.
- 2026-12-13 — Lower-confidence-bound ranking changed two worked allocations with close observed costs. Case 06 split the same ad at $65 for scope_02 and $95 for scope_104 versus the worked $74 and $86. Case 22 used ad_99 for Colorado instead of ad_100 at the same $78. Both passed the caps, secondary limit, and budget checks.
- 2026-12-13 — Model usage must reflect actual responses. The offline sample run made zero calls. Mocked transport tests cover token capture and unreported usage on failure. Live model authentication remains untested.
- 2026-12-13 — Some scored requests state a dated shared cap for multiple ad variants in the question text. The evaluator found nine allocations above the active cap in the baseline. Fix request-level cap enforcement and rerun before submission.
