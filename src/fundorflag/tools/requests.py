"""Load request CSVs and campaign briefs by their source identifiers."""

import csv
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

_CAMPAIGN_ID = re.compile(r"^- \*\*Campaign ID\*\* \x60([^\x60]+)\x60[ \t]*$", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class Request:
    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: date | None
    budget_usd: Decimal
    objective: str
    success_event: str
    outcome_value_usd: Decimal | None
    incentive_cost_usd: Decimal | None
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: Decimal


@dataclass(frozen=True, slots=True)
class Brief:
    campaign_id: str
    source_path: str
    text: str


def _optional_money(value: str) -> Decimal | None:
    return Decimal(value) if value.strip() else None


def load_requests(path: Path) -> dict[str, Request]:
    requests = {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            request = Request(
                case_id=row["case_id"],
                campaign_id=row["campaign_id"],
                question=row["question"],
                as_of=date.fromisoformat(row["as_of"]),
                decision_deadline=(
                    date.fromisoformat(row["decision_deadline"])
                    if row["decision_deadline"].strip()
                    else None
                ),
                budget_usd=Decimal(row["budget_usd"]),
                objective=row["objective"],
                success_event=row["success_event"],
                outcome_value_usd=_optional_money(row["outcome_value_usd"]),
                incentive_cost_usd=_optional_money(row["incentive_cost_usd"]),
                secondary_metric=row["secondary_metric"],
                secondary_operator=row["secondary_operator"],
                secondary_limit_pct=Decimal(row["secondary_limit_pct"]),
            )
            if request.case_id in requests:
                raise ValueError(f"Duplicate case ID {request.case_id!r} in {path.name}")
            requests[request.case_id] = request
    return requests


def load_briefs(root: Path) -> dict[str, Brief]:
    briefs = {}
    for path in sorted((root / "campaign_briefs").glob("*.md")):
        text = path.read_text(encoding="utf-8-sig")
        matches = _CAMPAIGN_ID.findall(text)
        if len(matches) != 1 or matches[0] in briefs:
            raise ValueError(f"Missing, ambiguous, or duplicate campaign ID in {path.name}")
        campaign_id = matches[0]
        briefs[campaign_id] = Brief(campaign_id, path.relative_to(root).as_posix(), text)
    return briefs
