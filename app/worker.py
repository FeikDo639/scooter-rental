"""Telemetry worker: reads the Redis Stream through a consumer group and writes PostgreSQL,
and every JOBS_INTERVAL_S seconds runs the periodic jobs (reservation expiry, low battery, offline).

At-least-once delivery: a message is XACKed only AFTER its DB transaction committed. If the worker dies
in between, the message stays pending and is re-delivered (XAUTOCLAIM); the UNIQUE event_id makes the
re-processing a no-op, so the end result is effectively exactly-once.
Run:  python -m app.worker
"""
import logging
import os
import signal
import socket
import threading
import time
from collections import Counter

import redis

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.redis_client import get_redis
from app.services.periodic_jobs import run_periodic_jobs
from app.services.telemetry_processor import process_event

log = logging.getLogger("worker")

GROUP = "telemetry-workers"
BATCH = 100
BLOCK_MS = 1000  # must stay below the Redis client's socket_timeout (2 s)
CLAIM_IDLE_MS = 30_000  # take over messages another consumer received but did not acknowledge for 30 s
JOBS_INTERVAL_S = 30


def ensure_group(r: redis.Redis) -> None:
    try:
        r.xgroup_create(get_settings().telemetry_stream, GROUP, id="0", mkstream=True)
    except redis.ResponseError as exc:
        if "BUSYGROUP" not in str(exc):  # the group already exists: fine
            raise


def process_messages(r: redis.Redis, stream: str, messages: list) -> list[str]:
    outcomes: list[str] = []
    for msg_id, fields in messages:
        if msg_id is None or not fields:
            continue
        try:
            with SessionLocal() as db:
                outcome = process_event(db, fields)
                db.commit()
        except Exception:  # DB hiccup: leave the message pending, it will be re-delivered later
            log.exception("failed to process message %s", msg_id)
            continue
        r.xack(stream, GROUP, msg_id)
        outcomes.append(outcome)
    return outcomes


def consume_once(
    r: redis.Redis,
    consumer: str,
    *,
    block_ms: int | None = BLOCK_MS,
    claim_idle_ms: int = CLAIM_IDLE_MS,
    count: int = BATCH,
) -> list[str]:
    """One iteration: first re-deliveries (pending of dead consumers), then new messages."""
    stream = get_settings().telemetry_stream
    outcomes: list[str] = []

    claimed = r.xautoclaim(stream, GROUP, consumer, claim_idle_ms, start_id="0-0", count=count)[1]
    outcomes += process_messages(r, stream, claimed)

    response = r.xreadgroup(GROUP, consumer, {stream: ">"}, count=count, block=block_ms)
    for _, messages in response or []:
        outcomes += process_messages(r, stream, messages)
    return outcomes


def run(stop: threading.Event) -> None:
    r = get_redis()
    consumer = f"{socket.gethostname()}-{os.getpid()}"
    ensure_group(r)
    log.info("worker started: stream=%s group=%s consumer=%s", get_settings().telemetry_stream, GROUP, consumer)
    next_jobs_at = 0.0  # run the periodic jobs right after start, then every JOBS_INTERVAL_S seconds
    while not stop.is_set():
        if time.monotonic() >= next_jobs_at:
            results = run_periodic_jobs()
            if any(results.values()):
                log.info("periodic jobs: %s", results)
            next_jobs_at = time.monotonic() + JOBS_INTERVAL_S
        try:
            outcomes = consume_once(r, consumer)
            if outcomes:
                log.info("processed %d message(s): %s", len(outcomes), dict(Counter(outcomes)))
        except redis.ResponseError as exc:
            if "NOGROUP" in str(exc):  # stream/group was removed (e.g. Redis flushed): recreate it
                ensure_group(r)
            else:
                raise
        except redis.RedisError:
            log.exception("redis error, retrying in 2 s")
            stop.wait(2)
    log.info("worker stopped")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())  # docker stop -> finish the current batch and exit
    run(stop)


if __name__ == "__main__":
    main()