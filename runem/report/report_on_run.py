import typing
from datetime import timedelta

from runem.log import log
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.report_url import ReportUrlInfo, ReportUrls
from runem.report.runem_metrics import (
    PhaseRunMetadatas,
)
from runem.report.visualisations.run_gantt import plot_run_gantt
from runem.report.visualisations.timing_filter import non_zero_duration_timings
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
    show_gantt: bool = True,
) -> typing.Tuple[timedelta, timedelta]:
    """Generate high-level reports AND prints out any reports returned by jobs.

    IMPORTANT: returns the wall-clock time saved to the user.
    """
    log("reports:")

    # Keep summary metrics independent of the visualisation implementation.
    system_time_spent = timedelta()
    for phase in phase_run_oder:
        phase_timing = phase_run_metadatas[phase].phase_timing
        if phase_timing is None:
            continue
        system_time_spent += sum(
            (
                timing.total.info.dur
                for timing in non_zero_duration_timings(phase_timing.sub_trees)
            ),
            timedelta(),
        )
    wall_clock_time_saved = system_time_spent - wall_clock_for_runem_main
    if show_gantt and app_timing is not None:
        plot_run_gantt(app_timing)

    # Penultimate-ly print out the available reports grouped by run-phase.
    _print_reports_by_phase(phase_run_oder, phase_run_metadatas)

    # Return the key metrics for runem, the system vs wall-clock time saved to
    # the user
    # TODO: write this to disk
    return system_time_spent, wall_clock_time_saved
