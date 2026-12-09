"""A deterministic job-timing context for tests that do not measure elapsed time."""

import typing
from concurrent.futures import Future
from contextlib import contextmanager

from runem.report.metrics.time_entry import TimeEntry
from runem.report.metrics.timed_hierarchy_context import TimingHierarchyContext
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo


@contextmanager
def zero_timed_hierarchy_context(
    label: str,
    parent: typing.Optional[TimingHierarchyContext] = None,
) -> typing.Generator[TimingHierarchyContext, None, None]:
    """Keep job timing fixed at zero and preserve recorded command entries."""
    command_timings: typing.List[TimeEntry] = []
    child_trees: typing.List[TimingHierarchy] = []
    timing_future: Future[TimingHierarchy] = Future()

    def record_command(
        label: str,
        time_info: typing.Optional[TimeInfo] = None,
        sub_tree: typing.Optional[TimingHierarchy] = None,
    ) -> None:
        if time_info is not None:
            command_timings.append(TimeEntry(label=label, info=time_info))
        if sub_tree is not None:
            child_trees.append(sub_tree)

    timing_context = TimingHierarchyContext(
        parent=parent,
        future=timing_future,
        record_child_time_entry_cb=record_command,
    )
    try:
        yield timing_context
    finally:
        timing_hierarchy = TimingHierarchy(
            total=TimeEntry(
                label=label,
                info=TimeInfo(start=0, end=0),
            ),
            children=command_timings,
            sub_trees=child_trees,
        )
        timing_future.set_result(timing_hierarchy)
        if parent is not None:
            parent.record_child_time_entry_cb(label, sub_tree=timing_hierarchy)
