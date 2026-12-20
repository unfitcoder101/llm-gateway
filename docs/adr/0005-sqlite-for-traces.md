# ADR 0005: SQLite for traces and runs

Status: accepted (Phase 1)

## Context
We need durable, queryable per-request and per-run records (attempts, outcomes, cost) for
forensics, without adding another service on a small Mac.

## Options
1. Logs only (grep). No joins, hard to group by run.
2. **SQLite (chosen).** One file, SQL, zero ops, WAL mode allows readers during writes.
3. Postgres / ClickHouse / OpenTelemetry backend. Right at scale; heavy for this project.

## Decision
Write traces from a single async writer using the stdlib `sqlite3` in a thread. Prompts are
redacted by default (hash + short redacted snippet).

## Tradeoffs
Single-writer: multiple replicas should each write their own file or point at a shared DB later.
Not suitable for high write volume; fine for a demo and for learning the data model.
