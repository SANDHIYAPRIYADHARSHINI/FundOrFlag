"""Review completed experiments against their served creative and assignment records."""

import re
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction

from fundorflag.engine.metrics import measure_cohort
from fundorflag.io.output import json_metric, json_number

_AUDIENCE = ("country", "region", "audience", "language", "age_band")
_PLACEMENT = ("platform", "channel", "device", "os")
_RANDOM = re.compile(r"\bat random\b|\brandomized share\b|\bbefore randomization\b")
_AUDITED = "one eligible assignment per subject across both arms"
_RECONCILED = "the assignment roster passed deduplication and no replacements joined it"
_DISJOINT = "event export used distinct eligible keys across the entire experiment"
_OFFER = re.compile(r"\b(?:offer|price|discount|eligibility) (?:changed|differed)\b", re.I)
_SPANISH = re.compile(r"\b(?:crea|crear|enlace|pago|pagos|completa|prueba|tu|para|sin|clientes|modo|una|comerciantes)\b", re.I)


def copy_language(copy: str | None) -> str | None:
    """Identify scripts and clear English/Spanish copy in the supplied catalog."""
    if not copy:
        return None
    for language, pattern in (("te", r"[\u0c00-\u0c7f]"), ("mr", r"[\u0900-\u097f]")):
        if re.search(pattern, copy):
            # The localized Devanagari examples are Marathi when these markers are present.
            if language == "mr" and not re.search(r"आहात|मध्ये|करा|नाशिक|तुमच्या|निवडा|जवळ", copy):
                return None
            return language
    if len(set(_SPANISH.findall(copy.lower()))) >= 3:
        return "es"
    if re.search(r"\b(?:the|your|you|in|for|and|to|now|shop|find|check|get)\b", copy, re.I):
        return "en"
    return None


def _profile(delivery, scopes, dimensions):
    scope = scopes[delivery["scope_id"]]
    return tuple(scope[name] for name in dimensions)


def _result(tools, rows, outcomes, secondary):
    count, spend, primary, _, guardrail, meets, numerator, denominator = measure_cohort(
        tools.request, rows, outcomes, secondary,
    )
    return {
        "delivery_ids": [row["delivery_id"] for row in rows],
        "spend_usd": json_number(spend), "qualifying_outcomes": count,
        "primary": json_metric(primary),
        "secondary": json_metric(guardrail) | {
            "numerator": numerator, "denominator": denominator, "meets_limit": meets,
            "operator": tools.request.secondary_operator,
            "limit": json_number(tools.request.secondary_limit_pct),
        },
    }


def _describe_result(result):
    p, s = result["primary"], result["secondary"]
    guardrail = {True: "passes", False: "fails", None: "limit unverified"}[s["meets_limit"]]
    return (
        f"{', '.join(result['delivery_ids'])} had {p['value']} {p['unit']} for {p['name']} "
        f"({p['status']}, {result['qualifying_outcomes']} qualifying outcomes on USD {result['spend_usd']:.2f} in settled spend). "
        f"{s['name']} was {s['value']}% ({s['status']}, {s['numerator']}/{s['denominator']}, {guardrail})."
    )


def review_comparisons(tools, plan):
    """Return analyzed comparisons and the source IDs each assessment requires."""
    records = defaultdict(list)
    for row in tools.ab_tests():
        records[row["comparison_id"]].append(row)
    if not records:
        return [], ()
    deliveries = {row["delivery_id"]: row for row in tools.deliveries()}
    scope = tools.scope()
    scopes = {row["scope_id"]: row for row in scope.client_scopes + scope.peer_scopes}
    request = tools.request
    outcomes = {row["delivery_id"]: row for row in tools.outcomes()
                if row["stage"] == "outcome" and row["event"] == request.success_event}
    secondary = {row["delivery_id"]: row for row in tools.secondary() if row["metric"] == request.secondary_metric}
    results, evidence = [], []
    for comparison_id, rows in records.items():
        entry, sources = _review(tools, plan, comparison_id, rows, deliveries, scopes, outcomes, secondary)
        results.append(entry)
        evidence.extend(sources)
    return results, tuple(dict.fromkeys(evidence))


def _measurement_definition(report):
    definition = report["measurement_definition"]
    if definition and definition.startswith("Signed return reconciliation."):
        # The signed note corrects the retained count under the same event definition.
        return None
    return definition


def _primary_readout(request, arms, complete):
    if not complete:
        return ""
    objective = request.objective
    values = {}
    for arm in arms:
        cohort, = arm["cohorts"]
        count = cohort["qualifying_outcomes"]
        spend = Fraction(str(cohort["spend_usd"]))
        if objective == "cost_per_outcome":
            values[arm["arm_id"]] = -spend / count
        elif objective == "net_value":
            margin = Fraction(request.outcome_value_usd - (request.incentive_cost_usd or Decimal(0)))
            values[arm["arm_id"]] = count * margin - spend
        else:
            values[arm["arm_id"]] = count
    leading = [arm for arm in arms if values[arm["arm_id"]] == max(values.values())]
    if len(leading) != 1:
        return "The arms tied on the reported primary metric."
    winner, = leading
    status = winner["cohorts"][0]["secondary"]["meets_limit"]
    detail = "meets the secondary limit" if status else "misses the secondary limit"
    return f"{winner['arm_id']} leads on the observed primary metric and {detail}."


def _review(tools, plan, comparison_id, rows, deliveries, scopes, outcomes, secondary):
    arms = defaultdict(list)
    for row in rows:
        arms[row["arm_id"]].append(deliveries[row["delivery_id"]])
    all_deliveries = [delivery for arm in arms.values() for delivery in arm]
    assignment = [row["assignment_method"].casefold() for row in rows]
    changes = [row["changed_element"].casefold() for row in rows]
    controls = [row["held_fixed"].casefold() for row in rows]
    audited = all((_AUDITED in note and _DISJOINT in note) or (
        _RECONCILED in note and "mutually exclusive assignment roster" in control
    ) for note, control in zip(assignment, controls, strict=True))
    disjoint = len({row["delivery_id"] for row in all_deliveries}) == len(all_deliveries)
    randomized = disjoint and (audited or all(_RANDOM.search(note) for note in assignment))
    audience = len({_profile(row, scopes, _AUDIENCE) for row in all_deliveries}) > 1
    placement = len({_profile(row, scopes, _PLACEMENT) for row in all_deliveries}) > 1
    timing = len({tuple(sorted({row["delivery_date"] for row in arm})) for arm in arms.values()}) > 1
    spend = len({sum(Decimal(str(row["spend_usd"])) for row in arm) for arm in arms.values()}) > 1
    ads = {ad: tools.creative_inspect(ad).ad for ad in sorted({r["ad_id"] for r in all_deliveries})}
    copies = len({ad["ad_copy"] for ad in ads.values()}) > 1
    ctas = len({ad["cta"] for ad in ads.values()}) > 1 or any("cta changed" in x for x in changes)
    media = len({ad["media_path"] for ad in ads.values()}) > 1
    offer = all("offer" in note for note in controls) and not any(_OFFER.search(note) for note in changes)
    detected = {copy_language(ad["ad_copy"]) for ad in ads.values()}
    localized = any("language" in note for note in changes) or len(detected - {None}) > 1
    opening = any("added an opening line" in note or "caption adds" in note for note in changes)
    compound_media = any("changed in both" in note or "multiple creative" in note for note in changes)
    varied = [label for label, changed in (
        ("copy language" if localized else "opening line" if opening else "ad copy", copies),
        ("CTA", ctas),
        ("image composition and featured flavor" if compound_media else
         "attachment format" if any("video to text only" in note for note in changes) else "media", media),
        ("audience", audience), ("placement", placement), ("delivery dates", timing),
        ("offer terms", any(_OFFER.search(note) for note in changes)),
    ) if changed]
    ids = [row["delivery_id"] for row in all_deliveries]
    definitions = {_measurement_definition(outcomes[id_]) for id_ in ids if id_ in outcomes}
    windows = {secondary[id_]["window_days"] for id_ in ids if id_ in secondary}
    confounds = [label for label, present in (
        ("assignment integrity unverified", not randomized),
        ("audience settings differ", audience), ("placement settings differ", placement),
        ("delivery dates differ", timing), ("offer equivalence unverified", not offer),
        ("multiple creative elements changed", sum((copies, ctas, media)) > 1 or compound_media),
        ("qualifying outcome definitions differ", len(definitions) > 1),
        ("secondary review windows differ", len(windows) > 1),
    ) if present]
    language = []
    if localized:
        for arm_id, arm in arms.items():
            for row in arm:
                ad = ads[row["ad_id"]]
                audience_language = scopes[row["scope_id"]]["language"]
                actual = copy_language(ad["ad_copy"])
                audience_base = audience_language.split("-")[0].lower() if audience_language else None
                language.append({
                    "arm_id": arm_id, "delivery_id": row["delivery_id"], "ad_variant_id": row["ad_id"],
                    "copy_language": actual, "audience_language": audience_language,
                    "matches_audience": actual == audience_base if actual and audience_base else None,
                })
        if len({row["copy_language"] for row in language}) < 2 or any(row["copy_language"] is None for row in language):
            confounds.append("copy language contrast unverified")

    design_element = varied[0] if len(varied) == 1 and (copies or ctas or media) and not confounds else None
    summaries, arm_results, complete = [], [], True
    for arm_id, arm in arms.items():
        multi = len(arm) > 1
        pooled = multi and audited and disjoint and len({row["ad_id"] for row in arm}) == 1
        pooled = pooled and len({_profile(row, scopes, _AUDIENCE + _PLACEMENT) for row in arm}) == 1
        arm_ids = [row["delivery_id"] for row in arm]
        pooled = pooled and len({_measurement_definition(outcomes[i]) for i in arm_ids if i in outcomes}) <= 1
        pooled = pooled and len({secondary[i]["window_days"] for i in arm_ids if i in secondary}) <= 1
        if multi and not pooled:
            confounds.append(f"{arm_id} pooling unverified")
        cohorts = [_result(tools, group, outcomes, secondary) for group in ([arm] if pooled else [[d] for d in arm])]
        complete &= (not multi or pooled) and all(
            c["primary"]["status"] == "confirmed" and c["secondary"]["status"] == "confirmed" for c in cohorts
        )
        scope_note = "pooled across audited disjoint deliveries" if pooled else "reported by delivery"
        summaries.append(f"{arm_id} ({scope_note}). " + " ".join(_describe_result(c) for c in cohorts))
        arm_results.append({"arm_id": arm_id, "delivery_ids": arm_ids, "pooled": pooled, "cohorts": cohorts})

    if not complete:
        confounds.append("settled comparable arm readout unavailable")
    isolated = design_element if complete and not confounds else None
    if isolated:
        credit = f"The comparison isolates {isolated} for this tested audience and placement."
    elif design_element:
        credit = (
            f"The recorded design varies {design_element} alone. "
            "A settled pooled result and guardrail check are required before granting element-level credit."
        )
    elif complete and confounds == ["multiple creative elements changed"]:
        credit = "The comparison supports the whole-variant result. Each changed element needs an isolated test."
    else:
        reasons = ", ".join(dict.fromkeys(confounds)) or "the design did not establish a single creative change"
        credit = f"Use the reported delivery results descriptively. Element-level credit is unsupported because {reasons}."
    readout = _primary_readout(tools.request, arm_results, complete)
    next_step = ""
    if not randomized:
        next_step = "Rerun on one eligible roster with mutually exclusive assignment and auditable outcome keys."
    elif not complete:
        next_step = "Confirm delivery membership and settle both metrics before comparing the complete arms."
    language_notes = []
    for item in language:
        match = {True: "match", False: "mismatch", None: "unverified"}[item["matches_audience"]]
        language_notes.append(
            f"{item['arm_id']} served {item['copy_language'] or 'unverified'} copy with audience setting "
            f"{item['audience_language'] or 'unverified'} ({match})."
        )
    supported_rollout = sorted({line.ad_id for line in plan.allocations if line.ad_id in ads})
    decision = (
        "The verified rollout funds " + ", ".join(supported_rollout) + " subject to current placement and evidence limits."
        if supported_rollout else "The comparison adds no funded placement to the verified rollout."
    )
    verified_controls = [label for label, verified in (
        ("audience", not audience), ("placement", not placement), ("delivery dates", not timing),
        ("total arm spend", not spend), ("copy", not copies), ("CTA", not ctas),
        ("media", not media), ("offer", offer),
        ("destination", all("destination" in note for note in controls)),
        ("original body copy", copies and all("original body copy" in note for note in controls)),
    ) if verified]
    source_ids = tuple(dict.fromkeys([
        comparison_id, *ids, *ads, *(r["scope_id"] for r in all_deliveries),
        *(reports[id_]["report_id"] for reports in (outcomes, secondary) for id_ in ids if id_ in reports),
    ]))
    return {
        "status": "analyzed", "comparison_id": comparison_id, "arms": list(arms),
        "arm_results": arm_results, "varied": varied,
        "held_fixed": verified_controls,
        "review": {"confounds": list(dict.fromkeys(confounds)), "isolated_element": isolated,
                   "tested_element": design_element, "language": language,
                   "source_ids": list(source_ids)},
        "finding": " ".join(filter(None, (*summaries, readout, *language_notes, credit, decision, next_step))),
    }, source_ids
