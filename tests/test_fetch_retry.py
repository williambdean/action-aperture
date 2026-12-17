"""Tests for fetch_job_log retry behavior."""

from unittest.mock import patch

import pytest

from aperture.core import fetch_job_log


class FakeCompletedProcess:
    def __init__(self, stdout: str) -> None:
        self.stdout = stdout


def make_run(outputs: list[str | Exception]):
    """Return a subprocess.run mock yielding outputs in order."""
    calls = iter(outputs)

    def _run(*args, **kwargs):
        result = next(calls)
        if isinstance(result, Exception):
            raise result
        return FakeCompletedProcess(result)

    return _run


def make_error(stderr: str) -> Exception:
    import subprocess

    exc = subprocess.CalledProcessError(1, ["gh"])
    exc.stderr = stderr
    return exc


class TestFetchJobLogRetry:
    def test_returns_first_success(self):
        with patch(
            "aperture.core.subprocess.run",
            make_run(["log line"]),
        ):
            assert fetch_job_log(1, "123", "owner/repo") == "log line"

    def test_retries_transient_failure(self):
        # First attempt fails with the gh zip cache error seen in CI,
        # second attempt succeeds.
        with patch(
            "aperture.core.subprocess.run",
            make_run(
                [make_error("failed to get run log: zip: not a valid zip file"), "ok"]
            ),
        ):
            assert fetch_job_log(1, "123", "owner/repo", backoff=0) == "ok"

    def test_raises_after_retries_exhausted(self):
        with patch(
            "aperture.core.subprocess.run",
            make_run(
                [
                    make_error("unexpected EOF"),
                    make_error("unexpected EOF"),
                    make_error("unexpected EOF"),
                ]
            ),
        ):
            with pytest.raises(Exception, match="unexpected EOF"):
                fetch_job_log(1, "123", "owner/repo", backoff=0)

    def test_no_retry_after_success_in_sequence(self):
        # Success is returned without consuming remaining attempts.
        outputs = [make_error("zip: not a valid zip file"), "ok"]
        with patch("aperture.core.subprocess.run", make_run(outputs)):
            assert fetch_job_log(1, "123", "owner/repo", backoff=0) == "ok"
