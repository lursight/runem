import copy
import io
import multiprocessing
import pathlib
import typing
from argparse import Namespace
from collections import defaultdict
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

from runem.config.config_metadata import ConfigMetadata
from runem.report.metrics.time_entry import TimeEntry
from runem.report.metrics.timed_hierarchy_context import timed_hierarchy_context
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo
from runem.report.runem_metrics import JobRunMetadata, PhaseRunMetadataEntry
from runem.types.filters import FilePathListLookup
from runem.types.runem_config import JobConfig, Jobs, PhaseGroupedJobs
from runem.worker.worker import _process_jobs, _update_progress
from tests.utils.intentional_test_error import IntentionalTestError


class SleepCalledError(ValueError):
    """Thrown when the sleep function is called to stop the infinite loop."""


@pytest.fixture(name="mock_sleep")
def create_mock_print_sleep() -> typing.Generator[typing.Tuple[Mock, Mock], None, None]:
    call_count = 0

    def custom_side_effect(*args: typing.Any, **kwargs: typing.Any) -> float:
        nonlocal call_count
        if call_count < 3:
            call_count += 1
            return 0.1  # Return a valid value for the first call
        raise SleepCalledError("Mocked sleep error on the second call")

    with patch("time.sleep", side_effect=custom_side_effect) as mock_sleep:
        yield mock_sleep


@pytest.mark.parametrize(
    # parametrize the spinner logic so we hit the various states where we use
    # 'halo' and where we don't.
    "show_spinner",
    [
        True,
        False,
    ],
)
def test_progress_updater_with_running_jobs(
    mock_sleep: Mock,
    show_spinner: bool,
) -> None:
    running_jobs: typing.Dict[str, str] = {"job1": "running", "job2": "pending"}
    completed_jobs: typing.Dict[str, str] = {}
    with pytest.raises(SleepCalledError), multiprocessing.Manager() as manager:
        _update_progress(
            "dummy label",
            running_jobs,
            completed_jobs,
            all_jobs=[],
            is_running=manager.Value("b", True),
            num_workers=1,
            show_spinner=show_spinner,
        )
    mock_sleep.assert_called()


def test_progress_updater_with_running_jobs_and_10_jobs(mock_sleep: Mock) -> None:
    running_jobs: typing.Dict[str, str] = {"job1": "running", "job2": "pending"}
    completed_jobs: typing.Dict[str, str] = {}
    job_config: JobConfig = {
        "addr": {
            "file": __file__,
            "function": "test_parse_job_config",
        },
        "label": "reformat py",
        "when": {
            "phase": "edit",
            "tags": set(
                (
                    "py",
                    "format",
                )
            ),
        },
    }
    all_jobs: Jobs = []
    for idx in range(10):
        job_config = copy.copy(job_config)
        job_config["label"] = f"{job_config['label']} {idx}"
        all_jobs.append(job_config)
    with pytest.raises(SleepCalledError), multiprocessing.Manager() as manager:
        _update_progress(
            "dummy label",
            running_jobs,
            completed_jobs,
            all_jobs=all_jobs,
            is_running=manager.Value("b", True),
            num_workers=1,
            show_spinner=False,
        )
    mock_sleep.assert_called()


def test_progress_updater_without_running_jobs(mock_sleep: Mock) -> None:
    running_jobs: typing.Dict[str, str] = {}
    completed_jobs: typing.Dict[str, str] = {}
    with pytest.raises(SleepCalledError), multiprocessing.Manager() as manager:
        _update_progress(
            "dummy label",
            running_jobs,
            completed_jobs,
            all_jobs=[],
            is_running=manager.Value("b", True),
            num_workers=1,
            show_spinner=False,
        )
    mock_sleep.assert_called()


def test_progress_updater_with_empty_running_jobs(mock_sleep: Mock) -> None:
    running_jobs: typing.Dict[str, str] = {"job1": ""}
    completed_jobs: typing.Dict[str, str] = {}
    with pytest.raises(SleepCalledError), multiprocessing.Manager() as manager:
        _update_progress(
            "dummy label",
            running_jobs,
            completed_jobs,
            all_jobs=[],
            is_running=manager.Value("b", True),
            num_workers=1,
            show_spinner=False,
        )
    mock_sleep.assert_called()


@pytest.mark.parametrize(
    # parametrize the spinner logic so we hit the various states where we use
    # 'halo' and where we don't.
    "show_spinner",
    [
        True,
        False,
    ],
)
def test_progress_updater_with_false(show_spinner: bool) -> None:
    running_jobs: typing.Dict[str, str] = {"job1": ""}
    with multiprocessing.Manager() as manager:
        _update_progress(
            "dummy label",
            running_jobs,
            {},
            [],
            manager.Value("b", False),
            1,
            show_spinner=show_spinner,
        )


@patch("runem.worker.worker.multiprocessing.Pool", side_effect=IntentionalTestError())
def test_process_jobs_early_exits_with_exceptions(
    mock_process_jobs: Mock,
) -> None:
    job_phase_1_raises: JobConfig = {
        "addr": {
            "file": __file__,
            "function": "test_parse_config",
        },
        "label": "a job that should be attempted",
        "when": {
            "phase": "dummy phase 1",
            "tags": set(
                (
                    "dummy tag 1",
                    "dummy tag 2",
                )
            ),
        },
    }
    job_phase_2_not_executed: JobConfig = {
        "addr": {
            "file": __file__,
            "function": "test_parse_config",
        },
        "label": "not executed because of previous failure",
        "when": {
            "phase": "dummy phase 1",
            "tags": set(
                (
                    "dummy tag 1",
                    "dummy tag 2",
                )
            ),
        },
    }

    jobs_by_phase: PhaseGroupedJobs = defaultdict(list)
    jobs_by_phase.update(
        {
            "dummy phase 1": [job_phase_1_raises],
            "dummy phase 2": [job_phase_2_not_executed],
        }
    )

    all_job_names = (
        "not executed because of previous failure",
        "a job that should be attempted",
    )
    all_phase_names = (
        "dummy phase 1",
        "dummy phase 2",
    )
    config_metadata: ConfigMetadata = ConfigMetadata(
        cfg_filepath=pathlib.Path(__file__),
        args=Namespace(verbose=False),
    )
    config_metadata.phases = all_phase_names
    config_metadata.options_config = tuple()
    config_metadata.file_filters = {
        # "dummy tag": {
        #     "tag": "dummy tag",
        #     "regex": ".*1.txt",  # should match just one file
        # }
    }
    config_metadata.hook_manager = MagicMock()
    config_metadata.jobs = jobs_by_phase
    config_metadata.all_job_names = set(all_job_names)
    config_metadata.all_job_phases = set(("dummy phase 1",))
    config_metadata.all_job_tags = set(
        (
            "dummy tag 2",
            "dummy tag 1",
        )
    )
    # global_config,
    # job_phase_2_not_executed,
    # job_phase_1_raises,

    config_metadata.set_cli_data(
        args=Namespace(
            verbose=True,
            procs=1,
            jobs=[],
            jobs_excluded=[],
            tags=[],
            tags_excluded=[],
            phases=[],
            phases_excluded=[],
        ),
    )

    file_lists: FilePathListLookup = defaultdict(list)
    file_lists["dummy tag"] = [__file__]

    with timed_hierarchy_context("phase") as phase_timing_context:
        with io.StringIO() as buf, redirect_stdout(buf):
            error: typing.Optional[BaseException] = _process_jobs(
                config_metadata=config_metadata,  # ConfigMetadata,
                file_lists=file_lists,  # FilePathListLookup,
                in_out_single_phase_metadata=PhaseRunMetadataEntry(
                    reports=[], job_metadatas=[]
                ),
                phase="dummy phase 1",
                jobs=[job_phase_1_raises],  # Jobs
                show_spinner=False,
                record_job_timing=phase_timing_context.record_child_time_entry_cb,
            )
            runem_stdout = buf.getvalue().split("\n")
    assert mock_process_jobs.call_count == 1
    assert isinstance(error, IntentionalTestError)
    assert runem_stdout == [
        "runem: Running 'dummy phase 1' with 1 workers (of 1 max) processing 1 jobs",
        "",
    ]


@patch("runem.worker.worker.multiprocessing.Pool")
@patch("runem.worker.worker.multiprocessing.Process")
@patch("runem.worker.worker.multiprocessing.Manager")
def test_process_jobs_collects_worker_timing_and_reports(
    manager_mock: MagicMock,
    process_mock: MagicMock,
    pool_mock: MagicMock,
) -> None:
    manager = MagicMock()
    manager.__enter__.return_value = manager
    manager.dict.side_effect = [{}, {}]
    manager.Value.return_value = SimpleNamespace(value=True)
    manager_mock.return_value = manager
    process_mock.return_value = MagicMock()

    job_timing = TimingHierarchy(
        total=TimeEntry(label="build", info=TimeInfo(start=1, end=2)), children=[]
    )
    job_metadata = JobRunMetadata(
        timing=job_timing,
        return_objs={"reportUrls": [("build report", "/reports/build")]},
    )
    pool_mock.return_value.__enter__.return_value.starmap.return_value = [job_metadata]

    config_metadata = ConfigMetadata(
        cfg_filepath=pathlib.Path(__file__), args=Namespace(procs=1)
    )
    phase_metadata = PhaseRunMetadataEntry(reports=[], job_metadatas=[])
    jobs: Jobs = [
        {
            "addr": {"file": __file__, "function": "test_process_jobs"},
            "label": "build",
            "when": {"phase": "build phase", "tags": set()},
        }
    ]

    with timed_hierarchy_context("build phase") as phase_timing_context:
        error = _process_jobs(
            config_metadata=config_metadata,
            file_lists=defaultdict(list),
            in_out_single_phase_metadata=phase_metadata,
            phase="build phase",
            jobs=jobs,
            show_spinner=False,
            record_job_timing=phase_timing_context.record_child_time_entry_cb,
        )

    assert error is None
    assert phase_metadata.job_metadatas == [job_metadata]
    assert phase_timing_context.future.result().sub_trees == [job_timing]
    assert phase_metadata.reports == [("build report", "/reports/build")]
