import io
import pathlib
import typing
from argparse import Namespace
from collections import defaultdict
from contextlib import redirect_stdout
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest

from runem.config.config_metadata import ConfigMetadata
from runem.execute.job_execute import (
    BadDeveloperExecute,
    _chdir_into_ctx,
    job_execute,
    job_execute_inner,
)
from runem.job.job_return import JobReturn
from runem.report.metrics.time_entry import TimeEntry
from runem.report.metrics.time_entry_recorder import RecordTimeEntryFn
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo
from runem.report.runem_metrics import JobRunMetadata
from runem.types.filters import FilePathListLookup
from runem.types.runem_config import JobConfig, PhaseGroupedJobs
from tests.utils.gen_dummy_config_metadata import gen_dummy_config_metadata
from tests.utils.intentional_test_error import IntentionalTestError
from tests.utils.zero_timed_hierarchy_context import zero_timed_hierarchy_context


def _dummy_job_empty_function(**kwargs: typing.Any) -> None:
    """Does nothing, called by runner."""


def _dummy_job_intentionally_raising_function(**kwargs: typing.Any) -> None:
    """Raises an error called by runner."""
    raise IntentionalTestError()


def _dummy_job_time_recording_function(
    record_sub_job_time: typing.Optional[RecordTimeEntryFn], **kwargs: typing.Any
) -> None:
    """Does nothing, called by runner."""
    assert record_sub_job_time is not None
    record_sub_job_time(
        "test entry",
        TimeInfo(start=0, end=100),
    )
    record_sub_job_time(
        "test entry 2",
        TimeInfo(start=100, end=300),
    )


def _job_execute_and_capture_stdout(
    job_config: JobConfig,
    running_jobs: typing.Dict[str, str],
    config_metadata: ConfigMetadata,
    file_lists: FilePathListLookup,
) -> typing.Tuple[str, typing.Optional[BaseException]]:
    """Runs job execute and asserts on stdout."""
    ret_err: typing.Optional[BaseException] = None
    with io.StringIO() as buf, redirect_stdout(buf):
        try:
            job_execute(
                job_config, running_jobs, {}, config_metadata, file_lists, metadata=None
            )
        except BaseException as err:  # pylint: disable=broad-exception-caught
            # capture the error and return it
            ret_err = err
        # also capture the stdout so we can inspect that as well.
        stdout: str = buf.getvalue()
    # float_less_stdout = re.sub(r"\d+\.\d+", "[FLOAT]", stdout)
    return stdout, ret_err


@pytest.fixture(name="zero_job_timing", autouse=True)
def zero_job_timing_fixture() -> typing.Generator[None, None, None]:
    with patch(
        "runem.execute.job_execute.timed_hierarchy_context",
        zero_timed_hierarchy_context,
    ):
        yield


def test_chdir_into_ctx_returns_without_a_cwd(tmp_path: pathlib.Path) -> None:
    with patch("runem.execute.job_execute.os.chdir") as mock_chdir:
        _chdir_into_ctx(tmp_path, "example job", {})

    mock_chdir.assert_not_called()


def test_chdir_into_ctx_rejects_multiple_directories(tmp_path: pathlib.Path) -> None:
    with pytest.raises(
        BadDeveloperExecute,
        match="Dev-error: Impossible to cd into multi-cwd ctx",
    ):
        _chdir_into_ctx(tmp_path, "example job", {"cwd": ["first", "second"]})


def test_chdir_into_ctx_rejects_a_missing_directory(tmp_path: pathlib.Path) -> None:
    missing_path = tmp_path / "missing"
    expected_error = f"job: job 'example job' ctx path not found! '{missing_path}'"

    with patch("runem.execute.job_execute.error") as mock_error:
        with pytest.raises(ValueError, match="ctx path not found") as error_info:
            _chdir_into_ctx(tmp_path, "example job", {"cwd": "missing"})

    assert str(error_info.value) == expected_error
    mock_error.assert_called_once_with(expected_error)


def test_chdir_into_ctx_changes_to_the_context_directory(
    tmp_path: pathlib.Path,
) -> None:
    context_path = tmp_path / "context"
    context_path.mkdir()

    _chdir_into_ctx(tmp_path, "example job", {"cwd": "context"})

    assert pathlib.Path.cwd() == context_path


def test_job_execute_reports_started_and_completed_status() -> None:
    job_config: JobConfig = {"label": "status job"}
    status_events: typing.List[typing.Tuple[str, str, str]] = []

    def record_status(status: str, job_id: str, job_name: str) -> None:
        status_events.append((status, job_id, job_name))

    with patch(
        "runem.execute.job_execute.job_execute_inner",
        return_value=(MagicMock(), None),
    ):
        job_execute(
            job_config,
            running_jobs={},
            completed_jobs={},
            config_metadata=MagicMock(),
            file_lists=defaultdict(list),
            metadata=None,
            status_callback=record_status,
        )

    assert len(status_events) == 2
    assert status_events[0][0] == "started"
    assert status_events[1][0] == "completed"
    assert status_events[0][1] == status_events[1][1]
    assert status_events[0][2] == "status job"
    assert status_events[1][2] == "status job"


def test_chdir_into_ctx_logs_and_re_raises_chdir_errors(
    tmp_path: pathlib.Path,
) -> None:
    context_path = tmp_path / "context"
    context_path.mkdir()
    expected_error = (
        f"job: job 'example job' failed to chdir into ctx path! '{context_path}'"
    )

    with (
        patch("runem.execute.job_execute.os.chdir", side_effect=IntentionalTestError()),
        patch("runem.execute.job_execute.error") as mock_error,
        pytest.raises(IntentionalTestError),
    ):
        _chdir_into_ctx(tmp_path, "example job", {"cwd": "context"})

    mock_error.assert_called_once_with(expected_error)


def test_job_execute_basic_call() -> None:
    job_config: JobConfig = {
        "addr": {
            "file": __file__,
            "function": "_dummy_job_empty_function",
        },
        "label": "reformat py",
        "when": {
            "phase": "edit",
            "tags": set(
                (
                    "dummy tag",
                    "tag not in files",
                )
            ),
        },
    }
    config_file_path = pathlib.Path(__file__).parent / ".runem.yml"

    expected_jobs: PhaseGroupedJobs = defaultdict(list)
    expected_jobs["dummy phase 1"] = [
        job_config,
    ]
    config_metadata: ConfigMetadata = ConfigMetadata(
        cfg_filepath=config_file_path,
        args=Namespace(verbose=False),
    )
    config_metadata.phases = ("dummy phase 1",)
    config_metadata.options_config = tuple()
    config_metadata.file_filters = {
        # "dummy tag": {
        #     "tag": "dummy tag",
        #     "regex": ".*1.txt",  # should match just one file
        # }
    }
    config_metadata.hook_manager = MagicMock()
    config_metadata.jobs = expected_jobs
    config_metadata.all_job_names = set(("dummy job label",))
    config_metadata.all_job_phases = set(("dummy phase 1",))
    config_metadata.all_job_tags = set(
        (
            "dummy tag 2",
            "dummy tag 1",
        )
    )
    config_metadata.set_cli_data(
        args=Namespace(
            verbose=True,
            silent=False,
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
    stdout, _ = _job_execute_and_capture_stdout(
        job_config,
        {},
        config_metadata,
        file_lists,
    )
    assert stdout.splitlines() == [
        "runem: START: 'reformat py'",
        "runem: job: running: 'reformat py'",
        "runem: job: DONE: 'reformat py': 0:00:00",
    ]


def test_job_execute_basic_call_verbose() -> None:
    job_config: JobConfig = {
        "addr": {
            "file": __file__,
            "function": "_dummy_job_empty_function",
        },
        "label": "reformat py",
        "when": {
            "phase": "edit",
            "tags": set(("dummy tag",)),
        },
    }
    config_file_path = pathlib.Path(__file__).parent / ".runem.yml"

    expected_jobs: PhaseGroupedJobs = defaultdict(list)
    expected_jobs["dummy phase 1"] = [
        job_config,
    ]
    config_metadata: ConfigMetadata = ConfigMetadata(
        cfg_filepath=config_file_path,
        args=Namespace(verbose=False),
    )
    config_metadata.phases = ("dummy phase 1",)
    config_metadata.options_config = tuple()
    config_metadata.file_filters = {
        # "dummy tag": {
        #     "tag": "dummy tag",
        #     "regex": ".*1.txt",  # should match just one file
        # }
    }
    config_metadata.hook_manager = MagicMock()
    config_metadata.jobs = expected_jobs
    config_metadata.all_job_names = set(("dummy job label",))
    config_metadata.all_job_phases = set(("dummy phase 1",))
    config_metadata.all_job_tags = set(
        (
            "dummy tag 2",
            "dummy tag 1",
        )
    )
    config_metadata.set_cli_data(
        args=Namespace(
            verbose=True,
            silent=False,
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
    stdout, _ = _job_execute_and_capture_stdout(
        job_config,
        {},
        config_metadata,
        file_lists,
    )
    assert stdout == (
        "runem: START: 'reformat py'\n"
        "runem: job: running: 'reformat py'\n"
        "runem: job: DONE: 'reformat py': 0:00:00\n"
    )


@pytest.mark.parametrize(
    "silent",
    [
        True,
        False,
    ],
)
def test_job_execute_empty_files(silent: bool) -> None:
    job_config: JobConfig = {
        "addr": {
            "file": __file__,
            "function": "_dummy_job_empty_function",
        },
        "label": "reformat py",
        "when": {
            "phase": "edit",
            "tags": set(("dummy tag",)),
        },
    }
    config_file_path = pathlib.Path(__file__).parent / ".runem.yml"

    expected_jobs: PhaseGroupedJobs = defaultdict(list)
    expected_jobs["dummy phase 1"] = [
        job_config,
    ]
    config_metadata: ConfigMetadata = ConfigMetadata(
        cfg_filepath=config_file_path,
        args=Namespace(verbose=False),
    )
    config_metadata.phases = ("dummy phase 1",)
    config_metadata.options_config = tuple()
    config_metadata.file_filters = {
        # "dummy tag": {
        #     "tag": "dummy tag",
        #     "regex": ".*1.txt",  # should match just one file
        # }
    }
    config_metadata.hook_manager = MagicMock()
    config_metadata.jobs = expected_jobs
    config_metadata.all_job_names = set(("dummy job label",))
    config_metadata.all_job_phases = set(("dummy phase 1",))
    config_metadata.all_job_tags = set(
        (
            "dummy tag 2",
            "dummy tag 1",
        )
    )
    config_metadata.set_cli_data(
        args=Namespace(
            verbose=(not silent),
            procs=1,
            silent=silent,
            jobs=[],
            jobs_excluded=[],
            tags=[],
            tags_excluded=[],
            phases=[],
            phases_excluded=[],
        ),
    )

    file_lists: FilePathListLookup = defaultdict(list)
    # file_lists["dummy tag"] = [__file__]
    stdout, _ = _job_execute_and_capture_stdout(
        job_config,
        {},
        config_metadata,
        file_lists,
    )
    if silent:
        assert stdout == ""
    else:
        assert stdout == (
            "runem: START: 'reformat py'\n"
            "runem: WARNING: skipping job 'reformat py', no files for job\n"
            # "runem: job: running: 'reformat py'\n"
            # "runem: job: DONE: 'reformat py': 0:00:00\n"
        )


def test_job_execute_inner_returns_typed_job_and_command_timings() -> None:
    config_metadata = gen_dummy_config_metadata()
    config_metadata.cfg_filepath = pathlib.Path(__file__).parent / ".runem.yml"
    config_metadata.args.silent = True
    job_config: JobConfig = {
        "addr": {"file": __file__, "function": "_dummy_job_time_recording_function"},
        "label": "records timings",
        "when": {"phase": "edit", "tags": {"dummy tag"}},
    }
    file_lists: FilePathListLookup = defaultdict(list)
    file_lists["dummy tag"] = [__file__]

    job_run_metadata = job_execute_inner(
        job_config, config_metadata, file_lists, metadata=None
    )

    assert isinstance(job_run_metadata, JobRunMetadata)
    job_timing: TimingHierarchy = job_run_metadata.timing
    reports: JobReturn = job_run_metadata.return_objs
    assert isinstance(job_timing, TimingHierarchy)
    assert job_timing.total.label == "records timings"
    assert job_timing.total.info.dur == timedelta(0)
    assert job_timing.children == [
        TimeEntry(
            label="test entry",
            info=TimeInfo(start=0, end=100),
        ),
        TimeEntry(
            label="test entry 2",
            info=TimeInfo(start=100, end=300),
        ),
    ]
    assert reports is None


def test_job_execute_inner_returns_typed_timing_when_no_files() -> None:
    config_metadata = gen_dummy_config_metadata()
    config_metadata.cfg_filepath = pathlib.Path(__file__).parent / ".runem.yml"
    config_metadata.args.silent = True
    job_config: JobConfig = {
        "addr": {"file": __file__, "function": "_dummy_job_empty_function"},
        "label": "no files",
        "when": {"phase": "edit", "tags": {"dummy tag"}},
    }

    job_run_metadata = job_execute_inner(
        job_config, config_metadata, defaultdict(list), metadata=None
    )

    assert isinstance(job_run_metadata, JobRunMetadata)
    job_timing: TimingHierarchy = job_run_metadata.timing
    reports: JobReturn = job_run_metadata.return_objs
    assert isinstance(job_timing, TimingHierarchy)
    assert job_timing.total == TimeEntry(
        label="no files: no files!",
        info=TimeInfo(start=0, end=0),
    )
    assert job_timing.children == []
    assert reports is None


def test_job_execute_with_ctx_cwd() -> None:
    job_config: JobConfig = {
        "addr": {
            "file": __file__,
            "function": "_dummy_job_empty_function",
        },
        "label": "reformat py",
        "when": {
            "phase": "edit",
            "tags": set(("dummy tag",)),
        },
        "ctx": {
            # set the cwd
            "cwd": ".",
        },
    }
    config_file_path = pathlib.Path(__file__).parent / ".runem.yml"

    expected_jobs: PhaseGroupedJobs = defaultdict(list)
    expected_jobs["dummy phase 1"] = [
        job_config,
    ]
    config_metadata: ConfigMetadata = ConfigMetadata(
        cfg_filepath=config_file_path,
        args=Namespace(verbose=False),
    )
    config_metadata.phases = ("dummy phase 1",)
    config_metadata.options_config = tuple()
    config_metadata.file_filters = {
        # "dummy tag": {
        #     "tag": "dummy tag",
        #     "regex": ".*1.txt",  # should match just one file
        # }
    }
    config_metadata.hook_manager = MagicMock()
    config_metadata.jobs = expected_jobs
    config_metadata.all_job_names = set(("dummy job label",))
    config_metadata.all_job_phases = set(("dummy phase 1",))
    config_metadata.all_job_tags = set(
        (
            "dummy tag 2",
            "dummy tag 1",
        )
    )
    config_metadata.set_cli_data(
        args=Namespace(
            verbose=True,
            silent=False,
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
    stdout, _ = _job_execute_and_capture_stdout(
        job_config,
        {},
        config_metadata,
        file_lists,
    )
    assert stdout == (
        "runem: START: 'reformat py'\n"
        "runem: job: running: 'reformat py'\n"
        "runem: job: DONE: 'reformat py': 0:00:00\n"
    )


def test_job_execute_with_raising_func() -> None:
    """Tests that the output is sane on a job-function-raise.

    Aka a job-function throw.

    This test should show that it is the Python exception-handling code that
    repeats output, not the run'em code.

    FIXME: this contains a lot of copy-pasted code from above.
    """
    job_config: JobConfig = {
        "addr": {
            "file": __file__,
            "function": "_dummy_job_intentionally_raising_function",
        },
        "label": "intentionally throwing",
        "when": {
            "phase": "edit",
            "tags": set(("dummy tag",)),
        },
        "ctx": {
            # set the cwd
            "cwd": ".",
        },
    }
    config_file_path = pathlib.Path(__file__).parent / ".runem.yml"

    expected_jobs: PhaseGroupedJobs = defaultdict(list)
    expected_jobs["dummy phase 1"] = [
        job_config,
    ]
    config_metadata: ConfigMetadata = ConfigMetadata(
        cfg_filepath=config_file_path,
        args=Namespace(verbose=False),
    )
    config_metadata.phases = ("dummy phase 1",)
    config_metadata.options_config = tuple()
    config_metadata.file_filters = {
        # "dummy tag": {
        #     "tag": "dummy tag",
        #     "regex": ".*1.txt",  # should match just one file
        # }
    }
    config_metadata.hook_manager = MagicMock()
    config_metadata.jobs = expected_jobs
    config_metadata.all_job_names = set(("dummy job label",))
    config_metadata.all_job_phases = set(("dummy phase 1",))
    config_metadata.all_job_tags = set(
        (
            "dummy tag 2",
            "dummy tag 1",
        )
    )
    config_metadata.set_cli_data(
        args=Namespace(
            verbose=True,
            silent=False,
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

    stdout, err = _job_execute_and_capture_stdout(
        job_config,
        {},
        config_metadata,
        file_lists,
    )
    assert isinstance(err, IntentionalTestError)
    assert stdout.split("\n") == [
        "runem: START: 'intentionally throwing'",
        "runem: job: running: 'intentionally throwing'",
        "",
        "runem: ERROR: job: job 'intentionally throwing' failed to complete!",
        "",
    ]


def test_job_execute_time_recording_function() -> None:
    job_config: JobConfig = {
        "addr": {
            "file": __file__,
            "function": "_dummy_job_time_recording_function",
        },
        "label": "reformat py",
        "when": {
            "phase": "edit",
            "tags": set(
                (
                    "dummy tag",
                    "tag not in files",
                )
            ),
        },
    }
    config_file_path = pathlib.Path(__file__).parent / ".runem.yml"

    expected_jobs: PhaseGroupedJobs = defaultdict(list)
    expected_jobs["dummy phase 1"] = [
        job_config,
    ]
    config_metadata: ConfigMetadata = ConfigMetadata(
        cfg_filepath=config_file_path, args=Namespace(verbose=False)
    )
    config_metadata.phases = ("dummy phase 1",)
    config_metadata.options_config = tuple()
    config_metadata.file_filters = {
        # "dummy tag": {
        #     "tag": "dummy tag",
        #     "regex": ".*1.txt",  # should match just one file
        # }
    }
    config_metadata.hook_manager = MagicMock()
    config_metadata.jobs = expected_jobs
    config_metadata.all_job_names = set(("dummy job label",))
    config_metadata.all_job_phases = set(("dummy phase 1",))
    config_metadata.all_job_tags = set(
        (
            "dummy tag 2",
            "dummy tag 1",
        )
    )

    config_metadata.set_cli_data(
        args=Namespace(
            verbose=True,
            silent=True,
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
    stdout, _ = _job_execute_and_capture_stdout(
        job_config,
        {},
        config_metadata,
        file_lists,
    )
    assert stdout.splitlines() == [
        "runem: START: 'reformat py'",
        "runem: job: running: 'reformat py'",
        "runem: job: DONE: 'reformat py': 0:00:00",
    ]
