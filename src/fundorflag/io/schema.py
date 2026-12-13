"""Validation for the challenge's eight-column output contract."""

from decimal import Decimal, InvalidOperation

from jsonschema import Draft202012Validator

COLUMNS = (
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
)


def _array(items: dict) -> dict:
    return {"type": "array", "items": items}


def _object(properties: dict, required: tuple[str, ...] | None = None) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties if required is None else required)}


_TEXT = {"type": "string", "minLength": 1}
_NULLABLE_TEXT = {"type": ["string", "null"], "minLength": 1}
_NUMBER = {"type": "number"}
_CURRENCY = {"type": "number", "minimum": 0}
_BOOL = {"type": "boolean"}
_NULLABLE_BOOL = {"type": ["boolean", "null"]}
_SCOPE = _object({"scope_id": _TEXT})
_PLACEMENT = {"ad_variant_id": _TEXT, "scope": _SCOPE}
_METRIC_FIELDS = {
    "name": _TEXT,
    "value": {"type": ["number", "null"]},
    "unit": _TEXT,
    "status": {"enum": ["confirmed", "pending", "unavailable", "partial_window", "projected"]},
}
_SECONDARY_FIELDS = _METRIC_FIELDS | {
    "operator": {"enum": ["<=", ">=", "<", ">", "=", "=="]},
    "limit": _NUMBER,
    "meets_limit": _NULLABLE_BOOL,
}
_STRINGS = _array(_TEXT)
_DECISION_METRIC = _object(
    _PLACEMENT | {
        "primary": _object(_METRIC_FIELDS),
        "secondary": _object(_SECONDARY_FIELDS),
        "spend_usd": _CURRENCY,
        "qualifying_outcomes": {"type": ["integer", "null"], "minimum": 0},
        "secondary_audit": _object({
            "delivery_id": _TEXT, "report_id": _TEXT,
            "cohort_size": {"type": "integer", "minimum": 1},
            **{name: {"type": "integer", "minimum": 0} for name in (
                "adjudicated", "unresolved", "observed_misroutes", "max_misroutes",
                "max_additional_misroutes",
            )},
            "best_rate_pct": {"type": "number", "minimum": 0, "maximum": 100},
            "worst_rate_pct": {"type": "number", "minimum": 0, "maximum": 100},
            "passes_worst_case": _BOOL,
        }),
        "booking_forecast": _object({
            "quote_id": _TEXT, "delivery_id": _NULLABLE_TEXT, "quoted_spend_usd": _CURRENCY,
            "projected_qualifying_outcomes": {"type": ["integer", "null"], "minimum": 0},
            "status": {"enum": ["projected", "unavailable"]},
            "eligible": _BOOL, "blockers": _STRINGS,
        }),
    },
    ("ad_variant_id", "scope", "primary", "secondary"),
)
_COMPARISON = _object(
    {
        "status": {"enum": ["analyzed", "proposed"]},
        "comparison_id": _NULLABLE_TEXT,
        "arms": _STRINGS | {"minItems": 2, "uniqueItems": True},
        "varied": _STRINGS,
        "held_fixed": _STRINGS,
        "finding": _TEXT,
        "arm_results": _array(_object({
            "arm_id": _TEXT, "delivery_ids": _STRINGS | {"minItems": 1, "uniqueItems": True},
            "pooled": _BOOL,
            "cohorts": _array(_object({
                "delivery_ids": _STRINGS | {"minItems": 1, "uniqueItems": True},
                "spend_usd": _CURRENCY,
                "qualifying_outcomes": {"type": ["integer", "null"], "minimum": 0},
                "primary": _object(_METRIC_FIELDS),
                "secondary": _object(_SECONDARY_FIELDS | {
                    "numerator": {"type": ["integer", "null"]},
                    "denominator": {"type": ["integer", "null"]},
                }),
            })) | {"minItems": 1},
        })),
        "review": _object({
            "confounds": _STRINGS, "isolated_element": _NULLABLE_TEXT,
            "tested_element": _NULLABLE_TEXT, "source_ids": _STRINGS,
            "language": _array(_object({
                "arm_id": _TEXT, "delivery_id": _TEXT, "ad_variant_id": _TEXT,
                "copy_language": _NULLABLE_TEXT, "audience_language": _NULLABLE_TEXT,
                "matches_audience": _NULLABLE_BOOL,
            })),
        }),
        "decision_rule": _TEXT,
        "estimated_cost_usd": _CURRENCY,
        "available_for_test_usd": _CURRENCY,
        "fits_budget": _BOOL,
        "fits_deadline": _NULLABLE_BOOL,
        "control": _object(_PLACEMENT),
        "treatment": _TEXT,
        "assignment": _TEXT,
        "approval": _TEXT,
        "feasibility": _TEXT,
        "result_deadline": _TEXT,
        "result_on": _NULLABLE_TEXT,
        "selected_option": _NULLABLE_TEXT,
        "budget_surplus_usd": _CURRENCY,
        "budget_shortfall_usd": _CURRENCY,
        "affordable_media_per_arm_usd": _CURRENCY,
        "test_options": _array(_object({
            "name": _TEXT, "source_id": _TEXT, "estimated_cost_usd": _CURRENCY,
            "available_for_test_usd": _CURRENCY, "fits_budget": _BOOL, "status": _TEXT,
        })) | {"minItems": 1},
    },
    ("status", "comparison_id", "arms", "varied", "held_fixed"),
) | {
    "if": {"properties": {"status": {"const": "analyzed"}}},
    "then": {"required": ["finding"], "properties": {"comparison_id": _TEXT}},
    "else": {"required": ["decision_rule"], "properties": {"comparison_id": {"type": "null"}}},
    "dependentRequired": {
        "estimated_cost_usd": ["available_for_test_usd", "fits_budget"],
        "available_for_test_usd": ["estimated_cost_usd", "fits_budget"],
        "fits_budget": ["estimated_cost_usd", "available_for_test_usd"],
    },
}

_MILLISECONDS = {"type": "integer", "minimum": 0}
_COUNT = {"type": "integer", "minimum": 0}
_CLIP = _object({
    "source_path": _TEXT, "start_ms": _MILLISECONDS, "end_ms": _MILLISECONDS,
    "observed_frame_ms": _MILLISECONDS, "observed_detail": _TEXT, "purpose": _TEXT,
}, ("source_path", "start_ms", "end_ms"))
_TIMELINE_WINDOW = _object({
    "source_id": _TEXT, "start_ms": _MILLISECONDS, "end_ms": _MILLISECONDS,
    "playbacks_at_start": _COUNT, "playbacks_at_end": _COUNT, "cta_clicks": {"type": ["integer", "null"], "minimum": 0},
    "cta_per_100_starts": {"type": ["number", "null"], "minimum": 0}, "within_original": _BOOL,
})

_SCHEMAS = {
    "allocations_json": _array(_object(_PLACEMENT | {"allocation_usd": {"type": "number", "exclusiveMinimum": 0}})),
    "decision_metrics_json": _array(_DECISION_METRIC),
    "creative_recommendations_json": _array(_object(
        {
            "ad_variant_id": _NULLABLE_TEXT, "element": _TEXT, "proposed_change": _TEXT,
            "reference": _NULLABLE_TEXT, "scope_id": _TEXT, "kind": _TEXT,
            "source_clip": _CLIP, "source_image": _object({"source_path": _TEXT, "observed_detail": _TEXT}),
            "storyboard": _array(_CLIP), "timeline": _array(_TIMELINE_WINDOW),
            "original_duration_ms": _MILLISECONDS, "delivery_id": _TEXT, "proposed_headline": _TEXT,
        },
        ("ad_variant_id", "element", "proposed_change"),
    )),
    "comparisons_json": _array(_COMPARISON),
    "evidence_refs_json": _array(_object({"source_id": _TEXT, "detail": _TEXT})),
}
VALIDATORS = {column: Draft202012Validator(schema) for column, schema in _SCHEMAS.items()}


def _money(value: object) -> Decimal:
    try:
        amount = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError("Expected a finite USD amount") from error
    if not amount.is_finite() or amount < 0 or (100 % amount.as_integer_ratio()[1]):
        raise ValueError("Expected a nonnegative USD amount at cent precision")
    return amount


def validate_row(row: dict, budget: Decimal) -> None:
    if set(row) != set(COLUMNS):
        raise ValueError("Output row does not have the published columns")
    for column in ("case_id", "rationale"):
        if not isinstance(row[column], str) or not row[column].strip():
            raise ValueError(f"{column} must contain text")
    for column, validator in VALIDATORS.items():
        error = next(validator.iter_errors(row[column]), None)
        if error is not None:
            raise ValueError(f"{row['case_id']} {column}{list(error.path)}: {error.message}")

    allocations = row["allocations_json"]
    placements = [(item["ad_variant_id"], item["scope"]["scope_id"]) for item in allocations]
    measured = {
        (item["ad_variant_id"], item["scope"]["scope_id"]): item
        for item in row["decision_metrics_json"]
    }
    if len(placements) != len(set(placements)):
        raise ValueError(f"{row['case_id']}: duplicate allocation placement")
    if len(measured) != len(row["decision_metrics_json"]):
        raise ValueError(f"{row['case_id']}: duplicate decision metric placement")
    if any(
        key not in measured or measured[key]["secondary"]["meets_limit"] is not True
        for key in placements
    ):
        raise ValueError(f"{row['case_id']}: each funded placement needs a verified secondary metric")
    sources = [ref["source_id"] for ref in row["evidence_refs_json"]]
    if row["case_id"] not in sources or len(sources) != len(set(sources)):
        raise ValueError(f"{row['case_id']}: missing request evidence or duplicate evidence ID")
    spent = sum((_money(item["allocation_usd"]) for item in allocations), Decimal(0))
    if spent + _money(row["unallocated_budget_usd"]) != budget:
        raise ValueError(f"{row['case_id']}: spend and unallocated budget do not reconcile")
