import io
from contextlib import redirect_stdout
from datetime import timedelta

from runem.report.metrics.time_entry import TimeEntry
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo
from runem.report.runem_metrics import PhaseRunMetadataEntry, PhaseRunMetadatas
from runem.report.visualisations.run_bars import plot_run_bars


def test_plot_run_bars_prints_bars_and_returns_work_metrics() -> None:
    phase_timings = [
        TimingHierarchy(
            total=TimeEntry(
                label="job",
                info=TimeInfo(start=0, end=3),
            ),
            children=[],
        )
    ]
    phase_run_metadatas: PhaseRunMetadatas = {
        "build": PhaseRunMetadataEntry(
            timings=phase_timings, reports=[], job_metadatas=[]
        ),
        "_app": PhaseRunMetadataEntry(timings=[], reports=[], job_metadatas=[]),
    }

    with io.StringIO() as buffer, redirect_stdout(buffer):
        system_time_spent, wall_clock_time_saved = plot_run_bars(
            wall_clock_for_runem_main=timedelta(seconds=2),
            phase_run_order=("build",),
            phase_run_metadatas=phase_run_metadatas,
        )
        graph_output = buffer.getvalue()

    assert "build (user-time)" in graph_output
    assert "job" in graph_output
    assert system_time_spent == timedelta(seconds=3)
    assert wall_clock_time_saved == timedelta(seconds=1)
