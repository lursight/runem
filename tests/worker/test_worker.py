import os
import signal
import sys
import typing
from collections import defaultdict
from queue import Empty
from unittest import mock
from unittest.mock import Mock, patch

import pytest

from runem.hook.hook_manager import HookManager
from runem.report.metrics.time_entry import TimeEntry
from runem.report.metrics.timed_hierarchy_context import timed_hierarchy_context
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo
from runem.report.runem_metrics import JobRunMetadata, PhaseRunMetadataEntry
from runem.run_command import RunemJobError
from runem.types.filters import FilePathListLookup
from runem.types.runem_config import JobConfig
from runem.worker.worker import (
    _collect_job_results,
    _process_jobs,
    _signal_worker_tree,
    _stop_workers,
    _update_progress,
    _wait_for_workers_ready,
    _worker_process_entry,
    _worker_tree_is_alive,
    worker_main,
)
from tests.utils.gen_dummy_config_metadata import gen_dummy_config_metadata
from tests.utils.intentional_test_error import IntentionalTestError

# cspell: words killpg,setsid,getpid


@pytest.mark.parametrize("show_spinner", [True, False])
def test_progress_updater_reads_status_events(show_spinner: bool) -> None:
    status_q = Mock()
    status_q.get.side_effect = [
        Empty,
        ("started", "job-id", "job name"),
        ("started", "job-id", "job name"),
        ("unknown", "job-id", "job name"),
        ("completed", "job-id", "job name"),
        None,
    ]

    _update_progress(
        phase="test phase",
        status_q=status_q,
        all_jobs=[],
        num_workers=1,
        show_spinner=show_spinner,
    )


@patch("runem.worker.worker.job_execute", side_effect=IntentionalTestError())
def test_worker_main_returns_job_errors_to_parent(mock_job_execute: Mock) -> None:
    task_q = Mock()
    task_q.get.side_effect = [(3, {"label": "failing job"}), (None, None)]
    result_q = Mock()

    worker_main(
        task_q=task_q,
        result_q=result_q,
        status_q=Mock(),
        config_metadata=Mock(),
        file_lists=Mock(),
    )

    mock_job_execute.assert_called_once()
    result_q.put.assert_called_once()
    job_index, result, error = result_q.put.call_args.args[0]
    assert job_index == 3
    assert result is None
    assert error == ("expected test error", "dummy stdout", None)


@patch("runem.worker.worker.job_execute", return_value=("job result", None))
def test_worker_main_returns_successful_results(mock_job_execute: Mock) -> None:
    task_q = Mock()
    task_q.get.side_effect = [(4, {"label": "successful job"}), (None, None)]
    result_q = Mock()

    worker_main(
        task_q=task_q,
        result_q=result_q,
        status_q=Mock(),
        config_metadata=Mock(),
        file_lists=Mock(),
    )

    mock_job_execute.assert_called_once()
    result_q.put.assert_called_once_with((4, ("job result", None), None))


@pytest.mark.parametrize("operating_system", ["posix", "nt"])
def test_worker_process_entry_sets_up_its_process_group(
    monkeypatch: pytest.MonkeyPatch,
    operating_system: str,
) -> None:
    monkeypatch.setattr(os, "name", operating_system)
    ready_q = Mock()
    with (
        patch("runem.worker.worker.os.setsid") as mock_setsid,
        patch("runem.worker.worker.worker_main") as mock_worker_main,
    ):
        _worker_process_entry(
            ready_q=ready_q,
            task_q=Mock(),
            result_q=Mock(),
            status_q=Mock(),
            config_metadata=Mock(),
            file_lists=Mock(),
        )

    if operating_system == "posix":
        mock_setsid.assert_called_once()
    else:
        mock_setsid.assert_not_called()
    ready_q.put.assert_called_once_with(os.getpid())
    mock_worker_main.assert_called_once()


def test_signal_worker_tree_signals_group_even_after_worker_exits() -> None:
    worker = Mock(pid=4321, is_alive=Mock(return_value=False))
    with patch("runem.worker.worker.os.killpg") as mock_killpg:
        _signal_worker_tree(worker, signal.SIGTERM)

    mock_killpg.assert_called_once_with(4321, signal.SIGTERM)
    worker.terminate.assert_not_called()


def test_signal_worker_tree_falls_back_when_group_is_missing() -> None:
    worker = Mock(pid=4321, is_alive=Mock(return_value=True))
    with patch("runem.worker.worker.os.killpg", side_effect=ProcessLookupError):
        _signal_worker_tree(worker, signal.SIGTERM)

    worker.terminate.assert_called_once()


@pytest.mark.parametrize(
    ("sig", "expected_method"),
    [(signal.SIGTERM, "terminate"), (signal.SIGKILL, "kill")],
)
def test_signal_worker_tree_falls_back_to_worker(
    monkeypatch: pytest.MonkeyPatch,
    sig: signal.Signals,
    expected_method: str,
) -> None:
    monkeypatch.setattr(os, "name", "nt")
    worker = Mock(pid=4321, is_alive=Mock(return_value=True))

    _signal_worker_tree(worker, sig)

    getattr(worker, expected_method).assert_called_once()


def test_signal_worker_tree_does_nothing_without_a_pid() -> None:
    worker = Mock(pid=None)

    _signal_worker_tree(worker, signal.SIGTERM)

    worker.is_alive.assert_not_called()


def test_signal_worker_tree_leaves_dead_non_posix_worker_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(os, "name", "nt")
    worker = Mock(pid=4321, is_alive=Mock(return_value=False))

    _signal_worker_tree(worker, signal.SIGTERM)

    worker.terminate.assert_not_called()


def test_worker_tree_is_alive_checks_orphaned_process_group() -> None:
    worker = Mock(pid=4321, is_alive=Mock(return_value=False))
    with patch("runem.worker.worker.os.killpg") as mock_killpg:
        assert _worker_tree_is_alive(worker)
    mock_killpg.assert_called_once_with(4321, 0)
    with patch(
        "runem.worker.worker.os.killpg",
        side_effect=ProcessLookupError,
    ) as mock_killpg:
        assert not _worker_tree_is_alive(worker)
    mock_killpg.assert_called_once_with(4321, 0)


def test_worker_tree_is_alive_checks_worker_and_non_posix_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live_worker = Mock(pid=4321, is_alive=Mock(return_value=True))
    assert _worker_tree_is_alive(live_worker)

    monkeypatch.setattr(os, "name", "nt")
    dead_worker = Mock(pid=4321, is_alive=Mock(return_value=False))
    assert not _worker_tree_is_alive(dead_worker)


def test_stop_workers_escalates_after_grace_period() -> None:
    worker = Mock(pid=4321, is_alive=Mock(return_value=True))
    with (
        patch("runem.worker.worker._signal_worker_tree") as mock_signal_tree,
        patch("runem.worker.worker._worker_tree_is_alive", side_effect=[True, True]),
        patch("runem.worker.worker.time.monotonic", side_effect=[0.0, 0.5, 2.0]),
        patch("runem.worker.worker.time.sleep"),
    ):
        _stop_workers([worker])

    assert mock_signal_tree.call_args_list == [
        mock.call(worker, signal.SIGTERM),
        mock.call(worker, signal.SIGKILL),
    ]
    worker.join.assert_any_call(timeout=0.05)
    worker.join.assert_called_with()


def test_stop_workers_handles_worker_exiting_during_grace_period() -> None:
    worker = Mock(pid=4321, is_alive=Mock(return_value=False))
    with (
        patch("runem.worker.worker._signal_worker_tree"),
        patch("runem.worker.worker._worker_tree_is_alive", side_effect=[True, False]),
        patch("runem.worker.worker.time.monotonic", side_effect=[0.0, 0.5, 2.0]),
        patch("runem.worker.worker.time.sleep"),
    ):
        _stop_workers([worker])

    worker.join.assert_called_once_with()


def test_stop_workers_kills_non_posix_worker_after_grace_period(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(os, "name", "nt")
    worker = Mock(pid=4321, is_alive=Mock(return_value=True))
    with (
        patch("runem.worker.worker._signal_worker_tree"),
        patch("runem.worker.worker._worker_tree_is_alive", return_value=True),
        patch("runem.worker.worker.time.monotonic", side_effect=[0.0, 2.0]),
    ):
        _stop_workers([worker])

    worker.kill.assert_called_once()
    worker.join.assert_called_once_with()


@pytest.mark.parametrize("fail_progress_writer", [False, True])
def test_process_jobs_cleans_up_when_a_process_fails_to_start(
    monkeypatch: pytest.MonkeyPatch,
    fail_progress_writer: bool,
) -> None:
    class FakeProcess:
        def __init__(self, target: typing.Callable[..., None]) -> None:
            self.target = target

        def start(self) -> None:
            is_progress_writer = self.target is _update_progress
            if is_progress_writer == fail_progress_writer:
                raise RuntimeError("process could not start")

        def join(self) -> None:
            pass

    monkeypatch.setattr(
        "runem.worker.worker.multiprocessing.Process",
        lambda target, **kwargs: FakeProcess(target),
    )

    with pytest.raises(RuntimeError, match="process could not start"):
        _process_jobs(
            config_metadata=gen_dummy_config_metadata(),
            file_lists=defaultdict(list),
            in_out_single_phase_metadata=PhaseRunMetadataEntry(
                reports=[], job_metadatas=[]
            ),
            phase="test phase",
            jobs=[{"label": "job"}],
            show_spinner=False,
            record_job_timing=Mock(),
        )


def test_wait_for_workers_ready_reports_startup_failure() -> None:
    ready_q = Mock()
    ready_q.get.side_effect = Empty
    worker = Mock(exitcode=1)

    with pytest.raises(RuntimeError, match="before creating its process group"):
        _wait_for_workers_ready(ready_q, [worker])


def test_wait_for_workers_ready_retries_until_ready() -> None:
    ready_q = Mock()
    ready_q.get.side_effect = [Empty, 4321]

    _wait_for_workers_ready(ready_q, [Mock(exitcode=None)])


def test_collect_job_results_restores_worker_error() -> None:
    result_q = Mock()
    result_q.get.return_value = (0, None, ("job failed", "captured output", "job"))

    results, error = _collect_job_results(result_q, [Mock(exitcode=None)], 1)

    assert results == [None]
    assert isinstance(error, RunemJobError)
    assert str(error) == "job failed"
    assert error.stdout == "captured output"
    assert error.job_name == "job"


def test_collect_job_results_detects_worker_exit() -> None:
    result_q = Mock()
    result_q.get.side_effect = Empty
    worker = Mock(exitcode=1)

    with pytest.raises(RuntimeError, match="before returning its job result"):
        _collect_job_results(result_q, [worker], 1)


def test_collect_job_results_retries_when_worker_is_running() -> None:
    result_q = Mock()
    result_q.get.side_effect = [Empty, (0, "job result", None)]

    results, error = _collect_job_results(result_q, [Mock(exitcode=None)], 1)

    assert results == ["job result"]
    assert error is None


@pytest.mark.parametrize(
    ("command", "expect_error"),
    [
        (f'{sys.executable} -c "print(7)"', False),
        ("false", True),
    ],
)
def test_process_jobs_runs_jobs_without_a_manager(
    command: str,
    expect_error: bool,
) -> None:
    config_metadata = gen_dummy_config_metadata()
    config_metadata.hook_manager = HookManager(config_metadata)
    job: JobConfig = {
        "command": command,
        "label": "worker process test",
        "when": {"phase": "test phase", "tags": {"dummy tag"}},
    }
    file_lists: FilePathListLookup = defaultdict(list)
    file_lists["dummy tag"] = [__file__]
    run_metadata = PhaseRunMetadataEntry(reports=[], job_metadatas=[])

    with timed_hierarchy_context("test phase") as phase_timing_context:
        error = _process_jobs(
            config_metadata=config_metadata,
            file_lists=file_lists,
            in_out_single_phase_metadata=run_metadata,
            phase="test phase",
            jobs=[job],
            show_spinner=False,
            record_job_timing=phase_timing_context.record_child_time_entry_cb,
        )

    if expect_error:
        assert isinstance(error, RunemJobError)
        assert not run_metadata.job_metadatas
    else:
        assert error is None
        assert len(run_metadata.job_metadatas) == 1


def test_process_jobs_records_report_urls() -> None:
    class FakeProcess:
        def __init__(self, target: typing.Callable[..., None]) -> None:
            self.target = target

        def start(self) -> None:
            pass

        def join(self) -> None:
            pass

    job_metadata = JobRunMetadata(
        timing=TimingHierarchy(
            total=TimeEntry(
                label="job",
                info=TimeInfo(start=0, end=0),
            ),
            children=[],
        ),
        return_objs={"reportUrls": [("report", "https://example.test/report")]},
    )
    run_metadata = PhaseRunMetadataEntry(reports=[], job_metadatas=[])
    record_job_timing = Mock()

    with (
        patch(
            "runem.worker.worker.multiprocessing.Process",
            side_effect=lambda target, **kwargs: FakeProcess(target),
        ),
        patch("runem.worker.worker._wait_for_workers_ready"),
        patch(
            "runem.worker.worker._collect_job_results",
            return_value=([job_metadata], None),
        ),
    ):
        error = _process_jobs(
            config_metadata=gen_dummy_config_metadata(),
            file_lists=defaultdict(list),
            in_out_single_phase_metadata=run_metadata,
            phase="test phase",
            jobs=[{"label": "job"}],
            show_spinner=False,
            record_job_timing=record_job_timing,
        )

    assert error is None
    assert run_metadata.job_metadatas == [job_metadata]
    assert run_metadata.reports == [("report", "https://example.test/report")]
    record_job_timing.assert_called_once_with("job", sub_tree=job_metadata.timing)
