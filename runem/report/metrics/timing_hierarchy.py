from dataclasses import dataclass, field
from typing import List

from runem.report.metrics.time_entry import TimeEntry


@dataclass(frozen=True)
class TimingHierarchy:
    """A hierarchy of timing info.

    ``children`` are timed operations within this node; ``sub_trees`` are nested
    timing nodes, such as jobs beneath a phase.
    """

    total: TimeEntry  # the overall time for a container
    children: List[TimeEntry]  # timing for each child entry e.g. each `run_command`
    sub_trees: List["TimingHierarchy"] = field(default_factory=list)
