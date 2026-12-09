import typing
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass

from runem.report.metrics.time_child_recorder import RecordTimeChildFn
from runem.report.metrics.time_entry import TimeEntry
from runem.report.metrics.timed_context import timed_context
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo


@dataclass(frozen=True)
class TimingHierarchyContext:
    """Context-specific Timing info for Hierarchies.

    As we cannot finalise/construct the TimingHierarchy until
    `__exit__` we [mis]user concurrent concurrent.futures to
    indicate readiness of concrete value.
    """

    parent: typing.Optional["TimingHierarchyContext"]
    future: Future[TimingHierarchy]
    record_child_time_entry_cb: RecordTimeChildFn


@contextmanager
def timed_hierarchy_context(
    label: str,
    parent: typing.Optional[TimingHierarchyContext] = None,
) -> typing.Generator[TimingHierarchyContext, None, None]:
    """Records sub-timings and returns a new TimingHierarchy on __exit__."""
    child_timing_entries: typing.List[TimeEntry] = []
    child_timing_hierarchies: typing.List[TimingHierarchy] = []

    def _record_child_time_entry(
        label: str,
        time_info: typing.Optional[TimeInfo] = None,
        sub_tree: typing.Optional[TimingHierarchy] = None,
    ) -> None:
        """Record timing information for sub-commands/tasks, atomically.

        For example inside of run_command() calls
        """
        if time_info is not None:
            child_timing_entries.append(TimeEntry(label=label, info=time_info))
        if sub_tree is not None:
            child_timing_hierarchies.append(sub_tree)

    timed_hierarchy_ctx = TimingHierarchyContext(
        parent=parent,
        future=Future(),
        record_child_time_entry_cb=_record_child_time_entry,
    )
    time_info_future: typing.Optional[Future[TimeInfo]] = None
    try:
        with timed_context() as time_info_future:
            # Yield the context with the Future and the call-back
            yield timed_hierarchy_ctx  # run the thing that is being timed
    finally:
        # Always *attempt* to resolve some info.
        if time_info_future is not None:
            time_info: TimeInfo = time_info_future.result()
            time_entry = TimeEntry(label=label, info=time_info)
            root_node_timing = TimingHierarchy(
                total=time_entry,
                children=child_timing_entries,
                sub_trees=child_timing_hierarchies,
            )
            timed_hierarchy_ctx.future.set_result(root_node_timing)
            if timed_hierarchy_ctx.parent is not None:
                timed_hierarchy_ctx.parent.record_child_time_entry_cb(
                    label,
                    sub_tree=root_node_timing,
                )
