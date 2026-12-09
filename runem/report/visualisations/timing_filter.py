"""Shared filters for timing hierarchy renderers."""

import typing

from runem.report.metrics.timing_hierarchy import TimingHierarchy


def non_zero_duration_timings(
    timings: typing.Iterable[TimingHierarchy],
) -> typing.List[TimingHierarchy]:
    """Omit zero-duration job placeholders, matching the duration bar chart."""
    return [timing for timing in timings if timing.total.info.dur.total_seconds() != 0]
