"""The build queue in RabbitMQ: the API publishes job ids, the worker consumes them.

The ``jobs`` table stays the source of truth for a job's status; a message only says "this
job may be waiting". So a message delivered twice, or for a job that is no longer queued, is
harmless: the worker claims a job with a conditional update and skips it when the claim fails.

- Durable queue and persistent messages, published with confirms: a restarted broker keeps them.
- One message at a time per worker (prefetch 1), acknowledged only after the outcome is
  recorded: a worker that dies mid-build hands its job back, and the broker redelivers it.
- A job whose message got lost (the broker was down when the API published) is published again
  by the worker when the queue is empty (``Jobs.queued_ids``).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol

import pika
from pika.adapters.blocking_connection import BlockingChannel

log = logging.getLogger("nvc.queue")

QUEUE = "builds"
PERSISTENT = pika.BasicProperties(delivery_mode=pika.DeliveryMode.Persistent)
# A broker that does not answer, or blocks publishers (low memory or disk), must not hold an
# upload or the worker for long: connecting, each socket operation and a blocked connection
# give up after these.
SOCKET_TIMEOUT_SEC = 5
STACK_TIMEOUT_SEC = 5
BLOCKED_TIMEOUT_SEC = 5


class JobQueue(Protocol):
    def publish(self, job_id: str) -> None: ...


class NoQueue:
    """No broker configured: jobs stay queued in the database until a worker publishes them."""

    def publish(self, job_id: str) -> None:
        return None


@dataclass(frozen=True)
class Delivery:
    job_id: str
    tag: int
    redelivered: bool


def _declare(channel: BlockingChannel) -> Any:
    return channel.queue_declare(QUEUE, durable=True)


def connection_parameters(url: str) -> pika.URLParameters:
    """The broker's address with the timeouts above."""
    parameters = pika.URLParameters(url)
    parameters.socket_timeout = SOCKET_TIMEOUT_SEC
    parameters.stack_timeout = STACK_TIMEOUT_SEC
    parameters.blocked_connection_timeout = BLOCKED_TIMEOUT_SEC
    return parameters


class RabbitQueue:
    """Publishing for the API and the CLI: one short connection per job they add."""

    def __init__(self, url: str) -> None:
        self.parameters = connection_parameters(url)

    def publish(self, job_id: str) -> None:
        connection = pika.BlockingConnection(self.parameters)
        try:
            channel = connection.channel()
            _declare(channel)
            channel.confirm_delivery()
            channel.basic_publish("", QUEUE, job_id.encode(), PERSISTENT, mandatory=True)
        finally:
            connection.close()


class Consumer:
    """The worker's connection: one delivery at a time, heartbeats kept during a build."""

    def __init__(self, url: str) -> None:
        self.parameters = connection_parameters(url)

    def __enter__(self) -> Consumer:
        self.connection = pika.BlockingConnection(self.parameters)
        self.channel = self.connection.channel()
        _declare(self.channel)
        self.channel.basic_qos(prefetch_count=1)
        self.publisher = self.connection.channel()
        self.publisher.confirm_delivery()
        self._deliveries: Iterator[Any] | None = None
        return self

    def __exit__(self, *_: object) -> None:
        if self.connection.is_open:
            self.connection.close()

    def next(self, timeout_sec: float) -> Delivery | None:
        """The next job id, or None when none came within ``timeout_sec``."""
        if self._deliveries is None:
            self._deliveries = self.channel.consume(QUEUE, inactivity_timeout=timeout_sec)
        method, _, body = next(self._deliveries)
        if method is None:
            return None
        return Delivery((body or b"").decode(), method.delivery_tag, bool(method.redelivered))

    def keep_alive(self, seconds: int) -> None:
        """Answer the broker's heartbeats while a build runs in another thread."""
        self.connection.process_data_events(time_limit=seconds)

    def ack(self, delivery: Delivery) -> None:
        self.channel.basic_ack(delivery.tag)

    def waiting(self) -> int:
        """Messages ready in the queue, not yet given to any worker."""
        return int(
            self.channel.queue_declare(QUEUE, durable=True, passive=True).method.message_count
        )

    def publish(self, job_id: str) -> None:
        self.publisher.basic_publish("", QUEUE, job_id.encode(), PERSISTENT, mandatory=True)


def job_queue(url: str | None) -> JobQueue:
    return RabbitQueue(url) if url else NoQueue()
