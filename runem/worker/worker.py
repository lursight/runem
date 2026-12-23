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
from runem.log import log
from runem.report.metrics.time_child_recorder import RecordTimeChildFn
from runem.report.runem_metrics import PhaseRunMetadataEntry
from runem.run_command import RunemJobError
from runem.types.common import PhaseName
from runem.types.filters import FilePathListLookup
from runem.types.runem_config import Jobs
from runem.ux.blocking_print import RICH_CONSOLE
from runem.ux.printable_set import printable_set_coloured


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


def _signal_worker_tree(worker: multiprocessing.Process, sig: signal.Signals) -> None:
    """Signal a worker's process group, falling back to the worker alone."""
    if worker.pid is None:
        return
    if os.name == "posix":
        try:
            # cspell:disable-next-line
            os.killpg(worker.pid, sig)
            return
        except ProcessLookupError:
            pass
    if not worker.is_alive():
        return
    if sig != signal.SIGKILL:
        worker.terminate()
        return
    worker.kill()


def _worker_tree_is_alive(worker: multiprocessing.Process) -> bool:
    """Check whether a worker or its process group still has live members."""
    if worker.is_alive():
        return True
    if os.name != "posix" or worker.pid is None:
        return False
    try:
        # cspell:disable-next-line
        os.killpg(worker.pid, 0)
    except ProcessLookupError:
        return False
    return True


def _stop_workers(workers: typing.List[multiprocessing.Process]) -> None:
    """Stop workers and their job subprocesses, then reap the workers."""
    for worker in workers:
        _signal_worker_tree(worker, signal.SIGTERM)
    stop_deadline = time.monotonic() + 1
    while time.monotonic() < stop_deadline and any(
        _worker_tree_is_alive(worker) for worker in workers
    ):
        for worker in workers:
            if worker.is_alive():
                worker.join(timeout=0.05)
        time.sleep(0.05)
    for worker in workers:
        if _worker_tree_is_alive(worker):
            if os.name != "posix":
                worker.kill()
                continue
            _signal_worker_tree(worker, signal.SIGKILL)
    for worker in workers:
        worker.join()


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
    """Execute each given job asynchronously.

    This is where the major real-world time savings happen, and it could be
    better, much, much better.

    TODO: this is where we do the scheduling, if we wanted to be smarter about
          it and, for instance, run the longest-running job first with quicker
          jobs completing around it, then we would work out that schedule here.

    returns the exception if the any of sub-procs fails, None otherwise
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

    subprocess_error: typing.Optional[RunemJobError] = None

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
    workers_cleaned = False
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
            _stop_workers(workers)
        else:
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
        workers_cleaned = True
    finally:
        if not workers_cleaned:
            _stop_workers(workers)
        for worker in workers:
            worker.join()
        if terminal_writer_started:
            status_q.put(None)
            terminal_writer_process.join()
        task_q.close()
        result_q.close()
        status_q.close()
        ready_q.close()

    return subprocess_error
