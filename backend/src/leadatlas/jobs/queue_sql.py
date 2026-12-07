"""SQL statements of ``PgTaskQueue`` (06 A7.4). Parameters are bound, never interpolated."""

ENQUEUE = """
INSERT INTO task_queue
    (task, payload, dedup_key, status, attempts, max_attempts, run_at, created_at, updated_at)
VALUES
    (:task, CAST(:payload AS jsonb), :dedup_key, 'ready', 0, :max_attempts, :run_at, :now, :now)
ON CONFLICT (dedup_key) WHERE status = 'ready' DO NOTHING
"""

# A ready row is runnable only while no other row with its key is running; an expired running
# row is reclaimed (its key cannot collide: the running-key index allows one such row).
CLAIM = """
WITH candidate AS (
    SELECT t.id
    FROM task_queue AS t
    WHERE t.task = ANY(:tasks)
      AND (
            (t.status = 'ready' AND t.run_at <= :now
             AND (t.dedup_key IS NULL OR NOT EXISTS (
                    SELECT 1 FROM task_queue AS o
                    WHERE o.dedup_key = t.dedup_key AND o.status = 'running' AND o.id <> t.id)))
         OR (t.status = 'running' AND t.locked_until < :now)
      )
    ORDER BY t.run_at, t.id
    FOR UPDATE SKIP LOCKED
    LIMIT 1
)
UPDATE task_queue AS q
SET status = 'running', attempts = q.attempts + 1, locked_by = :w, locked_until = :until,
    updated_at = :now
FROM candidate
WHERE q.id = candidate.id
RETURNING q.id, q.task, q.payload, q.attempts, q.max_attempts, q.dedup_key
"""

HEARTBEAT = """
UPDATE task_queue SET locked_until = :until, updated_at = :now
WHERE id = :id AND locked_by = :w AND attempts = :attempt AND status = 'running'
RETURNING id
"""

# Every move of a leased row is fenced on the holder and the attempt that holder claimed
# (``locked_by = :w AND attempts = :attempt AND status = 'running'``), so neither another
# worker nor the same worker's earlier attempt (it re-claimed its own expired row) can
# complete, fail or release the current attempt. A NULL :w therefore never matches.
COMPLETE = """
UPDATE task_queue SET status = 'done', locked_until = NULL, finished_at = :now, updated_at = :now
WHERE id = :id AND locked_by = :w AND attempts = :attempt AND status = 'running'
"""

LOCK_ROW = """
SELECT id, task, payload, attempts, max_attempts, dedup_key
FROM task_queue
WHERE id = :id AND locked_by = :w AND attempts = :attempt AND status = 'running'
FOR UPDATE
"""

DEAD = """
UPDATE task_queue
SET status = 'dead', locked_until = NULL, last_error = :err, finished_at = :now, updated_at = :now
WHERE id = :id AND locked_by = :w AND attempts = :attempt AND status = 'running'
"""

RETRY = """
UPDATE task_queue
SET status = 'ready', run_at = :run_at, locked_by = NULL, locked_until = NULL,
    last_error = :err, updated_at = :now
WHERE id = :id AND locked_by = :w AND attempts = :attempt AND status = 'running'
"""

RELEASE = """
UPDATE task_queue
SET status = 'ready', attempts = GREATEST(attempts - 1, 0), run_at = :now, locked_by = NULL,
    locked_until = NULL, updated_at = :now
WHERE id = :id AND locked_by = :w AND attempts = :attempt AND status = 'running'
"""

ORPHANS = """
SELECT id, locked_by, attempts FROM task_queue
WHERE status = 'running' AND (locked_by IS NULL OR locked_by <> :w)
ORDER BY id
FOR UPDATE
"""

# Here :w is the holder ORPHANS read under the row lock, not the calling worker. It is NULL for
# a running row without a holder, so the comparison must be NULL-safe; the row is still only
# moved while it has exactly that holder.
ORPHAN_READY = """
UPDATE task_queue
SET status = 'ready', run_at = :now, locked_by = NULL, locked_until = NULL, updated_at = :now
WHERE id = :id AND locked_by IS NOT DISTINCT FROM :w AND attempts = :attempt
  AND status = 'running'
"""

DONE_DUPLICATE = """
UPDATE task_queue
SET status = 'done', locked_until = NULL, finished_at = :now, updated_at = :now
WHERE id = :id AND locked_by IS NOT DISTINCT FROM :w AND attempts = :attempt
  AND status = 'running'
"""

HAS_LIVE = """
SELECT 1 FROM task_queue
WHERE dedup_key = :key
  AND (status = 'ready' OR (status = 'running' AND locked_until >= :now))
LIMIT 1
"""

STATS_COUNTS = """
SELECT status, task, count(*) FROM task_queue
WHERE status IN ('ready', 'running')
GROUP BY status, task
"""

STATS_OLDEST = """
SELECT min(run_at) FROM task_queue WHERE status = 'ready' AND run_at <= :now
"""

STATS_DEAD = """
SELECT count(*) FROM task_queue WHERE status = 'dead' AND updated_at >= :since
"""

PURGE = """
DELETE FROM task_queue
WHERE (status = 'done' AND finished_at < :before)
   OR (status = 'dead' AND updated_at < :dead_before)
"""
