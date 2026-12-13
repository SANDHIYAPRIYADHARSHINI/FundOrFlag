# Lessons

- 2026-12-13 · `chore/00-scaffold` · The workspace protects writes to `.git`. A Git write with escalation may run under a different Windows account than `git init`. Use a repository-scoped `safe.directory` exception for that invocation if ownership checking intervenes.
- 2026-12-13: The Python launcher found no interpreter in the scaffold workspace, and the Python 3.14 shim points to a missing executable. Verify a working Python 3.11+ interpreter before running the data tools.
- 2026-12-13: A catalog media field can contain multiple newline-separated carousel paths. Split before checking files. Brief names use brand slugs, so resolve them by the embedded campaign ID.
