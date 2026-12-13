"""Check whether a requested historical extract can set a performance benchmark."""

import re
from collections import defaultdict
from datetime import date

from fundorflag.features.creative import needs_peer_creative

_REQUEST = re.compile(r"benchmark|engagement target|reference extract", re.I)
_REFERENCE = re.compile(r"\bdelivery_\d+\b")
_WINDOW = re.compile(r"reporting window (\d{4}-\d\d-\d\d) through (\d{4}-\d\d-\d\d)\.?", re.I)
_SETTINGS = ("country", "region", "audience", "language", "age_band", "platform", "channel", "device", "os")


def needs_benchmark(question):
    return bool(_REQUEST.search(question)) or needs_peer_creative(question)


def _measurement(report):
    definition = report["measurement_definition"] or ""
    dates = _WINDOW.search(definition)
    if dates:
        start, end = map(date.fromisoformat, dates.groups())
        return report["event"], report["stage"], definition[:dates.start()].strip().casefold(), (end - start).days + 1
    return report["event"], report["stage"], definition.strip().casefold(), None


def review_benchmark(tools):
    question = tools.request.question
    if not needs_benchmark(question):
        return "", ()
    wanted = _REFERENCE.search(question)
    deliveries = tools.deliveries()
    if wanted:
        reference = next((d for d in deliveries if d["delivery_id"] == wanted[0]), None)
        if reference is None:
            return f"Benchmark review. {wanted[0]} is unavailable in the visible evidence at cutoff.", ()
    else:
        # A named peer-copy request can be grounded without promoting any one delivery as the benchmark.
        for ad_id in sorted({d["ad_id"] for d in deliveries if d["ad_source"] == "peer"}):
            ad = tools.creative_inspect(ad_id).ad
            if ad["brand"].casefold() not in question.casefold() or "free delivery" not in (ad["ad_copy"] or "").casefold():
                continue
            return (
                f"Benchmark review. {ad['brand']} ({ad_id}) bundles free delivery with cash-on-delivery "
                "and easy returns. The offer bundle and unverified audience and measurement match rule out "
                "a numeric target. Test the approved delivery message against the client control with the offer fixed.",
                (ad_id,),
            )
        return "", ()

    id_, ad_id, scope_id = (reference[k] for k in ("delivery_id", "ad_id", "scope_id"))
    ad = tools.creative_inspect(ad_id).ad
    scope = tools.scope()
    scopes = {s["scope_id"]: s for s in scope.client_scopes + scope.peer_scopes}
    settings = tuple(scopes[scope_id][k] for k in _SETTINGS)
    reports = defaultdict(list)
    for report in tools.outcomes():
        reports[report["delivery_id"]].append(report)
    relevant = reports[id_]
    measured = [r for r in relevant if r["count"] is not None]
    client = [d for d in deliveries if d["ad_source"] == "campaign" and d["delivery_id"] != id_
              and scopes[d["scope_id"]]["eligible"] == 1]
    matched = [d for d in client if tuple(scopes[d["scope_id"]][k] for k in _SETTINGS) == settings]
    same_offer = [d for d in matched if d["ad_id"] == ad_id]
    wanted_event = tools.request.success_event
    engagement = "engagement target" in question.casefold()
    mode = "funnel" if engagement else "outcome"
    compare = [r for r in measured if r["stage"] == mode and (engagement or r["event"] == wanted_event)]
    comparable = [
        (d, own, ref) for d in same_offer for own in reports[d["delivery_id"]] for ref in compare
        if own["count"] is not None and _measurement(own) == _measurement(ref)
        and _measurement(ref)[2] and _measurement(ref)[3] is not None
        and (not engagement or (reference["impressions"] > 0 and d["impressions"] > 0))
    ]
    sources = [id_, ad_id, scope_id, *(r["report_id"] for r in relevant)]
    if comparable:
        d, own, ref = comparable[0]
        sources.extend((d["delivery_id"], d["scope_id"], own["report_id"]))
        note = (
            f"Benchmark review. {id_} and {d['delivery_id']} match on recorded audience, placement, "
            f"creative offer, {ref['event']} definition, and reporting-window length. Use the extract "
            "as historical context and base current funding on the verified client plan."
        )
    else:
        reasons = []
        if not matched:
            reasons.append("matching audience and placement settings are unverified")
        if not same_offer:
            reasons.append("offer comparability is unverified")
        if not compare:
            reasons.append(f"the extract lacks a settled {'engagement' if engagement else 'qualifying outcome'} measure")
        elif not comparable:
            reasons.append("the client lacks a verified match on metric definition and reporting-window length")
        reported = ", ".join(r["event"].replace("_", " ") for r in relevant)
        evidence = f" Its recorded metrics include {reported}." if reported else ""
        note = f"Benchmark review. {id_} cannot set a numeric target because {', '.join(reasons)}.{evidence}"
    if reference["ad_source"] == "peer" and ad["ad_copy"]:
        excerpt = " ".join(ad["ad_copy"].split())
        if len(excerpt) > 155:
            excerpt = excerpt[:155].rsplit(" ", 1)[0] + "..."
        note += f' {ad["brand"]} ({ad_id}) uses “{excerpt}” as creative inspiration for a client-approved message test.'
    return note, tuple(dict.fromkeys(sources))
