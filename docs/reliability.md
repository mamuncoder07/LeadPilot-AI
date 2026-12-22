# Reliability and recovery

Use the error queue to inspect failed stages. POST to `/error-queue/{item_id}/retry` after the scheduled time. Permanent errors need correction, not repeated attempts. A resolved item should not be rerun. Check the existing outbox action before requesting another delivery. Sent means simulated locally, not acknowledged by an external messaging provider.

Database-outage webhook payloads are recovery data, not masked audit logs. Restrict access to the local spool. Stop ingestion before calling `replay_fallback_spool` with a restored database session; the JSONL replay rewrites the pending file and is not safe against simultaneous appends. Keep a private backup until recovery is verified.

Before upgrading SQLite, stop every process using it and back up the database and any WAL/SHM companions together to a private directory. Test startup on a copy first: initialization creates missing tables and adds known columns without deleting rows. Compare row counts and run SQLite integrity and foreign-key checks before switching. For synthetic demos only, point DATABASE_URL at a new filename to recreate empty tables; retain the old file for rollback.
