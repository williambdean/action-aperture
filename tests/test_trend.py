"""Tests for the trend command metrics."""

import io

from rich.console import Console

from aperture.core import JobInfo, RunInfo
from aperture.tui import (
    RunTrend,
    build_trend_table,
    count_test_results,
    extract_warning_sources,
)


def _summary_line(body: str) -> str:
    """Build a pytest summary line with ANSI codes and a step prefix."""
    return (
        "test\tUNKNOWN STEP\t2026-12-15T09:05:00.0000000Z \x1b[1m"
        f"============================== {body} ==============================\x1b[0m"
    )


class TestCountTestResults:
    """Pytest result counting from combined run logs."""

    def test_counts_simple_summary(self):
        log = _summary_line("23 passed, 1 skipped, 2 warnings in 4.56s")
        counts = count_test_results(log)
        assert counts == {
            "passed": 23,
            "failed": 0,
            "skipped": 1,
            "warnings": 2,
        }

    def test_counts_failed_run(self):
        log = _summary_line("3 failed, 5 passed, 1 warning in 12.34s")
        counts = count_test_results(log)
        assert counts == {
            "passed": 5,
            "failed": 3,
            "skipped": 0,
            "warnings": 1,
        }

    def test_counts_sum_across_jobs(self):
        log = "\n".join(
            [
                "=== Job: Test (3.9) ===",
                _summary_line("10 passed, 1 skipped, 2 warnings in 1.00s"),
                "=== Job: Test (3.11) ===",
                _summary_line("12 passed, 2 failed, 1 warning in 2.00s"),
            ]
        )
        counts = count_test_results(log)
        assert counts == {
            "passed": 22,
            "failed": 2,
            "skipped": 1,
            "warnings": 3,
        }

    def test_counts_none_without_pytest(self):
        log = "=== Job: lint ===\n2026-12-15T09:00:00.0000000Z ruff all checks passed"
        counts = count_test_results(log)
        assert counts == {
            "passed": None,
            "failed": None,
            "skipped": None,
            "warnings": None,
        }

    def test_counts_caret_ansi_notation(self):
        """`gh run view --log` writes ANSI as literal `^[` sequences."""
        log = (
            "test (3.14)\tUNKNOWN STEP\t2026-12-15T09:05:00.0000000Z "
            "^[[33m========== ^[[32m1728 passed^[[0m, ^[[33m^[[1m11 skipped^[[0m, "
            "^[[33m^[[1m407 warnings^[[0m^[[33m in 305.07s (0:05:05)^[[0m^[[33m "
            "==========^[[0m"
        )
        counts = count_test_results(log)
        assert counts == {
            "passed": 1728,
            "failed": 0,
            "skipped": 11,
            "warnings": 407,
        }

    def test_counts_ignores_decorative_banners(self):
        log = "\n".join(
            [
                _summary_line("8 passed in 0.50s"),
                "============================== warnings summary ==============================",
                "============================== tests coverage ==============================",
            ]
        )
        counts = count_test_results(log)
        assert counts == {
            "passed": 8,
            "failed": 0,
            "skipped": 0,
            "warnings": 0,
        }


class TestExtractWarningSources:
    """Distinct warning categories from pytest warnings summaries."""

    def test_extracts_distinct_categories(self):
        log = "\n".join(
            [
                "test\tUNKNOWN STEP\t2026-12-15T09:05:00.0000000Z ============================== warnings summary ===============================",
                "test\tUNKNOWN STEP\t2026-12-15T09:05:00.0000000Z tests/test_a.py::test_one",
                "test\tUNKNOWN STEP\t2026-12-15T09:05:00.0000000Z   UserWarning: something is deprecated",
                "test\tUNKNOWN STEP\t2026-12-15T09:05:00.0000000Z tests/test_b.py::test_two",
                "test\tUNKNOWN STEP\t2026-12-15T09:05:00.0000000Z   FutureWarning: this will change",
                "test\tUNKNOWN STEP\t2026-12-15T09:05:00.0000000Z   UserWarning: again",
                "test\tUNKNOWN STEP\t2026-12-15T09:05:00.0000000Z ============================== tests coverage ===============================",
                "test\tUNKNOWN STEP\t2026-12-15T09:05:00.0000000Z Name                 Stmts   Miss  Cover",
            ]
        )
        sources = extract_warning_sources(log)
        assert sources == ["FutureWarning", "UserWarning"]

    def test_empty_without_pytest(self):
        log = "=== Job: lint ===\n2026-12-15T09:00:00.0000000Z ruff all checks passed"
        assert extract_warning_sources(log) == []


def _run_trend(
    passed: int | None,
    failed: int | None,
    skipped: int | None,
    warnings: int | None,
) -> RunTrend:
    """Build a RunTrend fixture with one job."""
    run = RunInfo(
        id=42,
        display_title="test trend",
        created_at="2026-12-15T09:00:00Z",
        head_branch="main",
        head_sha="0123456789abcdef",
        status="completed",
        conclusion="success",
        actor=None,
        run_number=123,
        url="https://github.com/owner/repo/actions/runs/42",
    )
    job = JobInfo(
        id=7,
        name="test (3.11)",
        started_at="2026-12-15T09:00:00Z",
        completed_at="2026-12-15T09:04:00Z",
        duration_seconds=240.0,
    )
    counts = {
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "warnings": warnings,
    }
    return RunTrend(run=run, counts=counts, warning_sources=["UserWarning"], jobs=[job])


class TestBuildTrendTable:
    """Trend table rendering."""

    @staticmethod
    def _render(table) -> str:
        stream = io.StringIO()
        Console(file=stream, width=160).print(table)
        return stream.getvalue()

    def test_row_per_run_with_metrics(self):
        table = build_trend_table([_run_trend(23, 0, 1, 2)])
        rendered = self._render(table)
        assert "123" in rendered
        assert "23" in rendered
        assert "UserWarning" in rendered
        assert "4m 0s" in rendered

    def test_none_counts_rendered_as_dash(self):
        table = build_trend_table([_run_trend(None, None, None, None)])
        rendered = self._render(table)
        assert "-" in rendered

    def test_no_ansi_codes(self):
        table = build_trend_table([_run_trend(23, 0, 1, 2)])
        rendered = self._render(table)
        assert "\x1b[" not in rendered
