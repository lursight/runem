import io
from contextlib import redirect_stdout
from datetime import timedelta
from unittest.mock import patch

from runem.job.job_return import JobReturn
from runem.report.metrics.time_entry import TimeEntry
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo
from runem.report.report_on_run import report_on_run
from runem.report.runem_metrics import (
    JobRunMetadata,
    PhaseRunMetadataEntry,
    PhaseRunMetadatas,
)


def _time_entry(label: str, duration: timedelta) -> TimeEntry:
    return TimeEntry(
        label=label,
        info=TimeInfo(start=0, end=duration.total_seconds()),
    )


def test_report_on_run_basic_call() -> None:
    job_timing_1 = TimingHierarchy(
        total=_time_entry("job 1", timedelta(seconds=0)), children=[]
    )
    job_timing_2 = TimingHierarchy(
        total=_time_entry(
            "job label 2", timedelta(seconds=1000, milliseconds=1, microseconds=1)
        ),
        children=[
            _time_entry("sub1", timedelta(seconds=500)),
            _time_entry("sub2", timedelta(seconds=500)),
        ],
    )
    job_timing_3 = TimingHierarchy(
        total=_time_entry("another job 3", timedelta(seconds=2)),
        children=[],
    )
    job_timing_4 = TimingHierarchy(
        total=_time_entry("another job 4", timedelta(seconds=250)),
        children=[],
    )
    job_return: JobReturn = None  # typing.Optional[JobReturnData]
    job_run_metadata_1 = JobRunMetadata(timing=job_timing_1, return_objs=job_return)
    job_run_metadata_2 = JobRunMetadata(timing=job_timing_2, return_objs=job_return)
    job_run_metadata_3 = JobRunMetadata(timing=job_timing_3, return_objs=job_return)
    job_run_metadata_4 = JobRunMetadata(timing=job_timing_4, return_objs=job_return)
    job_run_metadatas: PhaseRunMetadatas = {
        "phase 1": PhaseRunMetadataEntry(
            reports=[],
            job_metadatas=[
                job_run_metadata_1,
                job_run_metadata_2,
                job_run_metadata_3,
                job_run_metadata_4,
            ],
            phase_timing=TimingHierarchy(
                total=_time_entry("phase 1", timedelta(0)),
                children=[],
                sub_trees=[job_timing_1, job_timing_2, job_timing_3, job_timing_4],
            ),
        ),
    }
    with io.StringIO() as buf, redirect_stdout(buf):
        system_time_spent: timedelta
        wall_clock_time_saved: timedelta
        system_time_spent, wall_clock_time_saved = report_on_run(
            phase_run_oder=("phase 1",),
            phase_run_metadatas=job_run_metadatas,
            wall_clock_for_runem_main=timedelta(
                # mimic a value that is slightly larger than the largest single
                # job in the single phase.
                seconds=1000.5
            ),
        )
        run_command_stdout = buf.getvalue()
    assert run_command_stdout.split("\n") == [
        "runem: reports:",
        "runem (total wall-clock)  [1000.500000]  ████████████████████████████████",
        (
            " └phase 1 (user-time)     [1252.001001]  "
            "░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░"
        ),
        "  ├job label 2            [1000.001001]  ████████████████████████████████",
        "  │├sub1 (+)              [ 500.000000]  ················",
        "  │└sub2 (+)              [ 500.000000]  ················",
        "  ├another job 3          [   2.000000]  ▏",
        "  └another job 4          [ 250.000000]  ████████",
        "",
    ]
    # this floating-point comparison should be problematic but its' working for
    # now... for now.
    assert wall_clock_time_saved.total_seconds() == 251.501001
    assert system_time_spent.total_seconds() == 1252.001001


def test_report_on_run_reports() -> None:
    job_return_1: JobReturn = {
        "reportUrls": [
            ("dummy report label", "/dummy/report/url"),
        ]
    }
    job_return_2: JobReturn = None  # typing.Optional[JobReturnData]
    job_timing_1 = TimingHierarchy(
        total=_time_entry("job label 1", timedelta(seconds=0)), children=[]
    )
    job_timing_2 = TimingHierarchy(
        total=_time_entry(
            "job label 2", timedelta(seconds=1000, milliseconds=1, microseconds=1)
        ),
        children=[],
    )
    job_timing_3 = TimingHierarchy(
        total=_time_entry("another job 3", timedelta(seconds=2)),
        children=[],
    )
    job_run_metadata_1 = JobRunMetadata(timing=job_timing_1, return_objs=job_return_1)
    job_run_metadata_2 = JobRunMetadata(timing=job_timing_2, return_objs=job_return_2)
    job_run_metadata_3 = JobRunMetadata(timing=job_timing_3, return_objs=job_return_2)
    job_run_metadatas: PhaseRunMetadatas = {
        "phase 1": PhaseRunMetadataEntry(
            reports=[("dummy report label", "/dummy/report/url")],
            job_metadatas=[job_run_metadata_1, job_run_metadata_2, job_run_metadata_3],
            phase_timing=TimingHierarchy(
                total=_time_entry("phase 1", timedelta(0)),
                children=[],
                sub_trees=[job_timing_1, job_timing_2, job_timing_3],
            ),
        ),
    }
    with io.StringIO() as buf, redirect_stdout(buf):
        report_on_run(
            phase_run_oder=("phase 1",),
            phase_run_metadatas=job_run_metadatas,
            wall_clock_for_runem_main=timedelta(0),
        )
        run_command_stdout = buf.getvalue()
    assert run_command_stdout.split("\n") == [
        "runem: reports:",
        "runem (total wall-clock)  [   0.000000]",
        (
            " └phase 1 (user-time)     [1002.001001]  "
            "░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░"
        ),
        (
            "  ├job label 2            [1000.001001]  "
            "███████████████████████████████████████▉"
        ),
        "  └another job 3          [   2.000000]  ▏",
        "runem: report: dummy report label: /dummy/report/url",
        "",
    ]


def test_report_on_run_shows_gantt_only_when_requested_with_timing() -> None:
    app_timing = TimingHierarchy(
        total=_time_entry("_app", timedelta(seconds=1)),
        children=[],
    )
    empty_reports: PhaseRunMetadatas = {}

    with (
        patch(
            "runem.report.report_on_run.plot_run_bars",
            return_value=(timedelta(), timedelta()),
        ),
        patch("runem.report.report_on_run.plot_run_gantt") as plot_gantt,
    ):
        report_on_run((), empty_reports, timedelta(), show_gantt=True)
        plot_gantt.assert_not_called()

        report_on_run(
            (),
            empty_reports,
            timedelta(),
            app_timing=app_timing,
            show_gantt=True,
        )

        plot_gantt.assert_called_once_with(app_timing)
