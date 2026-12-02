# A function type for recording timing information.
import typing
from typing import Protocol

from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo


class RecordTimeChildFn(Protocol):
    def __call__(
        self,
        label: str,
        time_info: typing.Optional[TimeInfo] = None,
        sub_tree: typing.Optional[TimingHierarchy] = None,
    ) -> None:
        """Function type that takes either a single entry or a sub-tree of timings."""
