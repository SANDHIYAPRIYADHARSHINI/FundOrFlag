"""Allocate campaign spend within the request, scope, and variant ceilings."""

from collections import defaultdict
from decimal import ROUND_DOWN

from fundorflag.tools import CaseTools

from .metrics import build_candidates
from .models import Allocation, CENT, Plan, ZERO


def build_plan(tools: CaseTools) -> Plan:
    candidates = build_candidates(tools)
    ranked = sorted(
        (candidate for candidate in candidates if not candidate.blockers and candidate.score is not None),
        key=lambda candidate: (-candidate.score, candidate.scope_id, candidate.ad_id),
    )

    remaining = tools.request.budget_usd
    spent_by_scope = defaultdict(lambda: ZERO)
    allocations = []
    for candidate in ranked:
        if remaining < CENT:
            break
        ceilings = [remaining]
        if candidate.spend_ceiling_usd is not None:
            ceilings.append(candidate.spend_ceiling_usd)
        if candidate.scope_cap_usd is not None:
            ceilings.append(candidate.scope_cap_usd - spent_by_scope[candidate.scope_id])
        amount = min(ceilings).quantize(CENT, rounding=ROUND_DOWN)
        if amount <= ZERO:
            continue
        allocations.append(Allocation(candidate.ad_id, candidate.scope_id, amount))
        spent_by_scope[candidate.scope_id] += amount
        remaining -= amount

    evidence_ids = dict.fromkeys((tools.request.case_id,))
    for candidate in candidates:
        evidence_ids.update(dict.fromkeys(candidate.evidence_ids))
    return Plan(tools.request.case_id, tuple(allocations), remaining, candidates, tuple(evidence_ids))
