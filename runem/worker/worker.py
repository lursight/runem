from __future__ import annotations

import contextlib
import multiprocessing
import time
import typing
from itertools import repeat
from multiprocessing.managers import DictProxy, ValueProxy

from rich.spinner import Spinner
from rich.status import Status
from rich.text import Text

from runem.config.config_metadata import ConfigMetadata
from runem.execute.job_execute import job_execute
from runem.log import log
from runem.report.metrics.time_child_recorder import RecordTimeChildFn
from runem.report.runem_metrics import JobRunMetadata, PhaseRunMetadataEntry
from runem.run_command import RunemJobError
from runem.types.common import PhaseName
from runem.types.filters import FilePathListLookup
from runem.types.runem_config import Jobs
from runem.ux.blocking_print import RICH_CONSOLE
from runem.ux.printable_set import printable_set_coloured


def _update_progress(
    phase: str,
    running_jobs: typing.Dict[str, str],
    completed_jobs: typing.Dict[str, str],
    all_jobs: Jobs,
    is_running: ValueProxy[bool],
    num_workers: int,
    show_spinner: bool,
) -> None:
    """Updates progress report periodically for running tasks.

    Args:
        phase (str): The currently running phase.
        running_jobs (Dict[str, str]): The currently running jobs.
        completed_jobs (Dict[str, str]): The jobs that have finished work.
        all_jobs (Jobs): All jobs, encompassing both completed and running jobs.
        is_running (ValueProxy[bool]): Flag indicating if jobs are still running.
        num_workers (int): Indicates the number of workers performing the jobs.
        show_spinner (bool): Whether to show the animated spinner or not.
    """
    last_running_jobs_set: typing.Set[str] = set()

    # Using the `rich` module to show a loading spinner on console
    spinner_ctx: typing.Union[Status, typing.ContextManager[None]] = (
        RICH_CONSOLE.status(Spinner("dots", text="Starting tasks..."))
        if show_spinner
        else contextlib.nullcontext()
    )

    with spinner_ctx:
        while is_running.value:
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
            if not show_spinner and last_running_jobs_set != running_jobs_set:
                RICH_CONSOLE.log(report)
                last_running_jobs_set = running_jobs_set

            # Sleep for reduced CPU usage
            time.sleep(0.1)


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

    with multiprocessing.Manager() as manager:
        running_jobs: DictProxy[typing.Any, typing.Any] = manager.dict()
        completed_jobs: DictProxy[typing.Any, typing.Any] = manager.dict()
        is_running: ValueProxy[bool] = manager.Value("b", True)

        terminal_writer_process = multiprocessing.Process(
            target=_update_progress,
            args=(
                phase,
                running_jobs,
                completed_jobs,
                jobs,
                is_running,
                num_concurrent_procs,
                show_spinner,
            ),
        )
        terminal_writer_process.start()

        try:
            with multiprocessing.Pool(processes=num_concurrent_procs) as pool:
                # use starmap so we can pass down the job-configs and the args and the files
                result: typing.List[JobRunMetadata] = pool.starmap(
                    job_execute,  # no kwargs passed for jobs here
                    zip(
                        jobs,
                        repeat(running_jobs),
                        repeat(completed_jobs),
                        repeat(config_metadata),
                        repeat(file_lists),
                        repeat(None),  # <- metadata
                    ),
                )
                in_out_single_phase_metadata.job_metadatas.extend(result)
                for job_metadata in result:
                    record_job_timing(
                        job_metadata.timing.total.label,
                        sub_tree=job_metadata.timing,
                    )
                    if job_metadata.return_objs:
                        in_out_single_phase_metadata.reports.extend(
                            job_metadata.return_objs.get("reportUrls", [])
                        )
        except RunemJobError as err:  # pylint: disable=broad-exception-caught
            subprocess_error = err
        finally:
            # Signal the terminal_writer process to exit
            is_running.value = False
            terminal_writer_process.join()

    return subprocess_error
