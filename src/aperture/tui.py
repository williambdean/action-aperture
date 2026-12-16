"""Action Aperture - Terminal UI for inspecting GitHub Actions logs."""

from __future__ import annotations

import asyncio
import re
import sys
from dataclasses import dataclass

import typer
from rich.console import Console
from rich.table import Table
from textual.app import App
from typer import Context

from .core import (
    JobInfo,
    RunInfo,
    derive_run_id,
    fetch_jobs,
    fetch_runs,
    fetch_workflows,
    resolve_repo,
)
from .parsers import detect_parser
from .parsers.pytest import LOG_PREFIX_PATTERN, PytestParser, strip_ansi
from .ui import JobViewScreen, LoadingScreen, RunPickerScreen, WorkflowPickerScreen

app = typer.Typer(help="Action Aperture - GitHub Actions log viewer")
console = Console()

ANSI_ESCAPE_PATTERN = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


@app.callback(invoke_without_command=True)
def main(ctx: Context) -> None:
    """
    Action Aperture - GitHub Actions log viewer.

    If no subcommand is provided, launches the interactive TUI.
    """
    if ctx.invoked_subcommand is None:
        resolved_repo = resolve_repo(None)

        aperture_app = ApertureApp(repo=resolved_repo)
        aperture_app.run()


class ApertureApp(App):
    """Main application for Action Aperture."""

    def __init__(
        self,
        repo: str,
        run_id: str | None = None,
        run_url: str | None = None,
        job_id: int | None = None,
        workflow: str | None = None,
        latest: bool = False,
    ) -> None:
        super().__init__()
        self.repo = repo
        self.run_id = run_id
        self.run_url = run_url
        self.job_id = job_id
        self.workflow = workflow
        self.latest = latest
        self.selected_workflow: str | None = None

    def on_mount(self) -> None:
        self.push_screen(LoadingScreen())
        if self.run_id or self.run_url:
            # Direct run ID/URL provided
            self.run_worker(self._load_run_and_jobs(workflow_name=None))
        elif self.workflow and self.latest:
            # Auto-select latest run for specified workflow
            self.selected_workflow = self.workflow
            self.run_worker(self._load_latest_run_and_jobs(self.workflow))
        elif self.workflow:
            # Skip workflow picker, go directly to run picker for specified workflow
            self.selected_workflow = self.workflow
            self.run_worker(self._load_runs(self.workflow))
        else:
            # Need to pick a workflow
            self.run_worker(self._load_workflows())

    async def _load_workflows(self) -> None:
        """Load available workflows for the repository."""
        workflows = await asyncio.to_thread(fetch_workflows, self.repo)
        if not workflows:
            self.exit(message=f"No workflows found for {self.repo}")
            return

        def handle_workflow_selection(workflow_name: str | None) -> None:
            if workflow_name:
                self.selected_workflow = workflow_name
                self.push_screen(LoadingScreen())
                self.run_worker(self._load_runs(workflow_name))
            else:
                self.exit()

        self.push_screen(
            WorkflowPickerScreen(workflows, self.repo), handle_workflow_selection
        )

    async def _load_runs(self, workflow_name: str) -> None:
        """Load runs for the selected workflow."""
        try:
            runs = await asyncio.to_thread(
                fetch_runs, self.repo, workflow_name, limit=10
            )
            if not runs:
                self.exit(
                    message=f"No successful runs found for workflow '{workflow_name}'"
                )
                return
        except Exception as e:
            self.exit(message=f"Failed to fetch runs: {e}")
            return

        def handle_run_selection(run: RunInfo | None) -> None:
            if run:
                self.push_screen(LoadingScreen())
                self.run_worker(self._load_jobs(run, workflow_name))
            else:
                # User pressed ESC, go back to workflow picker
                self.push_screen(LoadingScreen())
                self.run_worker(self._load_workflows())

        self.push_screen(
            RunPickerScreen(runs, self.repo, workflow_name), handle_run_selection
        )

    async def _load_jobs(self, run: RunInfo, workflow_name: str) -> None:
        """Load jobs for the selected run."""
        try:
            jobs = await asyncio.to_thread(fetch_jobs, str(run.id), self.repo)
        except Exception as e:
            self.exit(message=f"Failed to fetch jobs: {e}")
            return

        initial_job = (
            next((job for job in jobs if job.id == self.job_id), None)
            if self.job_id
            else None
        )

        def handle_job_screen_dismiss(result: None = None) -> None:
            # User pressed ESC from job view, go back to run picker
            self.push_screen(LoadingScreen())
            self.run_worker(self._load_runs(workflow_name))

        self.push_screen(
            JobViewScreen(str(run.id), run.url, jobs, self.repo, run, initial_job),
            handle_job_screen_dismiss,
        )

    async def _load_run_and_jobs(self, workflow_name: str | None) -> None:
        """Load a specific run and its jobs (when run ID/URL is provided directly)."""
        try:
            run_id, run_url = await asyncio.to_thread(
                derive_run_id, self.run_id, self.run_url, self.repo, workflow_name
            )
            jobs = await asyncio.to_thread(fetch_jobs, run_id, self.repo)
        except Exception as e:
            self.exit(message=str(e))
            return

        initial_job = (
            next((job for job in jobs if job.id == self.job_id), None)
            if self.job_id
            else None
        )
        self.push_screen(
            JobViewScreen(run_id, run_url, jobs, self.repo, None, initial_job)
        )

    async def _load_latest_run_and_jobs(self, workflow_name: str) -> None:
        """Load the latest successful run and its jobs for a specified workflow."""
        try:
            runs = await asyncio.to_thread(
                fetch_runs, self.repo, workflow_name, limit=1
            )
            if not runs:
                self.exit(
                    message=f"No successful runs found for workflow '{workflow_name}'"
                )
                return

            # Get the latest run (first in the list)
            latest_run = runs[0]
            jobs = await asyncio.to_thread(fetch_jobs, str(latest_run.id), self.repo)
        except Exception as e:
            self.exit(message=f"Failed to fetch latest run: {e}")
            return

        initial_job = (
            next((job for job in jobs if job.id == self.job_id), None)
            if self.job_id
            else None
        )

        def handle_job_screen_dismiss(result: None = None) -> None:
            # User pressed ESC from job view, go back to run picker for this workflow
            self.push_screen(LoadingScreen())
            self.run_worker(self._load_runs(workflow_name))

        self.push_screen(
            JobViewScreen(
                str(latest_run.id),
                latest_run.url,
                jobs,
                self.repo,
                latest_run,
                initial_job,
            ),
            handle_job_screen_dismiss,
        )


@dataclass
class RunTrend:
    """Aggregated metrics for one workflow run, for the trend table."""

    run: RunInfo
    counts: dict[str, int | None]
    warning_sources: list[str]
    jobs: list[JobInfo]


PYTEST_SUMMARY_LINE_PATTERN = re.compile(r"^=+.*=+$")
PYTEST_SUMMARY_RESULT_PATTERN = re.compile(
    r"\d+ passed|\d+ failed|\d+ skipped|no tests ran"
)
WARNING_CATEGORY_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*Warning\b")
# `gh run view --log` emits ANSI codes as literal `^[` caret notation,
# e.g. `^[[33m`, instead of real escape bytes.
CARET_ANSI_PATTERN = re.compile(r"\^\[(?:\[)?[0-?]*[ -/]*[@-~]")


def _clean_log_text(log_text: str) -> str:
    """Strip ANSI codes and job/step prefixes so pytest lines are matchable."""
    return "\n".join(
        strip_ansi(CARET_ANSI_PATTERN.sub("", LOG_PREFIX_PATTERN.sub("", line)))
        for line in log_text.splitlines()
    )


def count_test_results(log_text: str) -> dict[str, int | None]:
    """Count pytest passed/failed/skipped/warnings from a combined run log.

    Sums across every pytest summary line (one per job) and returns None
    values when no pytest summary is present at all.
    """
    counts: dict[str, int | None] = {
        "passed": None,
        "failed": None,
        "skipped": None,
        "warnings": None,
    }
    totals: dict[str, int] = {
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "warnings": 0,
    }
    found = False
    for line in _clean_log_text(log_text).splitlines():
        if not PYTEST_SUMMARY_LINE_PATTERN.match(line):
            continue
        inner = line.strip().strip("=").strip()
        if not PYTEST_SUMMARY_RESULT_PATTERN.search(inner):
            continue
        found = True
        for key in ("passed", "failed", "skipped"):
            match = re.search(rf"(\d+) {key}", inner)
            if match:
                totals[key] += int(match.group(1))
        warning_match = re.search(r"(\d+) warnings?", inner)
        if warning_match:
            totals["warnings"] += int(warning_match.group(1))
    if not found:
        return counts
    counts.update(totals)
    return counts


def extract_warning_sources(log_text: str) -> list[str]:
    """Return distinct warning categories from pytest warnings summaries."""
    lines = _clean_log_text(log_text).splitlines()
    parser = detect_parser(lines)
    if not isinstance(parser, PytestParser):
        return []
    warnings_section = parser.parse(lines).get("warnings")
    content = warnings_section.content if warnings_section else None
    if not content:
        return []
    return sorted(set(WARNING_CATEGORY_PATTERN.findall(content)))


def build_trend_table(trends: list[RunTrend]) -> Table:
    """Build a compact one-row-per-run table of trend metrics."""

    def fmt_count(value: int | None) -> str:
        return "-" if value is None else str(value)

    table = Table()
    for column in (
        "run",
        "date",
        "branch",
        "sha",
        "pass",
        "fail",
        "skip",
        "warn",
        "warning sources",
        "job durations",
    ):
        table.add_column(column)
    for trend in trends:
        table.add_row(
            str(trend.run.run_number),
            trend.run.formatted_date,
            trend.run.head_branch or "-",
            trend.run.short_sha,
            fmt_count(trend.counts["passed"]),
            fmt_count(trend.counts["failed"]),
            fmt_count(trend.counts["skipped"]),
            fmt_count(trend.counts["warnings"]),
            ", ".join(trend.warning_sources) or "-",
            "/".join(job.duration_str for job in trend.jobs) or "-",
        )
    return table


@app.command()
def trend(
    repo: str | None = typer.Option(
        None,
        "--repo",
        "-r",
        help="Repository owner/name (e.g., owner/repo). If omitted, auto-detected from git.",
    ),
    workflow: str = typer.Option("Test", "--workflow", help="Workflow name to trend"),
    runs: int = typer.Option(
        10, "--runs", min=1, help="Number of recent successful runs to include"
    ),
    ansi: bool = typer.Option(
        True, "--ansi/--no-ansi", help="Enable ANSI color codes in output"
    ),
    width: int | None = typer.Option(
        None,
        "--width",
        min=40,
        help="Table width in characters (default: terminal width)",
    ),
) -> None:
    """
    Trend metrics across recent runs of a workflow.

    Aggregates pytest results, warnings, and per-job durations from the logs
    of the last N runs into one row per run.
    """
    asyncio.run(
        _trend_async(repo=repo, workflow=workflow, runs=runs, ansi=ansi, width=width)
    )


async def _trend_async(
    repo: str | None,
    workflow: str,
    runs: int,
    ansi: bool,
    width: int | None,
) -> None:
    try:
        resolved_repo = resolve_repo(repo)
    except SystemExit as e:
        console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)

    try:
        recent_runs = await asyncio.to_thread(
            fetch_runs, resolved_repo, workflow, limit=runs
        )
    except SystemExit as e:
        console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)

    if not recent_runs:
        console.print(
            f"[red]Error:[/red] No successful runs found for workflow '{workflow}'"
        )
        raise typer.Exit(1)

    trends: list[RunTrend] = []
    for run in recent_runs:
        jobs: list[JobInfo] = []
        log_text = ""
        try:
            jobs = await asyncio.to_thread(fetch_jobs, str(run.id), resolved_repo)
            log_text = await _fetch_all_job_logs_async(str(run.id), resolved_repo)
        except Exception as e:
            print(
                f"[yellow]Warning:[/yellow] Failed to fetch run {run.run_number}: {e}",
                file=sys.stderr,
            )
        trends.append(
            RunTrend(
                run=run,
                counts=count_test_results(log_text),
                warning_sources=extract_warning_sources(log_text),
                jobs=jobs,
            )
        )

    table = build_trend_table(trends)
    if ansi:
        if width:
            console.print(table, width=width)
        else:
            console.print(table)
    else:
        plain_console = Console(no_color=True, highlight=False, width=width)
        plain_console.print(table)


@app.command()
def tui(
    repo: str | None = typer.Argument(
        None,
        help="Repository owner/name (e.g., owner/repo). If omitted, auto-detected from git.",
    ),
    run_id: str | None = typer.Option(
        None, "--run-id", help="Workflow run ID to inspect"
    ),
    run_url: str | None = typer.Option(
        None, "--run-url", help="Workflow run URL to inspect"
    ),
    job_id: int | None = typer.Option(None, "--job-id", help="Job ID to pre-select"),
    workflow: str | None = typer.Option(
        None, "--workflow", help="Workflow name to select (skips workflow picker)"
    ),
    latest: bool = typer.Option(
        False,
        "--latest",
        help="Auto-select latest successful run (requires --workflow)",
    ),
) -> None:
    """
    Launch the interactive TUI for inspecting GitHub Actions logs.
    """
    if latest and not workflow:
        console.print("[red]Error:[/red] --latest requires --workflow to be specified")
        raise typer.Exit(1)

    resolved_repo = resolve_repo(repo)

    aperture_app = ApertureApp(
        repo=resolved_repo,
        run_id=run_id,
        run_url=run_url,
        job_id=job_id,
        workflow=workflow,
        latest=latest,
    )
    aperture_app.run()


@app.command()
def parse(
    repo: str | None = typer.Option(
        None,
        "--repo",
        "-r",
        help="Repository owner/name (e.g., owner/repo). If omitted, auto-detected from git.",
    ),
    run_id: str | None = typer.Option(None, "--run-id", help="Workflow run ID"),
    run_url: str | None = typer.Option(None, "--run-url", help="Workflow run URL"),
    workflow: str | None = typer.Option(
        None, "--workflow", help="Workflow name to auto-detect run from"
    ),
    latest: bool = typer.Option(
        False,
        "--latest",
        help="Auto-select latest successful run (requires --workflow)",
    ),
    job_id: int | None = typer.Option(
        None, "--job-id", help="Specific job ID to parse"
    ),
    section: list[str] = typer.Option(
        [],
        "--section",
        help="Section(s) to output. Can be specified multiple times. Defaults to 'raw'.",
    ),
    list_sections: bool = typer.Option(
        False, "--list-sections", help="List available sections and exit"
    ),
    ansi: bool = typer.Option(
        True, "--ansi/--no-ansi", help="Enable ANSI color codes in output"
    ),
) -> None:
    """
    Parse GitHub Actions logs and output sections to stdout.

    Supports piping to other tools. Use multiple --section flags to output multiple sections.
    Use --no-ansi for clean output without color codes.
    """
    asyncio.run(
        _parse_async(
            repo=repo,
            run_id=run_id,
            run_url=run_url,
            workflow=workflow,
            latest=latest,
            job_id=job_id,
            section=section,
            list_sections=list_sections,
            ansi=ansi,
        )
    )


async def _parse_async(
    repo: str | None,
    run_id: str | None,
    run_url: str | None,
    workflow: str | None,
    latest: bool,
    job_id: int | None,
    section: list[str],
    list_sections: bool,
    ansi: bool,
) -> None:
    from .core import fetch_job_log, fetch_runs
    from .parsers import detect_parser

    if latest and not workflow:
        console.print("[red]Error:[/red] --latest requires --workflow to be specified")
        raise typer.Exit(1)

    if not run_id and not run_url and not workflow:
        console.print(
            "[red]Error:[/red] Either --run-id, --run-url, or --workflow must be specified"
        )
        raise typer.Exit(1)

    try:
        resolved_repo = resolve_repo(repo)
    except SystemExit as e:
        console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)

    try:
        if workflow:
            runs = await asyncio.to_thread(fetch_runs, resolved_repo, workflow, limit=1)
            if not runs:
                console.print(
                    f"[red]Error:[/red] No successful runs found for workflow '{workflow}'"
                )
                raise typer.Exit(1)
            derived_run_id = str(runs[0].id)
        else:
            derived_run_id, _ = await asyncio.to_thread(
                derive_run_id, run_id, run_url, resolved_repo
            )
    except SystemExit as e:
        console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)

    try:
        if job_id:
            print(f"Fetching job {job_id}...", file=sys.stderr)
            raw_log = await asyncio.to_thread(
                fetch_job_log, job_id, derived_run_id, resolved_repo
            )
        else:
            raw_log = await _fetch_all_job_logs_async(derived_run_id, resolved_repo)
    except Exception as e:
        console.print(f"[red]Error:[/red] Failed to fetch logs: {e}")
        raise typer.Exit(1)

    if not ansi:
        raw_log = ANSI_ESCAPE_PATTERN.sub("", raw_log)

    lines = raw_log.splitlines()
    parser = detect_parser(lines)
    parsed_sections = parser.parse(lines)

    if list_sections:
        available = parser.get_section_names() + ["raw"]
        console.print("Available sections:")
        for s in available:
            display_name = (
                parser.get_section_display_name(s) if s != "raw" else "Raw log"
            )
            console.print(f"  {s}: {display_name}")
        return

    requested_sections = section if section else ["raw"]

    available = parser.get_section_names() + ["raw"]
    invalid_sections = [s for s in requested_sections if s not in available]
    if invalid_sections:
        console.print(
            f"[red]Error:[/red] Invalid section(s): {', '.join(invalid_sections)}"
        )
        print(f"Available sections: {', '.join(available)}", file=sys.stderr)
        raise typer.Exit(1)

    output_func = console.print if ansi else print

    for i, section_name in enumerate(requested_sections):
        if i > 0:
            print()

        if section_name == "raw":
            if len(requested_sections) > 1:
                print(f"=== Section: {section_name} ===")
            output_func(raw_log, end="")
        else:
            log_section = parsed_sections.get(section_name)
            if not log_section:
                print(
                    f"[yellow]Warning:[/yellow] Section '{section_name}' not available",
                    file=sys.stderr,
                )
                continue

            if log_section.error:
                print(f"[yellow]Warning:[/yellow] {log_section.error}", file=sys.stderr)
                continue

            if len(requested_sections) > 1:
                print(f"=== Section: {section_name} ===")

            output_func(log_section.content or "", end="")


async def _fetch_all_job_logs_async(run_id: str, repo: str) -> str:
    from .core import fetch_job_log, fetch_jobs

    jobs = await asyncio.to_thread(fetch_jobs, run_id, repo)

    if not jobs:
        raise Exception(f"No jobs found for run {run_id}")

    print(f"Fetching {len(jobs)} jobs...", file=sys.stderr)

    async def fetch_one_job(job: JobInfo) -> tuple[JobInfo, str | None]:
        try:
            log = await asyncio.to_thread(fetch_job_log, job.id, run_id, repo)
            return (job, log)
        except Exception as e:
            print(
                f"[yellow]Warning:[/yellow] Failed to fetch log for job {job.name}: {e}",
                file=sys.stderr,
            )
            return (job, None)

    results = await asyncio.gather(*[fetch_one_job(job) for job in jobs])

    logs: list[str] = []
    for job, log in results:
        if log:
            logs.append(f"=== Job: {job.name} ===\n{log.rstrip()}\n")

    return "\n".join(logs)


if __name__ == "__main__":
    app()
