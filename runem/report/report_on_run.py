import typing
from datetime import timedelta

from runem.log import log
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.report_url import ReportUrlInfo, ReportUrls
from runem.report.runem_metrics import (
    PhaseRunMetadatas,
)
from runem.report.visualisations.run_bars import (
    plot_run_bars,
)
from runem.report.visualisations.run_gantt import plot_run_gantt
from runem.types.common import OrderedPhases


def _print_reports_by_phase(
    phase_run_oder: OrderedPhases,
    phase_run_metadatas: PhaseRunMetadatas,
) -> None:
    """Logs out the reports by grouped by phase."""
    for phase in phase_run_oder:
        report_urls: ReportUrls = phase_run_metadatas[phase].reports
        job_report_url_info: ReportUrlInfo
        for job_report_url_info in report_urls:
            if not job_report_url_info:
                continue
            log(
                f"report: [blue]{str(job_report_url_info[0])}[/blue]: "
                f"{str(job_report_url_info[1])}"
            )


def report_on_run(
    phase_run_oder: OrderedPhases,
    phase_run_metadatas: PhaseRunMetadatas,
    wall_clock_for_runem_main: timedelta,
    app_timing: typing.Optional[TimingHierarchy] = None,
    show_gantt: bool = False,
) -> typing.Tuple[timedelta, timedelta]:
    """Generate high-level reports AND prints out any reports returned by jobs.

    IMPORTANT: returns the wall-clock time saved to the user.
    """
    log("reports:")

    # Now plot the times on the terminal to give a visual report of the timing.
    time_metrics: typing.Tuple[timedelta, timedelta] = plot_run_bars(
        wall_clock_for_runem_main=wall_clock_for_runem_main,
        phase_run_order=phase_run_oder,
        phase_run_metadatas=phase_run_metadatas,
        app_timing=app_timing,
    )
    if show_gantt and app_timing is not None:
        plot_run_gantt(app_timing)

    # Penultimate-ly print out the available reports grouped by run-phase.
    _print_reports_by_phase(phase_run_oder, phase_run_metadatas)

    # Return the key metrics for runem, the system vs wall-clock time saved to
    # the user
    # TODO: write this to disk
    return time_metrics
