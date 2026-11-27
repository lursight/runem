from dataclasses import dataclass

from runem.report.metrics.time_entry import TimedEntries, TimeEntry


@dataclass(frozen=True)
class TimingHierarchy:
    """A hierarchy of timing info.

    For example Phase->Jobs->JobCommands.
    """

    total: TimeEntry  # the overall time for a container
    children: TimedEntries  # timing for each child entry e.g. each `run_command`
