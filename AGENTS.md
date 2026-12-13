# FundOrFlag project instructions

- Read all files in [reference/](reference/README.md) before work. Follow the branch and merge workflow specified by the project owner.
- Use the supplied HackerRank checkout as the authoritative challenge contract. See [submission requirements](reference/SUBMISSION.md) for the repository and archive layout.
- Keep one local, append-only UTF-8 `log.txt` with LF line endings beside this file. At session start record the timestamp, tool and model if available, repository, branch, worktree, and any parent agent. For each development turn record a dated entry with `User Prompt:`, `Agent Response Summary:`, `Actions:`, and `Context:`. Mark summaries, redactions, and any unavailable metadata. Preserve earlier entries.
- Keep kickoff inputs intact. Generate the scored CSV through the solution API. Keep logs, trace staging, and generated submission files out of Git.
