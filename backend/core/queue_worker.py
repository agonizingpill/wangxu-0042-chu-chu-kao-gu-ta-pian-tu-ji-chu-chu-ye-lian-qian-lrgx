import logging
import signal
import threading

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from core.config import DATABASE_URL, WORKER_CONCURRENCY
from core.errors import DomainError
from core.readiness import heartbeat
from domain.tasks import run

log = logging.getLogger(__name__)
stop = threading.Event()


def publish_heartbeat():
    while not stop.is_set():
        try:
            heartbeat()
        except Exception:
            log.exception("Cannot update heartbeat")
        stop.wait(3)


def _mark_failed(conn, job_id, error):
    """Record the outcome in a fresh transaction after the work rolled back."""
    with conn.transaction():
        conn.execute(
            "UPDATE jobs SET status='failed', error=%s, completed_at=now() WHERE id=%s",
            (error, job_id),
        )


def _claim_and_perform(conn):
    """Take one queued job on this thread's dedicated connection."""
    job = None
    try:
        # Claim and finish the job inside ONE transaction: the FOR UPDATE row
        # lock is held until the status flips, so no other thread can claim the
        # same queued job while work is in flight. An empty poll commits at once
        # and leaves the connection cleanly idle (no open transaction, no lock).
        with conn.transaction():
            job = conn.execute(
                "SELECT id, kind, payload FROM jobs WHERE status='queued' "
                "ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED"
            ).fetchone()
            if job is None:
                return False
            result = Jsonb(run(conn, job["kind"], job["payload"]))
            conn.execute(
                "UPDATE jobs SET status='succeeded', result=%s, completed_at=now() WHERE id=%s",
                (result, job["id"]),
            )
    except DomainError as exc:
        # The context manager already rolled back the work transaction and
        # released the lock; never call conn.rollback() here (it corrupts the
        # savepoint state and strands the connection in an aborted transaction).
        if job is not None:
            _mark_failed(conn, job["id"], exc.detail)
    except Exception:
        log.exception("Job %s failed", job["id"] if job else "?")
        if job is not None:
            _mark_failed(conn, job["id"], "Internal calculation error")
    return True


def worker_loop(worker_id):
    # One persistent connection per worker thread: connections are not shared
    # across threads and the per-job connect/handshake cost is paid only once.
    with psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=5) as conn:
        while not stop.is_set():
            try:
                if not _claim_and_perform(conn):
                    stop.wait(0.2)
            except Exception:
                log.exception("Worker %s could not transact", worker_id)
                stop.wait(1)
                try:
                    conn.rollback()
                except Exception:
                    pass


def main():
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    logging.basicConfig(level=logging.INFO)
    # Probe the database once before accepting work.
    with psycopg.connect(DATABASE_URL, connect_timeout=5) as probe:
        probe.execute("SELECT 1").fetchone()
    threading.Thread(target=publish_heartbeat, daemon=True).start()
    threads = [
        threading.Thread(target=worker_loop, args=(i,), name=f"worker-{i}", daemon=True)
        for i in range(WORKER_CONCURRENCY)
    ]
    for thread in threads:
        thread.start()
    while not stop.is_set():
        stop.wait(0.5)
    for thread in threads:
        thread.join(timeout=10)


if __name__ == "__main__":
    main()
