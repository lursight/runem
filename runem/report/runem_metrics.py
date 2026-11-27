"""Types that help the runem-report generation.

These support the timing tree-graphs and similar.
"""

import typing

from runem.job.job_return import JobReturn
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.report_url import ReportUrls
from runem.types.common import PhaseName

JobRunMetadata = typing.Tuple[TimingHierarchy, JobReturn]
JobRunTimesByPhase = typing.Dict[PhaseName, typing.List[TimingHierarchy]]
JobRunReportByPhase = typing.Dict[PhaseName, ReportUrls]
JobRunMetadatasByPhase = typing.Dict[PhaseName, typing.List[JobRunMetadata]]
