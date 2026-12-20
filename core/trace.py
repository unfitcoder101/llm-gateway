"""Trace store: one SQLite file with requests, attempts and run events.

A "run" is a group of gateway calls made by one multi-step agent (x-run-id, x-step).
Each request row keeps: route decision, every provider attempt, cache result, tokens,
estimated cost, status. Prompts are stored as hash + short redacted snippet unless
the operator opts in to full text (see core/redact.py).

Access control lives in main.py; this module only offers an optional `tenant` filter
so a tenant-scoped caller can never read another tenant's rows.
"""
import asyncio
import json
import logging
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
  request_id TEXT PRIMARY KEY, run_id TEXT, step INTEGER, tenant TEXT, feature TEXT,
  ts REAL, status INTEGER, served_by TEXT, route TEXT, cache TEXT,
  tokens_in INTEGER, tokens_out INTEGER, tokens_estimated INTEGER, cost_usd REAL,
  latency_ms REAL, ttft_ms REAL, prompt_hash TEXT, prompt_snippet TEXT, prompt_full TEXT,
  error_type TEXT, guardrail TEXT, response_snippet TEXT, flags TEXT);
CREATE INDEX IF NOT EXISTS ix_req_run ON requests(run_id, step);
CREATE TABLE IF NOT EXISTS attempts (
  request_id TEXT, idx INTEGER, provider TEXT, outcome TEXT, latency_ms REAL, status INTEGER);
CREATE INDEX IF NOT EXISTS ix_att_req ON attempts(request_id);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, tenant TEXT, step INTEGER, kind TEXT,
  detail TEXT, ts REAL);
CREATE INDEX IF NOT EXISTS ix_ev_run ON events(run_id, step);
"""

REQUEST_COLS = ("request_id", "run_id", "step", "tenant", "feature", "ts", "status", "served_by",
                "route", "cache", "tokens_in", "tokens_out", "tokens_estimated", "cost_usd",
                "latency_ms", "ttft_ms", "prompt_hash", "prompt_snippet", "prompt_full",
                "error_type", "guardrail", "response_snippet", "flags")


class TraceStore:
    def __init__(self, path: str = ":memory:"):
        self.path = path
        try:
            self._db = sqlite3.connect(path, check_same_thread=False)
            if path != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")   # fails here if the directory is read-only
        except sqlite3.Error as e:
            # e.g. a read-only /app for a non-root user: keep serving, but say so loudly.
            logging.getLogger("gateway").error(
                "TRACE_DB %r is not writable (%s): falling back to in-memory traces (lost on restart)", path, e)
            self.path = ":memory:"
            self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)

    # ---- writes (run in a thread so the event loop never waits on disk) ----

    def _record(self, rec: dict, attempts: list[dict]):
        row = {c: rec.get(c) for c in REQUEST_COLS}
        for k in ("route", "flags"):
            row[k] = json.dumps(row[k]) if row[k] is not None else None
        with self._lock, self._db:
            self._db.execute(
                f"INSERT OR REPLACE INTO requests ({','.join(REQUEST_COLS)}) "
                f"VALUES ({','.join('?' * len(REQUEST_COLS))})", [row[c] for c in REQUEST_COLS])
            self._db.execute("DELETE FROM attempts WHERE request_id=?", (rec["request_id"],))
            self._db.executemany(
                "INSERT INTO attempts VALUES (?,?,?,?,?,?)",
                [(rec["request_id"], i, a["provider"], a["outcome"], a.get("latency_ms"),
                  a.get("status")) for i, a in enumerate(attempts)])

    async def record(self, rec: dict, attempts: list[dict]):
        await asyncio.to_thread(self._record, rec, attempts)

    def _add_event(self, run_id, tenant, step, kind, detail, ts):
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO events (run_id, tenant, step, kind, detail, ts) VALUES (?,?,?,?,?,?)",
                (run_id, tenant, step, kind, json.dumps(detail), ts))

    async def add_event(self, run_id, tenant, step, kind, detail, ts):
        await asyncio.to_thread(self._add_event, run_id, tenant, step, kind, detail, ts)

    # ---- reads ----

    def _attempts(self, request_id) -> list[dict]:
        rows = self._db.execute(
            "SELECT provider, outcome, latency_ms, status FROM attempts WHERE request_id=? "
            "ORDER BY idx", (request_id,)).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _decode(row) -> dict:
        d = dict(row)
        for k in ("route", "flags"):
            d[k] = json.loads(d[k]) if d[k] else None
        return d

    def get_request(self, request_id: str, tenant: str | None = None) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM requests WHERE request_id=?",
                                   (request_id,)).fetchone()
            if row is None or (tenant is not None and row["tenant"] != tenant):
                return None
            d = self._decode(row)
            d["attempts"] = self._attempts(request_id)
            return d

    def get_run(self, run_id: str, tenant: str | None = None) -> dict | None:
        with self._lock:
            q = "SELECT * FROM requests WHERE run_id=?" + (" AND tenant=?" if tenant else "")
            rows = self._db.execute(q + " ORDER BY step, ts",
                                    (run_id, tenant) if tenant else (run_id,)).fetchall()
            if not rows:
                return None
            steps = []
            for r in rows:
                d = self._decode(r)
                d["attempts"] = self._attempts(d["request_id"])
                steps.append(d)
            q = "SELECT * FROM events WHERE run_id=?" + (" AND tenant=?" if tenant else "")
            ev = self._db.execute(q + " ORDER BY step, id",
                                  (run_id, tenant) if tenant else (run_id,)).fetchall()
            events = [{**dict(e), "detail": json.loads(e["detail"])} for e in ev]
        return {"run_id": run_id, "tenant": steps[0]["tenant"], "steps": steps,
                "events": events,
                "total_cost_usd": round(sum(s["cost_usd"] or 0 for s in steps), 8)}

    def list_runs(self, tenant: str | None = None, limit: int = 50) -> list[dict]:
        where = "WHERE run_id IS NOT NULL" + (" AND tenant=?" if tenant else "")
        args: tuple = (tenant, limit) if tenant else (limit,)
        with self._lock:
            rows = self._db.execute(
                f"SELECT run_id, tenant, MIN(ts) AS started, COUNT(*) AS steps, "
                f"SUM(CASE WHEN status>=400 THEN 1 ELSE 0 END) AS failed, "
                f"SUM(COALESCE(cost_usd,0)) AS cost_usd FROM requests {where} "
                f"GROUP BY run_id, tenant ORDER BY started DESC LIMIT ?", args).fetchall()
        return [dict(r) for r in rows]

    def run_ids(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._db.execute(
                "SELECT DISTINCT run_id FROM requests WHERE run_id IS NOT NULL ORDER BY run_id")]

    def close(self):
        with self._lock:
            self._db.close()
