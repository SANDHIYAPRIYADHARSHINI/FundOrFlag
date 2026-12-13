# Decisions

| Date | Branch | Decision | Reason |
| --- | --- | --- | --- |
| 2026-12-13 | `chore/00-scaffold` | Use a Python 3.11+ package under `src/` with `pyproject.toml`. | Establish package boundaries and support standard-library SQLite access. Add runtime dependencies alongside the features that need them. |
| 2026-12-13 | `chore/00-scaffold` | Reserve module paths and leave physical schema and challenge text pending. | The database structure and full brief need the supplied source materials. |
| 2026-12-13 | `docs/challenge-requirements` | Keep the project package layout in Git and stage the runnable solution under the challenge submission layout. | Preserve development paths while meeting the required ZIP root paths. |
| 2026-12-13 | `feat/01-data-tools-implementation` | Use read-only attached SQLite databases and case-bound caches. Make peer retrieval opt-in. | Preserve the supplied inputs, enforce a single cutoff, and keep peer evidence out of the default allocation inputs. |
| 2026-12-13 | `feat/02-engine` | Rank placements with a one-sided 95% Poisson score lower bound on qualifying outcomes per dollar. For net value, convert the bound using outcome value less incentive cost. | Prefer placements with stronger evidence when observed efficiencies are close, and fund net-value placements only when the conservative estimate remains positive. |
| 2026-12-13 | `feat/02-engine` | Require each funded placement to clear its secondary limit using complete local evidence. Account for remaining capacity with the observed outcome rate and floor spend to cents. | Prevent a passing placement from masking an unverified or failing one, and preserve both monetary and fulfillment ceilings. |
| 2026-12-13 | `feat/03-agent-and-output` | Keep model mode explicit. Treat model text as an optional qualitative addition to a verified deterministic row. | Offline runs are reproducible and model calls cannot modify placements, metrics, or budgets. |
| 2026-12-13 | `feat/04-evaluator` | Replay case evidence and record separate pass, review, and failure verdicts. Bind the CSV, trace, and usage files to the run manifest with SHA-256. | Keep unsupported creative or experiment coverage visible and identify hard violations without depending on the agent trace verdict. |
| 2026-12-13 | `fix/request-shared-ad-caps` | Parse the dated shared cap in the request and constrain the combined spend on its named variants across scopes. | Use the latest revision available at cutoff and preserve the existing ranking and local caps. |
