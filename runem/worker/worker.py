from __future__ import annotations

import contextlib
import multiprocessing
import os
import signal
import time
import typing
from multiprocessing.queues import Queue
from queue import Empty

from rich.spinner import Spinner
from rich.status import Status
from rich.text import Text

from runem.config.config_metadata import ConfigMetadata
from runem.execute.job_execute import job_execute
from runem.log import log, warn
from runem.report.metrics.time_child_recorder import RecordTimeChildFn
from runem.report.runem_metrics import PhaseRunMetadataEntry
from runem.run_command import RunemJobError
from runem.types.common import PhaseName
from runem.types.filters import FilePathListLookup
from runem.types.runem_config import Jobs
from runem.ux.blocking_print import RICH_CONSOLE
from runem.ux.printable_set import printable_set_coloured

_PROGRESS_JOIN_TIMEOUT_SECONDS = 1.0


def _update_progress(
    phase: str,
    status_q: Queue[typing.Any],
    all_jobs: Jobs,
    num_workers: int,
    show_spinner: bool,
) -> None:
    """Render job progress from status events sent by worker processes.

    Args:
        phase (str): The currently running phase.
        status_q: Queue of job status events; None stops the progress writer.
        all_jobs (Jobs): All jobs, encompassing both completed and running jobs.
        num_workers (int): Indicates the number of workers performing the jobs.
        show_spinner (bool): Whether to show the animated spinner or not.
    """
    running_jobs: typing.Dict[str, str] = {}
    completed_jobs: typing.Dict[str, str] = {}
    last_running_jobs_set: typing.Set[str] = set()

    # Using the `rich` module to show a loading spinner on console
    spinner_ctx: typing.Union[Status, typing.ContextManager[None]] = (
        RICH_CONSOLE.status(Spinner("dots", text="Starting tasks..."))
        if show_spinner
        else contextlib.nullcontext()
    )

    with spinner_ctx:
        while True:
            try:
                status_event = status_q.get(timeout=0.1)
            except Empty:
                continue
            if status_event is None:
                break

            status, job_id, job_name = status_event
            if status == "started":
                running_jobs[job_id] = job_name
            elif status == "completed":
                completed_jobs[job_id] = job_name
                running_jobs.pop(job_id, None)

            running_jobs_set: typing.Set[str] = set(running_jobs.values())

            # Progress report
            progress: str = f"{len(completed_jobs)}/{len(all_jobs)}"
            running_jobs_list = printable_set_coloured(
                running_jobs_set,
                "blue",
            )  # Reflect current running jobs accurately
            report: str = (
                f"[green]{phase}[/green]: {progress}({num_workers}): "
                f"{running_jobs_list}"
            )
            if show_spinner:
                assert isinstance(spinner_ctx, Status)
                spinner_ctx.update(Text.from_markup(report))
                continue
            if last_running_jobs_set != running_jobs_set:
                RICH_CONSOLE.log(report)
                last_running_jobs_set = running_jobs_set


def worker_main(
    task_q: Queue[typing.Any],
    result_q: Queue[typing.Any],
    status_q: Queue[typing.Any],
    config_metadata: ConfigMetadata,
    file_lists: FilePathListLookup,
) -> None:
    """Worker loop that runs indexed jobs until it receives a sentinel task.

    Args:
        task_q: Shared queue of (index, job) pairs. A None job signals termination.
        result_q: Shared queue where the worker puts the results (or exceptions).
        status_q: Queue where job lifecycle events are sent to the progress writer.
        config_metadata: Configuration data to pass to each job.
        file_lists: Additional data for the job.

    The worker reads indexed jobs until it receives the sentinel. It reports
    each result or a serialisable error payload to the parent process.
    """
    while True:
        job_index, job = task_q.get()
        if job is None:
            break
        try:
            res = job_execute(
                job,
                {},
                {},
                config_metadata,
                file_lists,
                None,
                status_callback=lambda status, job_id, job_name: status_q.put(
                    (status, job_id, job_name)
                ),
            )
            result_q.put((job_index, res, None))
        except RunemJobError as err:
            # RunemJobError's constructor has fields beyond Exception.args, so
            # send a base instance with the same user-facing details.
            result_q.put(
                (
                    job_index,
                    None,
                    (str(err), err.stdout, err.job_name),
                )
            )


def _worker_process_entry(
    ready_q: Queue[typing.Any],
    task_q: Queue[typing.Any],
    result_q: Queue[typing.Any],
    status_q: Queue[typing.Any],
    config_metadata: ConfigMetadata,
    file_lists: FilePathListLookup,
) -> None:
    """Create a process group for the worker and report when it is ready."""
    if os.name == "posix":
        # Job commands inherit this group, allowing the parent to stop their
        # entire process tree when a sibling job fails.
        # cspell:disable-next-line
        os.setsid()
    # cspell:disable-next-line
    ready_q.put(os.getpid())
    worker_main(
        task_q,
        result_q,
        status_q,
        config_metadata,
        file_lists,
    )


def _process_may_be_alive(process: multiprocessing.Process) -> bool:
    """Keep trying to stop a child if we cannot confirm that it exited."""
    try:
        return process.is_alive()
    except OSError as err:
        warn(f"could not check process pid {process.pid}: {err}")
        return True


def _signal_worker_process(
    worker: multiprocessing.Process, send_signal: typing.Callable[[], None]
) -> None:
    """Signal the known child process without targeting its process group."""
    if not _process_may_be_alive(worker):
        return
    try:
        send_signal()
    except OSError as err:
        warn(f"could not signal worker pid {worker.pid}: {err}")


def _signal_worker_tree(
    worker: multiprocessing.Process,
    sig: signal.Signals,
) -> typing.Literal["group", "worker-only"]:
    """Signal the worker and return which processes we can still monitor."""
    if worker.pid is None:
        return "worker-only"
    send_signal = worker.terminate if sig == signal.SIGTERM else worker.kill
    if os.name != "posix":
        _signal_worker_process(worker, send_signal)
        return "worker-only"
    try:
        # cspell:disable-next-line
        os.killpg(worker.pid, sig)
    except ProcessLookupError:
        # A newly started worker may still be creating its process group.
        _signal_worker_process(worker, send_signal)
    except OSError as err:
        warn(
            f"cannot signal worker process group {worker.pid}; "
            f"descendants may remain: {err}"
        )
        _signal_worker_process(worker, send_signal)
        return "worker-only"
    return "group"


def _worker_tree_status(
    worker: multiprocessing.Process,
    direct_only: typing.AbstractSet[multiprocessing.Process],
) -> typing.Literal["alive", "gone", "inaccessible"]:
    """Check for surviving descendants only when we can access the group."""
    if _process_may_be_alive(worker):
        return "alive"
    if worker in direct_only or worker.pid is None:
        return "gone"
    try:
        # cspell:disable-next-line
        os.killpg(worker.pid, 0)
    except ProcessLookupError:
        return "gone"
    except OSError as err:
        warn(
            f"cannot check worker process group {worker.pid}; "
            f"descendants may remain: {err}"
        )
        return "inaccessible"
    return "alive"


def _request_worker_shutdown(
    workers: typing.List[multiprocessing.Process],
) -> typing.Set[multiprocessing.Process]:
    """Ask each worker to stop and remember which need direct signalling."""
    direct_only = set()
    for worker in workers:
        if _signal_worker_tree(worker, signal.SIGTERM) == "worker-only":
            direct_only.add(worker)
    return direct_only


def _wait_for_worker_shutdown(
    workers: typing.List[multiprocessing.Process],
    direct_only: typing.Set[multiprocessing.Process],
) -> None:
    """Poll all workers against one shared deadline before escalating."""
    stop_deadline = time.monotonic() + 1
    while time.monotonic() < stop_deadline:
        still_stopping = False
        for worker in workers:
            status = _worker_tree_status(worker, direct_only)
            if status == "inaccessible":
                direct_only.add(worker)
            elif status == "alive":
                still_stopping = True
        if not still_stopping:
            break
        time.sleep(0.05)


def _force_stop_remaining_workers(
    workers: typing.List[multiprocessing.Process],
    direct_only: typing.Set[multiprocessing.Process],
) -> None:
    """Escalate to kill without signalling groups whose access was denied."""
    for worker in workers:
        if worker in direct_only:
            _signal_worker_process(worker, worker.kill)
        elif _worker_tree_status(worker, direct_only) == "alive":
            _signal_worker_tree(worker, signal.SIGKILL)


def _reap_workers(workers: typing.List[multiprocessing.Process]) -> None:
    """Reap each worker within a fixed deadline and report a stuck child."""
    for worker in workers:
        try:
            worker.join(timeout=1.0)
        except OSError as err:
            warn(f"could not reap worker pid {worker.pid}: {err}")
            continue
        if _process_may_be_alive(worker):
            warn(
                f"worker pid {worker.pid} did not exit after shutdown; descendants may remain"
            )


def _stop_workers(workers: typing.List[multiprocessing.Process]) -> None:
    """Stop worker groups best-effort, then reap each child process."""
    direct_only = _request_worker_shutdown(workers)
    _wait_for_worker_shutdown(workers, direct_only)
    _force_stop_remaining_workers(workers, direct_only)
    _reap_workers(workers)


def _stop_progress_process(
    process: multiprocessing.Process,
    status_q: Queue[typing.Any],
) -> None:
    """Stop the progress writer without allowing cleanup to hang forever."""
    try:
        status_q.put(None)
    except OSError as err:
        warn(f"could not signal progress writer pid {process.pid}: {err}")
    try:
        process.join(timeout=_PROGRESS_JOIN_TIMEOUT_SECONDS)
    except OSError as err:
        warn(f"could not join progress writer pid {process.pid}: {err}")
    if _process_may_be_alive(process):
        try:
            process.terminate()
            process.join(timeout=_PROGRESS_JOIN_TIMEOUT_SECONDS)
        except OSError as err:
            warn(f"could not terminate progress writer pid {process.pid}: {err}")
    if _process_may_be_alive(process):
        warn(f"progress writer pid {process.pid} did not exit after shutdown")


def _close_queue(queue: Queue[typing.Any], queue_name: str) -> None:
    """Close one worker queue without interrupting cleanup of the others."""
    try:
        queue.close()
    except OSError as err:
        warn(f"could not close {queue_name} queue: {err}")


def _wait_for_workers_ready(
    ready_q: Queue[typing.Any],
    workers: typing.List[multiprocessing.Process],
) -> None:
    """Wait until every worker has created its process group."""
    ready_workers: typing.Set[int] = set()
    while len(ready_workers) < len(workers):
        try:
            ready_workers.add(ready_q.get(timeout=0.1))
        except Empty as err:
            if any(worker.exitcode is not None for worker in workers):
                raise RuntimeError(
                    "A runem worker exited before creating its process group"
                ) from err


def _collect_job_results(
    result_q: Queue[typing.Any],
    workers: typing.List[multiprocessing.Process],
    job_count: int,
) -> typing.Tuple[typing.List[typing.Any], typing.Optional[RunemJobError]]:
    """Collect indexed job results and detect workers that exit unexpectedly."""
    ordered_results: typing.List[typing.Any] = [None] * job_count
    received_results = 0
    while received_results < job_count:
        try:
            job_index, result, error_payload = result_q.get(timeout=0.1)
        except Empty as err:
            if any(worker.exitcode not in (None, 0) for worker in workers) or all(
                worker.exitcode is not None for worker in workers
            ):
                raise RuntimeError(
                    "A runem worker exited before returning its job result"
                ) from err
            continue
        if error_payload is not None:
            error_message, error_stdout, error_job_name = error_payload
            return ordered_results, RunemJobError(
                error_message,
                error_stdout,
                error_job_name,
            )
        ordered_results[job_index] = result
        received_results += 1
    return ordered_results, None


def _process_jobs(
    config_metadata: ConfigMetadata,
    file_lists: FilePathListLookup,
    in_out_single_phase_metadata: PhaseRunMetadataEntry,
    phase: PhaseName,
    jobs: Jobs,
    show_spinner: bool,
    record_job_timing: RecordTimeChildFn,
) -> typing.Optional[RunemJobError]:
    """Run jobs concurrently and record their results in submission order.

    Return the first job error received, or None on success. Startup and
    collection exceptions propagate after cleanup.
    """
    max_num_concurrent_procs: int = (
        config_metadata.args.procs
        if config_metadata.args.procs != -1
        else multiprocessing.cpu_count()
    )
    num_concurrent_procs: int = min(max_num_concurrent_procs, len(jobs))
    log(
        (
            f"Running '[green]{phase}[/green]' with {num_concurrent_procs} workers (of "
            f"{max_num_concurrent_procs} max) processing {len(jobs)} jobs"
        )
    )

    task_q: Queue[typing.Any] = multiprocessing.Queue()
    result_q: Queue[typing.Any] = multiprocessing.Queue()
    status_q: Queue[typing.Any] = multiprocessing.Queue()
    ready_q: Queue[typing.Any] = multiprocessing.Queue()
    terminal_writer_process = multiprocessing.Process(
        target=_update_progress,
        args=(phase, status_q, jobs, num_concurrent_procs, show_spinner),
    )
    workers: typing.List[multiprocessing.Process] = []
    terminal_writer_started = False
    jobs_succeeded = False
    try:
        terminal_writer_process.start()
        terminal_writer_started = True
        for _ in range(num_concurrent_procs):
            worker = multiprocessing.Process(
                target=_worker_process_entry,
                args=(
                    ready_q,
                    task_q,
                    result_q,
                    status_q,
                    config_metadata,
                    file_lists,
                ),
                # Unlike Pool workers, these processes may start job subprocesses.
                daemon=False,
            )
            worker.start()
            workers.append(worker)

        _wait_for_workers_ready(ready_q, workers)

        for job_index, job in enumerate(jobs):
            task_q.put((job_index, job))
        for _ in workers:
            task_q.put((None, None))

        ordered_results, subprocess_error = _collect_job_results(
            result_q,
            workers,
            len(jobs),
        )
        if subprocess_error is not None:
            return subprocess_error

        in_out_single_phase_metadata.job_metadatas.extend(ordered_results)
        for job_metadata in ordered_results:
            record_job_timing(
                job_metadata.timing.total.label,
                sub_tree=job_metadata.timing,
            )
            if job_metadata.return_objs:
                in_out_single_phase_metadata.reports.extend(
                    job_metadata.return_objs.get("reportUrls", [])
                )
        jobs_succeeded = True
    finally:
        if jobs_succeeded:
            _reap_workers(workers)
        else:
            _stop_workers(workers)
        if terminal_writer_started:
            _stop_progress_process(terminal_writer_process, status_q)
        _close_queue(task_q, "task")
        _close_queue(result_q, "result")
        _close_queue(status_q, "status")
        _close_queue(ready_q, "ready")

    return None
