"""SQLite results store for Cbench benchmark data."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Generator


@dataclass
class ParseResult:
    cluster: str
    testset: str
    ident: str
    jobname: str
    benchmark: str
    numprocs: int
    ppn: int
    numnodes: int
    status: str
    status_detail: str = ""
    metrics: dict[str, float] = field(default_factory=dict)
    metric_units: dict[str, str] = field(default_factory=dict)
    parsed_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.parsed_at is None:
            self.parsed_at = datetime.now(timezone.utc)


_DDL = """
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    cluster     TEXT    NOT NULL,
    testset     TEXT    NOT NULL,
    ident       TEXT    NOT NULL,
    jobname     TEXT    NOT NULL,
    benchmark   TEXT    NOT NULL,
    numprocs    INTEGER NOT NULL,
    ppn         INTEGER NOT NULL,
    numnodes    INTEGER NOT NULL,
    status      TEXT    NOT NULL,
    status_detail TEXT  DEFAULT '',
    parsed_at   TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS metrics (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id  INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    metric  TEXT    NOT NULL,
    value   REAL    NOT NULL,
    units   TEXT    DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_runs_benchmark  ON runs(benchmark);
CREATE INDEX IF NOT EXISTS idx_runs_cluster    ON runs(cluster);
CREATE INDEX IF NOT EXISTS idx_runs_status     ON runs(status);
CREATE INDEX IF NOT EXISTS idx_runs_parsed_at  ON runs(parsed_at);
"""

# Unique constraint on the natural key — applied separately so existing DBs
# without duplicate rows can be upgraded without recreating the schema.
_DEDUP_INDEX_DDL = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_dedup
    ON runs(cluster, testset, ident, jobname, benchmark);
"""


def _until_bound(until: str) -> str:
    """Upper bound for ``parsed_at <= ?``. ``--since 2025-12-31`` matches everything
    from the start of that day, so a date-only ``--until 2025-12-31`` must match
    through its end; compared as text, the bare date sorts before every timestamp
    on that day and a one-day query came back empty. A full timestamp is kept."""
    if len(until) == 10 and until[4] == "-" and until[7] == "-":
        return until + "T23:59:59.999999"
    return until


class ResultsDB:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._init()

    @contextmanager
    def _conn(self) -> Generator[sqlite3.Connection, None, None]:
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA foreign_keys=ON")
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def _init(self) -> None:
        with self._conn() as con:
            con.executescript(_DDL)
        # Apply the dedup index separately — CREATE UNIQUE INDEX fails if the
        # existing DB already has duplicate rows (pre-dedup data), so we catch
        # that case and warn rather than crashing.
        try:
            with self._conn() as con:
                con.executescript(_DEDUP_INDEX_DDL)
        except (sqlite3.OperationalError, sqlite3.IntegrityError):
            import warnings
            warnings.warn(
                f"{self.path} contains duplicate run rows; re-parse or run "
                "`cbench db deduplicate` to remove them before deduplication "
                "takes effect.",
                stacklevel=2,
            )

    def store(self, result: ParseResult) -> int:
        """Insert or replace a ParseResult and return the run id.

        Idempotent: re-storing a result with the same
        (cluster, testset, ident, jobname, benchmark) overwrites the previous
        row and its metrics rather than creating a duplicate.
        """
        with self._conn() as con:
            cur = con.execute(
                """
                INSERT OR REPLACE INTO runs
                    (cluster, testset, ident, jobname, benchmark,
                     numprocs, ppn, numnodes, status, status_detail, parsed_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    result.cluster, result.testset, result.ident,
                    result.jobname, result.benchmark,
                    result.numprocs, result.ppn, result.numnodes,
                    result.status, result.status_detail,
                    result.parsed_at.isoformat() if result.parsed_at else "",
                ),
            )
            run_id = cur.lastrowid
            for metric, value in result.metrics.items():
                units = result.metric_units.get(metric, "")
                con.execute(
                    "INSERT INTO metrics (run_id, metric, value, units) VALUES (?,?,?,?)",
                    (run_id, metric, value, units),
                )
        return run_id

    def query(
        self,
        *,
        benchmark: str | None = None,
        cluster: str | None = None,
        testset: str | None = None,
        ident: str | None = None,
        status: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 1000,
    ) -> list[dict]:
        """Return runs matching the given filters, with their metrics attached.

        ``status`` is an exact match, except that ``ERROR`` matches every
        ``ERROR(...)``.
        """
        where: list[str] = []
        params: list = []

        if benchmark:
            where.append("r.benchmark = ?")
            params.append(benchmark)
        if cluster:
            where.append("r.cluster = ?")
            params.append(cluster)
        if testset:
            where.append("r.testset = ?")
            params.append(testset)
        if ident:
            where.append("r.ident = ?")
            params.append(ident)
        if status == "ERROR":
            where.append("(r.status = 'ERROR' OR r.status GLOB 'ERROR(*')")
        elif status:
            where.append("r.status = ?")
            params.append(status)
        if since:
            where.append("r.parsed_at >= ?")
            params.append(since)
        if until:
            where.append("r.parsed_at <= ?")
            params.append(_until_bound(until))

        where_clause = ("WHERE " + " AND ".join(where)) if where else ""

        with self._conn() as con:
            rows = con.execute(
                # where_clause is assembled from hardcoded column snippets;
                # all values are bound via ? placeholders.
                # The limit counts runs, so it applies before the join: one
                # row per metric would otherwise cut runs (and their metrics)
                # off after `limit` metric rows.
                f"""
                SELECT r.*, m.metric, m.value, m.units
                FROM (
                    SELECT * FROM runs r
                    {where_clause}
                    ORDER BY r.parsed_at DESC, r.id DESC
                    LIMIT ?
                ) r
                LEFT JOIN metrics m ON m.run_id = r.id
                ORDER BY r.parsed_at DESC, r.id DESC
                """,  # noqa: S608 # nosec B608
                params + [limit],
            ).fetchall()

        # Group metrics back onto runs
        runs: dict[int, dict] = {}
        for row in rows:
            rid = row["id"]
            if rid not in runs:
                runs[rid] = {
                    k: row[k]
                    for k in ("id", "cluster", "testset", "ident", "jobname",
                               "benchmark", "numprocs", "ppn", "numnodes",
                               "status", "status_detail", "parsed_at")
                }
                runs[rid]["metrics"] = {}
            if row["metric"]:
                runs[rid]["metrics"][row["metric"]] = {
                    "value": row["value"],
                    "units": row["units"],
                }
        return list(runs.values())

    def trend(
        self,
        *,
        benchmark: str,
        metric: str,
        cluster: str | None = None,
        testset: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        """Return per-ident average values for one metric, ordered chronologically.

        Each element: {ident, parsed_at, value, units, count}
        """
        where = ["r.benchmark = ?", "m.metric = ?"]
        params: list = [benchmark, metric]
        if cluster:
            where.append("r.cluster = ?")
            params.append(cluster)
        if testset:
            where.append("r.testset = ?")
            params.append(testset)
        if since:
            where.append("r.parsed_at >= ?")
            params.append(since)
        if until:
            where.append("r.parsed_at <= ?")
            params.append(_until_bound(until))

        where_clause = "WHERE " + " AND ".join(where)

        with self._conn() as con:
            rows = con.execute(
                # where_clause is assembled from hardcoded column snippets;
                # all values are bound via ? placeholders.
                f"""
                SELECT r.ident, MIN(r.parsed_at) AS parsed_at,
                       AVG(m.value) AS value, m.units, COUNT(*) AS count
                FROM runs r
                JOIN metrics m ON m.run_id = r.id
                {where_clause}
                GROUP BY r.ident
                ORDER BY MIN(r.parsed_at) ASC
                LIMIT ?
                """,  # noqa: S608 # nosec B608
                params + [limit],
            ).fetchall()

        return [
            {
                "ident": row["ident"],
                "parsed_at": row["parsed_at"],
                "value": row["value"],
                "units": row["units"],
                "count": row["count"],
            }
            for row in rows
        ]

    def export_json(self, **query_kwargs) -> str:
        return json.dumps(self.query(**query_kwargs), indent=2)

    def deduplicate(self) -> int:
        """Remove duplicate runs, keeping the most recent per natural key.

        Returns the number of rows deleted.  After deduplication the unique
        index can be applied by calling _init() again.
        """
        with self._conn() as con:
            cur = con.execute(
                """
                DELETE FROM runs
                WHERE id NOT IN (
                    SELECT MAX(id)
                    FROM runs
                    GROUP BY cluster, testset, ident, jobname, benchmark
                )
                """
            )
            deleted = cur.rowcount
        # Re-run init so the dedup index is applied now that duplicates are gone
        self._init()
        return deleted

    def summary(self) -> dict:
        """Return high-level counts by status."""
        with self._conn() as con:
            rows = con.execute(
                "SELECT status, COUNT(*) as n FROM runs GROUP BY status"
            ).fetchall()
        return {row["status"]: row["n"] for row in rows}
