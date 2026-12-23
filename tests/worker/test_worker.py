import multiprocessing
import os
import signal
import sys
import typing
from collections import defaultdict
from multiprocessing.queues import Queue
from queue import Empty
from unittest import mock
from unittest.mock import Mock, patch

import pytest

from runem.hook.hook_manager import HookManager
from runem.job.job_return import JobReturnData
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
    _reap_workers,
    _signal_worker_tree,
    _stop_progress_process,
    _stop_workers,
    _update_progress,
    _wait_for_workers_ready,
    _worker_process_entry,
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


def _process(*, alive: bool, pid: int = 4321) -> Mock:
    process = Mock(spec=multiprocessing.Process, pid=pid)
    process.is_alive.return_value = alive
    return process


@pytest.fixture(name="shutdown_clock")
def shutdown_clock_fixture() -> typing.Iterator[Mock]:
    """Advance the worker's clock on sleep without delaying the test."""
    with patch("runem.worker.worker.time") as clock:
        clock.monotonic.return_value = 0.0

        def advance(seconds: float) -> None:
            clock.monotonic.return_value += seconds

        clock.sleep.side_effect = advance
        yield clock


def test_signal_worker_tree_signals_group_even_after_worker_exits() -> None:
    worker = _process(alive=False)
    with patch("runem.worker.worker.os.killpg") as killpg:
        _signal_worker_tree(worker, signal.SIGTERM)

    killpg.assert_called_once_with(worker.pid, signal.SIGTERM)
    worker.terminate.assert_not_called()


def test_signal_worker_tree_falls_back_when_group_is_missing() -> None:
    worker = _process(alive=True)
    with patch("runem.worker.worker.os.killpg", side_effect=ProcessLookupError):
        _signal_worker_tree(worker, signal.SIGTERM)

    worker.terminate.assert_called_once_with()


def test_signal_worker_tree_reports_failed_fallback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    worker = _process(alive=True)
    worker.terminate.side_effect = PermissionError("access denied")
    with patch("runem.worker.worker.os.killpg", side_effect=ProcessLookupError):
        _signal_worker_tree(worker, signal.SIGTERM)

    assert "signal worker pid 4321: access denied" in capsys.readouterr().out


def test_signal_worker_tree_does_nothing_without_a_pid() -> None:
    worker = Mock(pid=None)

    with patch("runem.worker.worker.os.killpg") as killpg:
        _signal_worker_tree(worker, signal.SIGTERM)

    killpg.assert_not_called()
    worker.terminate.assert_not_called()


def test_shutdown_kills_surviving_group_after_worker_exits(
    shutdown_clock: Mock,
) -> None:
    worker = _process(alive=False)
    signals: list[tuple[int, float]] = []

    def record_signal(pid: int, sig: int) -> None:
        assert pid == worker.pid
        if sig != 0:
            signals.append((sig, shutdown_clock.monotonic()))

    with patch("runem.worker.worker.os.killpg", side_effect=record_signal):
        _stop_workers([worker])

    assert signals == [(signal.SIGTERM, 0.0), (signal.SIGKILL, pytest.approx(1.0))]
    worker.kill.assert_not_called()


def test_shutdown_does_not_escalate_after_group_exits() -> None:
    worker = _process(alive=False)

    def signal_group(pid: int, sig: int) -> None:
        if sig == 0:
            raise ProcessLookupError

    with patch("runem.worker.worker.os.killpg", side_effect=signal_group) as killpg:
        _stop_workers([worker])

    killpg.assert_any_call(worker.pid, signal.SIGTERM)
    killpg.assert_any_call(worker.pid, 0)
    assert mock.call(worker.pid, signal.SIGKILL) not in killpg.call_args_list


def test_shutdown_stops_probing_a_group_after_access_is_denied(
    capsys: pytest.CaptureFixture[str],
) -> None:
    worker = _process(alive=False)
    with patch(
        "runem.worker.worker.os.killpg", side_effect=[None, PermissionError("denied")]
    ) as killpg:
        _stop_workers([worker])

    assert killpg.call_args_list == [
        mock.call(worker.pid, signal.SIGTERM),
        mock.call(worker.pid, 0),
    ]
    output = capsys.readouterr().out
    assert "check worker process group 4321" in output
    assert "descendants may remain" in output
    worker.kill.assert_not_called()


def test_shutdown_kills_surviving_child_when_group_access_is_denied(
    shutdown_clock: Mock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    worker = _process(alive=True)
    with patch("runem.worker.worker.os.killpg", side_effect=PermissionError) as killpg:
        _stop_workers([worker])

    killpg.assert_called_once_with(worker.pid, signal.SIGTERM)
    worker.terminate.assert_called_once_with()
    assert shutdown_clock.monotonic() >= 1.0
    worker.kill.assert_called_once_with()
    worker.join.assert_called_once_with(timeout=1.0)
    output = capsys.readouterr().out
    assert "signal worker process group 4321" in output
    assert "worker pid 4321 did not exit" in output


def test_shutdown_spares_child_that_exits_during_grace_period(
    shutdown_clock: Mock,
) -> None:
    worker = _process(alive=True)
    worker.is_alive.side_effect = lambda: shutdown_clock.monotonic() < 0.1
    with patch("runem.worker.worker.os.killpg", side_effect=PermissionError) as killpg:
        _stop_workers([worker])

    killpg.assert_called_once_with(worker.pid, signal.SIGTERM)
    worker.terminate.assert_called_once_with()
    worker.kill.assert_not_called()
    assert 0.1 <= shutdown_clock.monotonic() < 1.0


def test_shutdown_escalates_other_groups_despite_a_worker_error(
    shutdown_clock: Mock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = _process(alive=True, pid=111)
    second = _process(alive=True, pid=222)
    first.is_alive.side_effect = OSError("poll failed")
    with patch("runem.worker.worker.os.killpg") as killpg:
        _stop_workers([first, second])

    assert "process pid 111: poll failed" in capsys.readouterr().out
    assert shutdown_clock.monotonic() >= 1.0
    killpg.assert_any_call(second.pid, signal.SIGTERM)
    killpg.assert_any_call(second.pid, signal.SIGKILL)
    first.join.assert_called_once_with(timeout=1.0)
    second.join.assert_called_once_with(timeout=1.0)


def test_non_posix_shutdown_only_signals_live_workers(
    monkeypatch: pytest.MonkeyPatch,
    shutdown_clock: Mock,
) -> None:
    monkeypatch.setattr(os, "name", "nt")
    live = _process(alive=True)
    dead = _process(alive=False, pid=5678)

    _stop_workers([live, dead])

    live.terminate.assert_called_once_with()
    live.kill.assert_called_once_with()
    dead.terminate.assert_not_called()
    dead.kill.assert_not_called()


def test_reap_workers_continues_after_a_join_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = _process(alive=False, pid=111)
    second = _process(alive=False, pid=222)
    first.join.side_effect = OSError("join failed")

    _reap_workers([first, second])

    assert "reap worker pid 111: join failed" in capsys.readouterr().out
    second.join.assert_called_once_with(timeout=1.0)


def test_progress_writer_is_joined_even_if_sending_stop_fails(
    capsys: pytest.CaptureFixture[str],
) -> None:
    process = _process(alive=False)
    status_q = Mock()
    status_q.put.side_effect = OSError("queue failed")

    _stop_progress_process(process, status_q)

    process.join.assert_called_once_with(timeout=1.0)
    assert "signal progress writer pid 4321: queue failed" in capsys.readouterr().out


def test_progress_writer_reports_join_error(capsys: pytest.CaptureFixture[str]) -> None:
    process = _process(alive=False)
    process.join.side_effect = OSError("join failed")

    _stop_progress_process(process, Mock())

    assert "join progress writer pid 4321: join failed" in capsys.readouterr().out


def test_progress_writer_reports_failed_termination(
    capsys: pytest.CaptureFixture[str],
) -> None:
    process = _process(alive=True)
    process.terminate.side_effect = PermissionError("denied")

    _stop_progress_process(process, Mock())

    output = capsys.readouterr().out
    assert "terminate progress writer pid 4321: denied" in output
    assert "progress writer pid 4321 did not exit" in output


@pytest.mark.parametrize("still_alive_after_terminate", [False, True])
def test_stop_progress_process_terminates_a_stuck_process(
    still_alive_after_terminate: bool,
    capsys: pytest.CaptureFixture[str],
) -> None:
    process = _process(alive=True)

    def terminate() -> None:
        process.is_alive.return_value = still_alive_after_terminate

    process.terminate.side_effect = terminate
    _stop_progress_process(process, Mock())

    process.terminate.assert_called_once_with()
    assert process.join.call_args_list == [mock.call(timeout=1.0)] * 2
    output = capsys.readouterr().out
    if still_alive_after_terminate:
        assert "progress writer pid 4321 did not exit" in output
    else:
        assert not output


class _SingleJobRun:
    """Exercise the parent process with one worker and in-memory queues."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.worker = _process(alive=False)
        self.writer = _process(alive=False, pid=1234)
        self.killpg = Mock(side_effect=ProcessLookupError)
        self.metadata = PhaseRunMetadataEntry(reports=[], job_metadatas=[])
        self.record_timing = Mock()

        task_q = Mock(spec=Queue, name="task")
        self.result_q = Mock(spec=Queue, name="result")
        self.status_q = Mock(spec=Queue, name="status")
        ready_q = Mock(spec=Queue, name="ready")
        ready_q.get.return_value = self.worker.pid
        self.queues = (task_q, self.result_q, self.status_q, ready_q)

        monkeypatch.setattr(os, "killpg", self.killpg)
        monkeypatch.setattr(multiprocessing, "Queue", Mock(side_effect=self.queues))
        monkeypatch.setattr(
            multiprocessing, "Process", Mock(side_effect=[self.writer, self.worker])
        )

    def run(self) -> typing.Optional[RunemJobError]:
        return _process_jobs(
            config_metadata=gen_dummy_config_metadata(),
            file_lists=defaultdict(list),
            in_out_single_phase_metadata=self.metadata,
            phase="test phase",
            jobs=[{"label": "job"}],
            show_spinner=False,
            record_job_timing=self.record_timing,
        )

    def assert_queues_closed(self) -> None:
        for queue in self.queues:
            queue.close.assert_called_once_with()

    def assert_writer_stopped(self) -> None:
        self.status_q.put.assert_called_once_with(None)
        self.writer.join.assert_called_once_with(timeout=1.0)


def test_cleanup_error_does_not_replace_original_job_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    job = _SingleJobRun(monkeypatch)
    job.killpg.side_effect = PermissionError("group access denied")
    original_error = RunemJobError("original job failure", "job output", "job")

    with patch(
        "runem.worker.worker._collect_job_results",
        return_value=([], original_error),
    ):
        returned_error = job.run()

    assert returned_error is original_error
    job.killpg.assert_called_once_with(job.worker.pid, signal.SIGTERM)
    assert "group access denied" in capsys.readouterr().out
    job.worker.join.assert_called_once_with(timeout=1.0)
    job.assert_writer_stopped()
    job.assert_queues_closed()


def test_queue_close_failure_preserves_collection_error_and_closes_other_queues(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    job = _SingleJobRun(monkeypatch)
    job.result_q.get.side_effect = OSError("read failed")
    job.result_q.close.side_effect = OSError("close failed")

    with pytest.raises(OSError, match="read failed"):
        job.run()

    assert "close result queue: close failed" in capsys.readouterr().out
    job.worker.join.assert_called_once_with(timeout=1.0)
    job.assert_writer_stopped()
    job.assert_queues_closed()


def test_writer_start_failure_closes_queues_without_starting_workers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = _SingleJobRun(monkeypatch)
    job.writer.start.side_effect = RuntimeError("writer could not start")

    with pytest.raises(RuntimeError, match="writer could not start"):
        job.run()

    job.worker.start.assert_not_called()
    job.writer.join.assert_not_called()
    job.assert_queues_closed()


def test_worker_start_failure_stops_writer_and_closes_queues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = _SingleJobRun(monkeypatch)
    job.worker.start.side_effect = RuntimeError("worker could not start")

    with pytest.raises(RuntimeError, match="worker could not start"):
        job.run()

    job.worker.join.assert_not_called()
    job.assert_writer_stopped()
    job.assert_queues_closed()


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


@pytest.mark.parametrize(
    "return_objs",
    [None, {"reportUrls": [("report", "https://example.test/report")]}],
)
def test_process_jobs_preserves_job_results_and_report_urls(
    monkeypatch: pytest.MonkeyPatch,
    return_objs: typing.Optional[JobReturnData],
) -> None:
    job = _SingleJobRun(monkeypatch)
    job_metadata = JobRunMetadata(
        timing=TimingHierarchy(
            total=TimeEntry(
                label="job",
                info=TimeInfo(start=0, end=0),
            ),
            children=[],
        ),
        return_objs=return_objs,
    )
    job.result_q.get.return_value = (0, job_metadata, None)

    error = job.run()

    assert error is None
    assert job.metadata.job_metadatas == [job_metadata]
    expected_reports = return_objs["reportUrls"] if return_objs is not None else []
    assert job.metadata.reports == expected_reports
    job.record_timing.assert_called_once_with("job", sub_tree=job_metadata.timing)
    job.killpg.assert_not_called()
    job.worker.join.assert_called_once_with(timeout=1.0)
    job.assert_writer_stopped()
    job.assert_queues_closed()
