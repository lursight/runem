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


@dataclass(frozen=True)
class PhaseRunMetadataEntry:
    timings: typing.List[TimingHierarchy]
    reports: ReportUrls
    job_metadatas: typing.List[JobRunMetadata]


PhaseRunMetadatas = typing.Dict[PhaseName, PhaseRunMetadataEntry]
