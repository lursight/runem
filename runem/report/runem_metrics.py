"""Types that help the runem-report generation.

These support the timing tree-graphs and similar.
"""

import typing
from dataclasses import dataclass

from runem.job.job_return import JobReturn
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.report_url import ReportUrls
from runem.types.common import PhaseName


@dataclass(frozen=True)
class JobRunMetadata:
    timing: TimingHierarchy
    return_objs: JobReturn


JobRunTimesByPhase = typing.Dict[PhaseName, typing.List[TimingHierarchy]]
JobRunReportByPhase = typing.Dict[PhaseName, ReportUrls]
JobRunMetadatasByPhase = typing.Dict[PhaseName, typing.List[JobRunMetadata]]
