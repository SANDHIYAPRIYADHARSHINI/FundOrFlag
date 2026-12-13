# Rules

- **Cutoff.** Exclude reports published after the case’s `as_of` cutoff from calculations, planning, comparisons, and citations. Explicitly test the cutoff when implementing the data tools.
- **Scope and eligibility.** Fund ads only in permitted scopes for the case. Respect campaign, audience, and placement restrictions from the supplied inputs.
- **Budget and caps.** Allocations plus `unallocated_budget_usd` must equal the case budget. Enforce all per-ad, per-scope, and request-level shared spend caps. Use only shared-cap revisions published and effective by the cutoff. Leave spending unallocated when the evidence fails to support it and identify what could change the plan.
- **Secondary constraint.** Verify the funded plan against the case’s secondary-metric limit using the metric definition in the supplied case data.
- **Creative clearance.** Apply explicit current placement approvals to the original asset and its recorded served window. Measure source clip bounds from the original video. Keep engagement evidence distinct from qualifying outcomes.
- **A/B credit.** Attribute a result to a creative element only when the comparison isolates that element. Specify what to test, what to hold fixed, and which result would change the plan. Include supplied test cost and timing. Exclude test cost from `unallocated_budget_usd`. When the request specifies a single indivisible rollout block, charge its full signed price and choose at most one block.
- **Language.** Check the language of the copy and the audience language setting independently. Surface mismatches in comparisons and check offer terms across creative versions where relevant.
- **Peer benchmarks.** Confirm that audience, placement, offer, and metric definitions support the comparison. Flag confounds and qualify claims when comparability is uncertain.
- **Evidence.** Trace every number in an output row to a source ID in `evidence_refs_json`. Verify that cited IDs exist and that dated evidence is available by `as_of`.
- **Deterministic calculations.** Python handles joins, arithmetic, caps, ranking, allocation, and verification. The LLM routes tools, inspects creatives, and writes explanations.
- **Release checks.** Validate every JSON cell against `output_json.md`. Compare the 37 sample cases with `sample_output.csv` before the 500-case run.
