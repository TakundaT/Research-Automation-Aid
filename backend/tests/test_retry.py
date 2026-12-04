import pytest
from botocore.exceptions import ClientError

from raa.retry import RetryableError, with_retries


def _client_error(code, message=""):
    return ClientError({"Error": {"Code": code, "Message": message}}, "Op")


def test_retries_throttling_then_succeeds():
    calls = {"n": 0}

    @with_retries(max_attempts=4, sleep=lambda s: None)
    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise _client_error("ThrottlingException")
        return "ok"

    assert flaky() == "ok"
    assert calls["n"] == 3


def test_gives_up_after_max_attempts():
    calls = {"n": 0}

    @with_retries(max_attempts=3, sleep=lambda s: None)
    def always_fails():
        calls["n"] += 1
        raise RetryableError("nope")

    with pytest.raises(RetryableError):
        always_fails()
    assert calls["n"] == 3


def test_does_not_retry_permanent_errors():
    calls = {"n": 0}

    @with_retries(max_attempts=5, sleep=lambda s: None)
    def bad_request():
        calls["n"] += 1
        raise _client_error("ValidationException")

    with pytest.raises(ClientError):
        bad_request()
    assert calls["n"] == 1


def test_retries_resuming_aurora():
    calls = {"n": 0}

    @with_retries(max_attempts=3, sleep=lambda s: None)
    def resuming():
        calls["n"] += 1
        if calls["n"] == 1:
            raise _client_error("BadRequestException", "The database is resuming after being auto-paused")
        return 1

    assert resuming() == 1
