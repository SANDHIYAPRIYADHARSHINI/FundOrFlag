"""Write validated outputs and trace artifacts as UTF-8 with LF line endings."""

import csv
import json
from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from tempfile import NamedTemporaryFile

from .schema import COLUMNS, VALIDATORS, validate_row


@contextmanager
def atomic_text(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", prefix=f".{path.name}.",
        suffix=".tmp", dir=path.parent, delete=False,
    ) as stream:
        pending = Path(stream.name)
        try:
            yield stream
            stream.close()
            pending.replace(path)
        finally:
            stream.close()
            pending.unlink(missing_ok=True)


def compact_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def json_number(value: Decimal | int | None) -> int | float | None:
    if value is None or isinstance(value, int):
        return value
    return int(value) if value == value.to_integral_value() else float(value)


def json_metric(metric) -> dict:
    """Serialize the shared metric shape at the published display precision."""
    value = metric.value
    if isinstance(value, Decimal):
        value = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {"name": metric.name, "value": json_number(value), "unit": metric.unit, "status": metric.status}


def json_secondary_audit(audit) -> dict:
    return {
        "delivery_id": audit.delivery_id,
        "report_id": audit.report_id,
        "cohort_size": audit.cohort_size,
        "adjudicated": audit.adjudicated,
        "unresolved": audit.unresolved,
        "observed_misroutes": audit.observed_misroutes,
        "max_misroutes": audit.max_misroutes,
        "max_additional_misroutes": audit.max_additional_misroutes,
        "best_rate_pct": json_number(audit.best_rate_pct),
        "worst_rate_pct": json_number(audit.worst_rate_pct),
        "passes_worst_case": audit.passes,
    }


def write_output(path: Path, rows: list[dict], budgets: dict[str, Decimal]) -> None:
    """Validate exact case coverage and replace the output only on success."""
    case_ids = [row["case_id"] for row in rows]
    if len(case_ids) != len(budgets) or set(case_ids) != set(budgets):
        raise ValueError("Output does not have exactly one row per requested case")
    with atomic_text(path) as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            validate_row(row, budgets[row["case_id"]])
            encoded = {
                key: compact_json(value) if key in VALIDATORS else value for key, value in row.items()
            }
            writer.writerow(encoded)


def write_jsonl(path: Path, records: list[dict]) -> None:
    with atomic_text(path) as stream:
        for record in records:
            stream.write(compact_json(record) + "\n")
