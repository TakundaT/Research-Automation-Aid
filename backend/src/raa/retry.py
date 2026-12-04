"""Retry with exponential backoff and full jitter for transient AWS failures.

Two layers of retry protect the pipeline:
  1. This decorator retries throttling and transient errors inside a single invocation.
  2. SQS redelivers the whole message if the invocation still fails, and moves it
     to a dead-letter queue (with a CloudWatch alarm) after the max receive count.
"""

from __future__ import annotations

import functools
import logging
import random
import time
from collections.abc import Callable
from typing import TypeVar

from botocore.exceptions import ClientError, EndpointConnectionError, ReadTimeoutError

log = logging.getLogger(__name__)

T = TypeVar("T")

RETRYABLE_CODES = {
    "ThrottlingException",
    "TooManyRequestsException",
    "ServiceUnavailableException",
    "ModelNotReadyException",
    "ModelTimeoutException",
    "InternalServerException",
    "InternalServerError",
    # Aurora Serverless v2 resuming from auto-pause (Data API)
    "DatabaseResumingException",
    "DatabaseNotFoundException",
    "StatementTimeoutException",
}


class RetryableError(Exception):
    """Raise to force a retry for a condition the caller knows is transient."""


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, (RetryableError, EndpointConnectionError, ReadTimeoutError)):
        return True
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        if code in RETRYABLE_CODES:
            return True
        # Data API surfaces a resuming cluster as BadRequestException with this message.
        msg = exc.response.get("Error", {}).get("Message", "")
        if code == "BadRequestException" and "resuming" in msg.lower():
            return True
    return False


def with_retries(
    max_attempts: int = 5,
    base_delay: float = 0.5,
    max_delay: float = 20.0,
    sleep: Callable[[float], None] = time.sleep,
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    def decorator(fn: Callable[..., T]) -> Callable[..., T]:
        @functools.wraps(fn)
        def wrapper(*args, **kwargs) -> T:
            attempt = 1
            while True:
                try:
                    return fn(*args, **kwargs)
                except Exception as exc:  # noqa: BLE001
                    if attempt >= max_attempts or not is_retryable(exc):
                        raise
                    delay = random.uniform(0, min(max_delay, base_delay * 2 ** (attempt - 1)))
                    log.warning(
                        "retrying %s after %s (attempt %d/%d, sleeping %.2fs)",
                        fn.__name__, type(exc).__name__, attempt, max_attempts, delay,
                    )
                    sleep(delay)
                    attempt += 1

        return wrapper

    return decorator
