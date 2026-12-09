from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest

from runem.report.metrics.time_entry import TimeEntry
from runem.report.metrics.timed_hierarchy_context import timed_hierarchy_context
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo
from tests.utils.zero_timed_hierarchy_context import zero_timed_hierarchy_context


def test_timed_hierarchy_context_records_job_and_sub_command_timings() -> None:
    command_time = TimeInfo(start=1, end=3)

    with timed_hierarchy_context("build") as timing_context:
        timing_context.record_child_time_entry_cb("compile", command_time)

    assert timing_context.future.done()
    job_timing = timing_context.future.result()
    assert isinstance(job_timing, TimingHierarchy)
    assert job_timing.total.label == "build"
    assert job_timing.total.info.end >= job_timing.total.info.start
    assert job_timing.total.info.dur >= timedelta(0)
    assert len(job_timing.children) == 1
    assert job_timing.children[0].label == "compile"
    assert job_timing.children[0].info == command_time


def test_timed_hierarchy_context_attaches_children_to_their_parent() -> None:
    with timed_hierarchy_context("_app") as app_context:
        with timed_hierarchy_context("run-phases", parent=app_context) as run_context:
            with timed_hierarchy_context("build", parent=run_context):
                pass

    app_timing = app_context.future.result()
    run_timing = app_timing.sub_trees[0]

    assert app_timing.total.label == "_app"
    assert [timing.total.label for timing in app_timing.sub_trees] == ["run-phases"]
    assert [timing.total.label for timing in run_timing.sub_trees] == ["build"]


def test_timed_hierarchy_context_resolves_timing_when_body_raises() -> None:
    with pytest.raises(RuntimeError, match="job failed"):
        with timed_hierarchy_context("build") as timing_context:
            raise RuntimeError("job failed")

    assert timing_context.future.done()
    job_timing = timing_context.future.result()
    assert job_timing.total.label == "build"
    assert job_timing.children == []


def test_timed_hierarchy_context_handles_timing_context_entry_failure() -> None:
    timing_context_manager = MagicMock()
    timing_context_manager.__enter__.side_effect = RuntimeError("clock failed")

    with patch(
        "runem.report.metrics.timed_hierarchy_context.timed_context",
        return_value=timing_context_manager,
    ):
        timed_context = timed_hierarchy_context("build")
        with pytest.raises(RuntimeError, match="clock failed"):
            timed_context.__enter__()


def test_zero_timed_context_records_nested_trees_and_empty_callbacks() -> None:
    job_timing = TimingHierarchy(
        total=TimeEntry(label="job", info=TimeInfo(start=0, end=1)),
        children=[],
    )

    with zero_timed_hierarchy_context("phase") as timing_context:
        timing_context.record_child_time_entry_cb("empty")
        timing_context.record_child_time_entry_cb("job", sub_tree=job_timing)

    phase_timing = timing_context.future.result()
    assert phase_timing.children == []
    assert phase_timing.sub_trees == [job_timing]


def test_zero_timed_context_attaches_to_its_parent() -> None:
    with zero_timed_hierarchy_context("run-phases") as parent_context:
        with zero_timed_hierarchy_context("phase", parent=parent_context):
            pass

    parent_timing = parent_context.future.result()
    assert [tree.total.label for tree in parent_timing.sub_trees] == ["phase"]
