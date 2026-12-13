"""Read source evidence within a request's case, campaign, and cutoff."""

import sqlite3
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from .requests import Brief, Request, load_briefs, load_requests

Rows = tuple[sqlite3.Row, ...]

_DATABASES = (
    "ads",
    "case_scopes",
    "ad_limits",
    "delivery_report",
    "outcome_reports",
    "secondary_reports",
    "ab_tests",
    "video_segment_metrics",
)

_VISIBLE_DELIVERIES = """
WITH visible_deliveries AS (
    SELECT d.*, a.ad_source
    FROM delivery_report AS d
    JOIN ads AS a USING (ad_id)
    JOIN case_scopes AS s USING (scope_id)
    WHERE a.campaign_id = :campaign_id AND d.delivery_date <= :as_of
      AND (
          (s.case_id = :case_id AND a.ad_source = 'campaign')
          OR (:include_peers AND s.case_id IS NULL AND a.ad_source = 'peer')
      )
)
"""

_ACTIVE_LIMITS = """
WITH ranked_limits AS (
    SELECT l.limit_id, row_number() OVER (
        PARTITION BY l.scope_id, l.ad_id
        ORDER BY l.effective_on DESC, l.reported_on DESC, l.limit_id DESC
    ) AS position
    FROM ad_limits AS l
    JOIN case_scopes AS s USING (scope_id)
    JOIN ads AS a USING (ad_id)
    WHERE s.case_id = :case_id AND a.campaign_id = :campaign_id
      AND a.ad_source = 'campaign'
      AND l.reported_on <= :as_of AND l.effective_on <= :as_of
)
SELECT l.*
FROM ad_limits AS l JOIN ranked_limits AS r USING (limit_id)
WHERE r.position = 1
ORDER BY l.scope_id, l.ad_id
"""

# Only these declared schema identifiers are interpolated into SQL.
def _latest_snapshots(table: str, metric_column: str) -> str:
    return _VISIBLE_DELIVERIES + f"""
    , snapshots AS (
        SELECT r.report_id, row_number() OVER (
            PARTITION BY r.delivery_id, r.{metric_column}
            ORDER BY r.reported_on DESC, r.report_id DESC
        ) AS position
        FROM {table} AS r JOIN visible_deliveries USING (delivery_id)
        WHERE r.reported_on <= :as_of
    )
    SELECT r.*
    FROM {table} AS r JOIN snapshots AS s USING (report_id)
    WHERE s.position = 1
    ORDER BY r.delivery_id, r.{metric_column}
    """


_OUTCOMES = _latest_snapshots("outcome_reports", "event")
_SECONDARY = _latest_snapshots("secondary_reports", "metric")

_COMPARISONS = _VISIBLE_DELIVERIES + """
, visible_arms AS (
    SELECT t.*
    FROM ab_tests AS t JOIN visible_deliveries USING (delivery_id)
    WHERE t.reported_on <= :as_of
)
SELECT *
FROM visible_arms
WHERE comparison_id IN (
    SELECT comparison_id FROM visible_arms GROUP BY comparison_id
    HAVING count(DISTINCT arm_id) >= 2
)
ORDER BY comparison_id, arm_id, delivery_id
"""

_SEGMENTS = _VISIBLE_DELIVERIES + """
SELECT v.*
FROM video_segment_metrics AS v JOIN visible_deliveries AS d USING (delivery_id)
WHERE v.reported_on <= :as_of AND (:ad_id IS NULL OR d.ad_id = :ad_id)
ORDER BY v.delivery_id, v.segment_start_ms, v.segment_end_ms, v.segment_report_id
"""

_CREATIVE = _VISIBLE_DELIVERIES + """
SELECT *
FROM ads
WHERE ad_id = :ad_id AND campaign_id = :campaign_id
  AND (ad_source = 'campaign' OR ad_id IN (SELECT ad_id FROM visible_deliveries))
"""

_MEDIA_TYPES = {".jpg": "image/jpeg", ".mp4": "video/mp4"}


@dataclass(frozen=True, slots=True)
class ScopeEvidence:
    client_scopes: Rows
    peer_scopes: Rows
    active_ad_limits: Rows


@dataclass(frozen=True, slots=True)
class CreativeAsset:
    source_path: str
    media_type: str
    local_file: Path | None


@dataclass(frozen=True, slots=True)
class CreativeEvidence:
    ad: sqlite3.Row
    assets: tuple[CreativeAsset, ...]
    segments: Rows


class Dataset:
    """Open a supplied dataset read-only and reuse its connection across cases."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        paths = {name: self.root / f"{name}.sqlite" for name in _DATABASES}
        for path in paths.values():
            if not path.is_file():
                raise FileNotFoundError(f"Missing dataset database: {path}")

        connection = sqlite3.connect(":memory:", uri=True)
        try:
            connection.row_factory = sqlite3.Row
            for name, path in paths.items():
                connection.execute(f"ATTACH DATABASE ? AS {name}_db", (f"{path.as_uri()}?mode=ro",))
            connection.execute("PRAGMA query_only = ON")
        except BaseException:
            connection.close()
            raise
        self._connection = connection

    def __enter__(self) -> "Dataset":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def close(self) -> None:
        self._connection.close()

    @cached_property
    def _scored_requests(self) -> dict[str, Request]:
        return load_requests(self.root / "marketing_requests.csv")

    @cached_property
    def _sample_requests(self) -> dict[str, Request]:
        return load_requests(self.root / "sample_marketing_requests.csv")

    @cached_property
    def _briefs(self) -> dict[str, Brief]:
        return load_briefs(self.root)

    def requests(self, *, sample: bool = False) -> tuple[Request, ...]:
        """Return parsed requests in CSV order."""
        requests = self._sample_requests if sample else self._scored_requests
        return tuple(requests.values())

    def case(
        self, case_id: str, *, sample: bool = False, include_peers: bool = False
    ) -> "CaseTools":
        """Bind every tool call to one real request and its published cutoff."""
        requests = self._sample_requests if sample else self._scored_requests
        return CaseTools(self, requests[case_id], include_peers)


class CaseTools:
    """Case-bound lookups. Repeated calls reuse immutable rows within a case."""

    def __init__(self, dataset: Dataset, request: Request, include_peers: bool):
        self._dataset = dataset
        self._request = request
        self._parameters = {
            "case_id": request.case_id,
            "campaign_id": request.campaign_id,
            "as_of": request.as_of.isoformat(),
            "include_peers": include_peers,
        }
        self._query_cache: dict[tuple[str, str | None], Rows] = {}

    @property
    def request(self) -> Request:
        return self._request

    def _select(self, sql: str, ad_id: str | None = None) -> Rows:
        key = (sql, ad_id)
        if key not in self._query_cache:
            parameters = self._parameters | {"ad_id": ad_id}
            self._query_cache[key] = tuple(self._dataset._connection.execute(sql, parameters))
        return self._query_cache[key]

    def brief(self) -> Brief:
        return self._dataset._briefs[self.request.campaign_id]

    def scope(self) -> ScopeEvidence:
        """Return client eligibility and effective caps, with peer scopes kept separate."""
        client = self._select("SELECT * FROM case_scopes WHERE case_id = :case_id ORDER BY scope_id")
        peers = self._select(_VISIBLE_DELIVERIES + """
            SELECT *
            FROM case_scopes
            WHERE case_id IS NULL AND scope_id IN (SELECT scope_id FROM visible_deliveries)
            ORDER BY scope_id
            """)
        return ScopeEvidence(client, peers, self._select(_ACTIVE_LIMITS))

    def deliveries(self) -> Rows:
        """Return deliveries dated on or before the cutoff, including ineligible client scopes."""
        return self._select(_VISIBLE_DELIVERIES + "SELECT * FROM visible_deliveries ORDER BY delivery_id")

    def outcomes(self) -> Rows:
        """Return the latest visible snapshot per delivery and outcome event."""
        return self._select(_OUTCOMES)

    def secondary(self) -> Rows:
        """Return the latest visible snapshot per delivery and secondary metric."""
        return self._select(_SECONDARY)

    def ab_tests(self) -> Rows:
        """Return visible assignments for comparisons with at least two visible arms."""
        return self._select(_COMPARISONS)

    def video_segments(self) -> Rows:
        """Return dated engagement reports with bounds in original-video milliseconds."""
        return self._select(_SEGMENTS)

    def creative_inspect(self, ad_id: str) -> CreativeEvidence:
        """Locate scoped original creative files, copy, CTA, and timestamp evidence."""
        rows = self._select(_CREATIVE, ad_id)
        if not rows:
            raise KeyError(ad_id)
        ad = rows[0]
        paths = (path.strip() for path in ad["media_path"].splitlines())
        assets = tuple(self._creative_asset(path) for path in paths if path)
        return CreativeEvidence(ad, assets, self._select(_SEGMENTS, ad_id))

    def _creative_asset(self, source_path: str) -> CreativeAsset:
        root = self._dataset.root
        path = (root / source_path).resolve()
        if not path.is_relative_to(root / "media"):
            raise ValueError(f"Creative path leaves the dataset media directory: {source_path!r}")
        media_type = _MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")
        return CreativeAsset(source_path, media_type, path if path.is_file() else None)
