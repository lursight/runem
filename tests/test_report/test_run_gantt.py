from unittest.mock import patch

from rich.cells import cell_len

from runem.report.metrics.time_entry import TimeEntry
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo
from runem.report.visualisations.run_gantt import plot_run_gantt, render_run_gantt


def _timing(
    label: str,
    start: float,
    end: float,
    *,
    children: list[TimeEntry] | None = None,
    sub_trees: list[TimingHierarchy] | None = None,
) -> TimingHierarchy:
    return TimingHierarchy(
        total=TimeEntry(label=label, info=TimeInfo(start=start, end=end)),
        children=children or [],
        sub_trees=sub_trees or [],
    )


def test_render_run_gantt_keeps_overlapping_jobs_on_separate_rows() -> None:
    job_alpha = _timing(
        "job alpha",
        102,
        106,
        children=[
            TimeEntry("command alpha", TimeInfo(start=102, end=104)),
            TimeEntry("command beta", TimeInfo(start=104, end=106)),
        ],
    )
    job_beta = _timing("job beta", 103, 108)
    analysis = _timing(
        "analysis",
        101,
        109,
        sub_trees=[job_alpha, job_beta, _timing("skipped: no files!", 105, 105)],
    )
    run_phases = _timing("run-phases", 101, 110, sub_trees=[analysis])
    app_timing = _timing(
        "_app",
        100,
        110,
        sub_trees=[_timing("pre-build", 100, 101), run_phases],
    )

    lines = render_run_gantt(app_timing, width=120).splitlines()
    assert "runem" in render_run_gantt(app_timing)

    assert "elapsed from run start" in lines[0]
    assert any("analysis" in line for line in lines)
    assert any("command alpha (+)" in line for line in lines)
    assert any("command beta (+)" in line for line in lines)
    assert not any("skipped: no files!" in line for line in lines)
    alpha_line = next(line for line in lines if "job alpha" in line)
    beta_line = next(line for line in lines if "job beta" in line)
    alpha_bar = alpha_line.split(" │ ", maxsplit=1)[1]
    beta_bar = beta_line.split(" │ ", maxsplit=1)[1]
    assert alpha_bar.index("█") < beta_bar.index("█")
    assert all(cell_len(line) == 120 for line in lines)
    assert all(line.endswith("│") for line in lines)


def test_render_run_gantt_fits_narrow_width_and_marks_zero_duration() -> None:
    app_timing = _timing(
        "_app",
        10,
        10,
        sub_trees=[_timing("a very long preparation label", 10, 10)],
    )

    lines = render_run_gantt(app_timing, width=30).splitlines()
    narrow_lines = render_run_gantt(app_timing, width=12).splitlines()

    assert all(cell_len(line) == 30 for line in lines)
    assert all(cell_len(line) == 12 for line in narrow_lines)
    assert all(line.endswith("│") for line in narrow_lines)
    assert any("…" in line for line in lines)
    assert any("·" in line for line in lines)


def test_render_run_gantt_formats_long_and_short_duration_ticks() -> None:
    long_run = render_run_gantt(_timing("_app", 0, 75), width=80)
    short_run = render_run_gantt(_timing("_app", 0, 0.5), width=80)

    assert "1m15s" in long_run
    assert "200ms" in short_run


def test_render_run_gantt_clips_out_of_range_rows_and_marks_invalid_intervals() -> None:
    app_timing = _timing(
        "_app",
        10,
        20,
        sub_trees=[
            _timing(
                "run-phases",
                10,
                20,
                sub_trees=[
                    _timing(
                        "build",
                        10,
                        20,
                        sub_trees=[
                            _timing("before run", 8, 10),
                            _timing("invalid", 12, 11),
                            _timing("tiny", 10.01, 10.02),
                        ],
                    )
                ],
            )
        ],
    )

    lines = render_run_gantt(app_timing, width=80).splitlines()
    narrow_lines = render_run_gantt(app_timing, width=12).splitlines()

    before_run_line = next(line for line in lines if "before run" in line)
    assert all(cell_len(line) == 12 for line in narrow_lines)
    assert before_run_line.split(" │ ", 1)[1].startswith("·")
    assert any("invalid" in line and "!" in line for line in lines)
    tiny_line = next(line for line in lines if "tiny" in line)
    tiny_bar = tiny_line.split(" │ ", 1)[1]
    assert "██" in tiny_bar


def test_render_run_gantt_hides_a_single_command_timing() -> None:
    job = _timing(
        "single-command job",
        1,
        3,
        children=[TimeEntry("same command label", TimeInfo(start=1, end=3))],
    )
    phase = _timing("build", 1, 3, sub_trees=[job])
    run_phases = _timing("run-phases", 0, 4, sub_trees=[phase])
    app_timing = _timing("_app", 0, 4, sub_trees=[run_phases])

    output = render_run_gantt(app_timing, width=120)

    assert "single-command job" in output
    assert "same command label" not in output


def test_plot_run_gantt_prints_styled_rows_to_terminal() -> None:
    job = _timing(
        "job",
        2,
        4,
        children=[TimeEntry("command", TimeInfo(start=2, end=3))],
    )
    phase = _timing("phase", 1, 5, sub_trees=[job])
    app_timing = _timing(
        "_app",
        0,
        5,
        sub_trees=[
            _timing("pre-build", 0, 1, sub_trees=[_timing("setup", 0, 1)]),
            _timing("run-phases", 1, 5, sub_trees=[phase]),
        ],
    )

    with patch("runem.report.visualisations.run_gantt.RICH_CONSOLE") as console:
        console.size.width = 60
        plot_run_gantt(app_timing)

    assert console.print.call_count == 3 + 6
