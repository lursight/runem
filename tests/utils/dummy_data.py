"""Dummy data utils for tests."""

import pathlib
import typing

from typing_extensions import Unpack

from runem.config.config_metadata import ConfigMetadata
from runem.hook.hook_name import HookName
from runem.job.job import Job
from runem.job.job_args import JobArgs
from runem.job.job_options.informative_dict import ReadOnlyInformativeDict
from runem.job.job_return import JobReturn
from runem.report.metrics.time_entry import TimeEntry
from runem.report.metrics.time_entry_recorder import RecordTimeEntryFn
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo
from runem.report.runem_metrics import JobRunMetadata, PhaseRunMetadataEntry
from runem.runem import (
    MainReturnType,
)
from runem.types.runem_config import (
    Config,
    GlobalSerialisedConfig,
    HookSerialisedConfig,
    JobConfig,
    JobSerialisedConfig,
    UserConfigMetadata,
)
from tests.utils.gen_dummy_config_metadata import gen_dummy_config_metadata
from tests.utils.intentional_test_error import IntentionalTestError


def _do_nothing_record_sub_job_time_fn(
    _label: str,
    _info: TimeInfo,
) -> None:  # pragma: no cover
    """A `record_sub_job_time` function that does nothing for testing."""
    pass


_do_nothing_record_sub_job_time: RecordTimeEntryFn = _do_nothing_record_sub_job_time_fn


def dummy_job_print_dummy_job(
    **kwargs: Unpack[JobArgs],
) -> None:  # pragma: no cover
    """A simple job-fn that just prints 'dummy job' to stdout."""
    print("dummy job")


DUMMY_JOB_CONFIG_ADDR: JobConfig = {
    "addr": {
        "file": __file__,
        "function": "dummy_job_print_dummy_job",
    },
    "label": "dummy job config with addr, label and when (phase and tags)",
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

MOCK_JOB_EXECUTE_INNER_RET: JobRunMetadata = JobRunMetadata(
    timing=TimingHierarchy(
        total=TimeEntry(
            label="mocked job run",
            info=TimeInfo(start=0, end=0),
        ),
        children=[],
    ),
    return_objs=None,
)

MOCK_USER_LOCAL_HOOK: HookSerialisedConfig = {
    "hook": {
        "command": "echo 'mock user local hook'",
        "hook_name": HookName.ON_EXIT,
    }
}

MOCK_USER_HOME_DIR_HOOK: HookSerialisedConfig = {
    "hook": {
        "command": "echo 'mock user home-dir hook'",
        "hook_name": HookName.ON_EXIT,
    }
}

MOCK_USER_LOCAL_CONFIG: Config = [
    MOCK_USER_LOCAL_HOOK,
]
MOCK_USER_HOME_DIR_CONFIG: Config = [
    MOCK_USER_HOME_DIR_HOOK,
]

MOCK_USER_CONFIGS_METADATA: UserConfigMetadata = [
    (MOCK_USER_LOCAL_CONFIG, pathlib.Path("local-user-config.yml")),
    (MOCK_USER_HOME_DIR_CONFIG, pathlib.Path("local-user-home-dir-config.yml")),
]

# Serialised job-config
DUMMY_GLOBAL_S_CONFIG: GlobalSerialisedConfig = {
    "config": {
        "phases": (
            "dummy phase 1",
            "dummy phase 2",
        ),
        "files": [],
        "min_version": None,
        "options": [
            {
                "option": {
                    "default": True,
                    "desc": "a dummy option description",
                    "aliases": [
                        "dummy option 1 multi alias 1",
                        "dummy option 1 multi alias 2",
                        "x",
                    ],
                    "alias": "dummy option alias 1",
                    "name": "dummy option 1 - complete option",
                    "type": "bool",
                }
            },
            {
                "option": {
                    "default": True,
                    "name": "dummy option 2 - minimal",
                    "type": "bool",
                }
            },
        ],
    }
}

# Numbered job configs
DUMMY_JOB_S_CONFIG_1_ADDR: JobSerialisedConfig = {
    "job": {
        "addr": {
            "file": __file__,
            "function": "dummy_job_print_dummy_job",
        },
        "label": "dummy job label 1",
        "when": {
            "phase": "dummy phase 1",
            "tags": set(
                (
                    "dummy tag 1",
                    "dummy tag 2",
                    "tag only on job 1",
                )
            ),
        },
    }
}
DUMMY_JOB_S_CONFIG_2_ADDR: JobSerialisedConfig = {
    "job": {
        "addr": {
            "file": __file__,
            "function": "dummy_job_print_dummy_job",
        },
        "label": "dummy job label 2",
        "when": {
            "phase": "dummy phase 2",
            "tags": set(
                (
                    "dummy tag 1",
                    "dummy tag 2",
                    "tag only on job 2",
                )
            ),
        },
    }
}
# A simple command serialised config
DUMMY_JOB_S_CONFIG_3_COMMAND: JobSerialisedConfig = {
    "job": {
        "command": 'echo "hello world!"',
        "label": "hello world",
        "when": {
            "phase": "dummy phase 2",
            "tags": set(
                (
                    "dummy tag 1",
                    "dummy tag 2",
                )
            ),
        },
    }
}
# A simple module serialised config
DUMMY_JOB_S_CONFIG_4_MODULE: JobSerialisedConfig = {
    "job": {
        "module": "tests.utils.dummy_data.dummy_job_print_dummy_job",
        "label": "dummy job label 4 (module fn lookup)",
        "when": {
            "phase": "dummy phase 2",
            "tags": set(
                (
                    "dummy tag 1",
                    "dummy tag 2",
                    "tag only on job 4",
                )
            ),
        },
    }
}

# Same as DUMMY_JOB_S_CONFIG_3_COMMAND but with minimal data, bare bones, as the docs describe
DUMMY_JOB_S_CONFIG_MINIMAL_COMMAND: JobSerialisedConfig = {
    "job": {
        "command": 'echo "hello world!"',
    }
}

# A full runem config
DUMMY_FULL_CONFIG_TYPICAL: Config = [
    # Global Config first
    DUMMY_GLOBAL_S_CONFIG,
    # N-jobs
    DUMMY_JOB_S_CONFIG_1_ADDR,
    DUMMY_JOB_S_CONFIG_2_ADDR,
    DUMMY_JOB_S_CONFIG_3_COMMAND,
]

DUMMY_MAIN_RETURN: MainReturnType = (
    gen_dummy_config_metadata(),  # ConfigMetadata,
    {
        "dummy phase 1": PhaseRunMetadataEntry(
            timings=[], reports=[], job_metadatas=[]
        ),
        "_app": PhaseRunMetadataEntry(timings=[], reports=[], job_metadatas=[]),
    },
    IntentionalTestError(),
)
DUMMY_CONFIG_METADATA: ConfigMetadata = gen_dummy_config_metadata()


TESTS_ROOT_PATH: pathlib.Path = pathlib.Path(__file__).parent  # <checkout>/tests

DUMMY_JOB_K_ARGS: JobArgs = {
    "config_metadata": DUMMY_CONFIG_METADATA,
    "file_list": [
        __file__,
    ],
    "job": DUMMY_JOB_CONFIG_ADDR,
    "label": Job.get_job_name(DUMMY_JOB_CONFIG_ADDR),
    "options": ReadOnlyInformativeDict(DUMMY_CONFIG_METADATA.options),
    "procs": DUMMY_CONFIG_METADATA.args.procs,
    "record_sub_job_time": _do_nothing_record_sub_job_time,
    "root_path": TESTS_ROOT_PATH,
    "verbose": False,
}
