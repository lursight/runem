"""Generic timing information.

For timings captured by ``timed_context()``, ``start`` and ``end`` are absolute,
raw readings from Python's monotonic performance clock (``timeit.default_timer``).
They have an arbitrary reference point: they are not Unix timestamps, UTC times,
or offsets from the start of a Runem invocation. Subtracting readings from the
same clock domain gives an elapsed duration; a visualisation can make them
run-relative by subtracting the app start reading.

Do not compare raw readings from different machines. Distributed workers may use
different clock origins and rates, and wall-clock synchronisation alone does not
make monotonic readings comparable. A distributed timeline needs an explicit
clock mapping (including its uncertainty), or should show per-host timelines.

`TimeInfo` is **NOT** `TimeEntry` because:
    - TimeInfo is meta-data agnostic
    - TimedEntry is designed:
      > .. to be a labeled, context-aware entry.
      > .. to be used for:
          - visualisations
          - analysis
          - other data-lookups.
"""

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True)
class TimeInfo:
    """Start and end readings from one monotonic clock domain.

    ``start`` and ``end`` are intentionally not normalised. Compare them across
    records only when those records share a clock domain; use ``dur`` for the
    elapsed interval.
    """

    start: float
    end: float

    @property
    def dur(self) -> timedelta:
        """Return the elapsed time represented by this interval."""
        return timedelta(seconds=self.end - self.start)
