# Features

Tier 1 (must ship, scored):
1 Campaign budget planner. Which ads to fund, where, how much, within limits.
5 Creative analysis and repair. Video timeline, exact source clips with timestamps measured from the original video, proposed storyboard, optional test edit.
6 A/B experiment planner. What to test, what to hold fixed, which results change the plan; cost and timing when supplied. The test cost is NOT part of unallocated_budget_usd.
7 Comparison reviewer. Does the comparison support the claim (audience/placement/offer confounds, element-level credit only if isolated, language of copy AND audience setting)?
9 Evaluation and stress-test dashboard. Evidence, reasoning, decision checks; adversarial/misleading inputs; one verdict per case_id; token usage report.
4 "Unlock the budget". Why money is unallocated and what evidence would justify reconsidering.
3 Evidence explorer. Reports, calculations and reasons behind each fund/reject decision.

Tier 2 (if time):
2 "What if?" scenario planner. Recompute on changed budget/placement/constraint.
8 Plan revision history. How plans change as later reports arrive; preserve old plans and cutoffs.
12 Offer-consistency checker. Flags price/discount/eligibility/promise differences across languages and creative versions.

Tier 3 (stretch; needs inputs outside the dataset, so use clearly labeled MOCK data in `mock/`):
10 Campaign quote negotiator. Drafts counteroffers; checks replies against budget, timing, experiment requirements.
11 Spending in stages. Reserves later spend until agreed conditions are met by completed reports.

## Implementation checklist

| Feature | Tier | Status | Inputs needed | Acceptance criteria |
| --- | --- | --- | --- | --- |
| 1. Campaign budget planner | 1 | Verified on 37 samples and 500 scored development cases. Shared caps and signed indivisible rollout bookings are enforced. | Request, brief, eligible scopes, caps, delivery and outcome reports, secondary limit and reports | Recommend ads, placements, and amounts. The verifier accepts the split, all constraints, and the budget balance. |
| 5. Creative analysis and repair | 1 | Implemented. Decoded originals, served timelines, signed-clearance gates, and optional opening edits verified. | Original video, segment metrics, brief | Cite clip start and end times measured against the original media. Propose a storyboard and optionally a test edit. |
| 6. A/B experiment planner | 1 | Implemented and verified on signed slot quotes, cohort gates, and sample copy and video tests. | Brief, existing tests, experiment cost and timing if supplied | Identify the variable, controls, and decision threshold. Include supplied cost and timing and keep test cost outside unallocated budget. |
| 7. Comparison reviewer | 1 | Implemented. Reviewed 96 scored comparisons and 57 benchmark requests. | Compared creatives, audience settings, placements, offers, and reports or test records | Flag confounds and check both copy language and audience settings. Grant element-level credit only when isolated. |
| 9. Evaluation and stress-test dashboard | 1 | Implemented. The latest development run passed the local evaluator for all 37 samples and 500 scored cases. | Cases, outputs, source evidence, stress fixtures, usage logs | Check evidence, reasoning, and decisions under misleading inputs. Produce one verdict per case and a usage report. |
| 4. Unlock the budget | 1 | Implemented. Explains all 183 positive balances across both development runs. | Unallocated amount, binding constraints, missing evidence | Explain the gap and identify the evidence or permitted constraint change that would trigger reconsideration. |
| 3. Evidence explorer | 1 | Implemented with linked pages for all 537 development cases. | Plans, report IDs, calculations, decision reasons | Trace each fund or reject decision and reported number to the source records and calculations. |
| 2. Scenario planner | 2 | Pending | Base request and scenario overrides | Recompute and verify a plan under the changed budget, placement, or constraint. |
| 8. Plan revision history | 2 | Pending | Plans with cutoffs and later reports | Preserve earlier plans and show the changes supported by the later evidence. |
| 12. Offer-consistency checker | 2 | Pending | Creative versions, translations, and offer terms | Flag differences in price, discount, eligibility, or promise across versions and languages. |
| 10. Campaign quote negotiator | 3 | Pending | Clearly labeled mock quotes and replies, budget, timing, experiment requirements | Draft counteroffers and check replies against each supplied requirement. |
| 11. Spending in stages | 3 | Pending | Clearly labeled mock stage terms and completed reports | Keep later spend reserved until completed reports satisfy the agreed conditions. |
