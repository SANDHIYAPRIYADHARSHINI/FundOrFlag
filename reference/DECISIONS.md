# Decisions

| Date | Branch | Decision | Reason |
| --- | --- | --- | --- |
| 2026-12-13 | `chore/00-scaffold` | Use a Python 3.11+ package under `src/` with `pyproject.toml`. | Establish package boundaries and support standard-library SQLite access. Add runtime dependencies alongside the features that need them. |
| 2026-12-13 | `chore/00-scaffold` | Reserve module paths and leave physical schema and challenge text pending. | The database structure and full brief need the supplied source materials. |
| 2026-12-13 | `docs/challenge-requirements` | Keep the project package layout in Git and stage the runnable solution under the challenge submission layout. | Preserve development paths while meeting the required ZIP root paths. |
