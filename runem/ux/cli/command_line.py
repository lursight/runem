import argparse
import importlib
import os
import pathlib
import sys
import typing

from runem.config.config_metadata import ConfigMetadata
from runem.log import error, log
from runem.runem_version import get_runem_version
from runem.types.common import JobNames
from runem.types.runem_config import OptionConfig
from runem.ux.printable_set import printable_set


def _static_values_completer(
    values: typing.Iterable[str],
) -> typing.Callable[..., typing.List[str]]:
    """Return an argcomplete-compatible completer for fixed values.

    We use this for config-derived sets (jobs/tags/phases) so completions stay
    in sync with the active `.runem.yml`.
    """
    options_sorted = sorted(set(values))

    def _completer(prefix: str, **_: typing.Any) -> typing.List[str]:
        return [option for option in options_sorted if option.startswith(prefix)]

    return _completer


def _set_argcomplete_completer(
    action: argparse.Action,
    values: typing.Iterable[str],
) -> None:
    """Attach a dynamic completer to an argparse action.

    `argparse.Action` does not declare a `completer` attribute, but argcomplete
    supports it. We intentionally attach the attribute at runtime.
    """
    action_any: typing.Any = action
    action_any.completer = _static_values_completer(values)


class HelpFormatterFixedWidth(argparse.HelpFormatter):
    """This works around test issues via constant width helo output.

    This ensures that we get more constant for help-text by fixing the width to
    something reasonable.
    """

    def __init__(self, prog: typing.Any) -> None:
        # Override the default width with a fixed width, for tests.
        super().__init__(
            prog,
            # Pretty wide so we do not get wrapping on directories
            # or process-count output.
            width=1000,
        )


def _get_argparse_help_formatter() -> typing.Any:
    """Returns a help-formatter for argparse.

    This is for tests only to fake terminals of a constant with when rendering help
    output.
    """
    # Check environment variable to see if we're in tests and need a fixed width
    # help output.
    use_fixed_width = os.getenv("RUNEM_FIXED_HELP_WIDTH", None)

    if use_fixed_width:
        # Use custom formatter with the width specified in the environment variable
        return lambda prog: HelpFormatterFixedWidth(  # pylint: disable=unnecessary-lambda
            prog
        )

    # Use default formatter
    return argparse.HelpFormatter


def error_on_log_logic(verbose: bool, silent: bool) -> None:
    """Simply errors if we get logical inconsistencies in the logging-logic."""
    if verbose and silent:
        log("cannot parse '--verbose' and '--silent'")
        # error exit
        sys.exit(1)


class RunemArgsParse:
    """Parses the args and defines the filter inputs.

    Generates args based upon the config, parsing the cli args and return the filters to
    be used when selecting jobs.

    Returns the parsed args, the jobs_names_to_run, job_phases_to_run, job_tags_to_run.

    Completion note:
    This parser is also used by argcomplete. During tab-completion, argcomplete
    asks this parser for candidates and exits early; normal command execution
    does not continue.
    """

    args: typing.Optional[argparse.Namespace]
    _cfg_filepath: pathlib.Path
    _parser: argparse.ArgumentParser

    def __init__(self, cfg_filepath: pathlib.Path) -> None:
        self.args = None
        self._cfg_filepath = cfg_filepath
        self._define_args_built_ins()

    def parse_early(self, argv: typing.List[str]) -> None:
        """Parse built-in args early.

        Because we want to be able to show logging whilst parsing .runem.yml
        config, we need to check the state of the logging-verbosity switches
        here, manually, as well.
        """
        self.args = self._parse(
            argv,
            allow_unknown=True,  # do not do a full parse, just the built-ins
        )

    def parse_with_config(
        self,
        argv: typing.List[str],
        config_metadata: ConfigMetadata,
    ) -> None:
        """Do the full arg-parsing and `--help` generation.

        This couples ConfigMetadata to argparse.
        """
        self._define_args_from_config(config_metadata)
        args: argparse.Namespace = self._parse(
            argv,
            allow_unknown=False,  # catch bad cli switches
        )
        # Keep explicit-option presence on the dynamic Namespace because argparse's
        # defaults expand --tags and --jobs to every configured value. Those expanded
        # values cannot tell logging whether the user supplied either option.
        args.tags_given_on_cli = _option_was_provided(argv, "--tags")
        args.jobs_given_on_cli = _option_was_provided(argv, "--jobs")

        if not _validate_filters(config_metadata, args):
            sys.exit(1)
        self.args = args

    def _define_args_built_ins(self) -> None:
        """Defines the built-in runem args.

        These are the args that control runem, not those generated from the
        loaded project's config.

        We need to do have 2 phases of args loading, so this is called twice.
              1st pass: Specifies and populates the inbuilt-args used to
                        control how and where the config is loaded.
              2nd pass: Defines the config-specific runem control like:
                            - jobs
                            - tags
                            - filters
                            - options

         NOTE: A secondary consideration is we need to stop argparse's `help`
              action exiting early with *only* the help text for the inbuilt
              args.
        """
        self._parser = argparse.ArgumentParser(
            add_help=False,
            description="Runs the Lursight Lang test-suite",
            formatter_class=_get_argparse_help_formatter(),
        )

        # define the `--help` args group first
        # NOTE: this will be added to in the 2nd phase, causing an
        #       print-help-and-exit action (argparse's default `help` action)
        self._help_args_group = self._parser.add_argument_group(
            title="help",
            description="Help and version information",
        )
        ux_args_group = self._parser.add_argument_group(
            title="ux",
            description="Terminal display and diagnostic options",
        )
        logging_args_group = self._parser.add_argument_group(
            title="logging",
            description="Control Runem's log output",
        )
        filters_args_group = self._parser.add_argument_group(
            title="filters",
            description="Choose which files and jobs Runem checks",
        )

        # Define runem's inbuilt args
        inbuilt_args = self._parser.add_argument_group(
            title="runem inbuilt",
            description=(
                "Options to control Runem itself, its config location, and resources"
            ),
        )

        ux_args_group.add_argument(
            "--call-graphs",
            dest="generate_call_graphs",
            action=argparse.BooleanOptionalAction,
            default=False,
            required=False,
        )

        filters_args_group.add_argument(
            "-f",
            "--modified-files",
            dest="check_modified_files",
            help="only use files that have changed",
            action=argparse.BooleanOptionalAction,
            default=False,
            required=False,
        )

        filters_args_group.add_argument(
            "-h",
            "--git-head-files",
            dest="check_head_files",
            help="fast run of files",
            action=argparse.BooleanOptionalAction,
            default=False,
            required=False,
        )
        filters_args_group.add_argument(
            "--always-files",
            dest="always_files",
            help=(
                "list of paths/files to always check (overriding -f/-h), if the path "
                "matches the filter regex and if file-paths exist"
            ),
            nargs="+",
            default=None,
            required=False,
        )

        filters_args_group.add_argument(
            "--git-files-since-branch",
            dest="git_since_branch",
            help=(
                "Get the list of paths/files changed between a branch, e.g., since "
                "'origin/main'. Useful for checking files changed before pushing."
            ),
            default=None,  # Default to None if no branch is specified
            required=False,  # Not required, users may not want to specify a branch
            type=str,  # Accepts a string input representing the branch name
        )

        inbuilt_args.add_argument(
            "--procs",
            "-j",
            # "-n",
            dest="procs",
            default=-1,
            help=(
                "the number of concurrent test jobs to run, -1 runs all test jobs "
                f"at the same time ({os.cpu_count()} cores available)"
            ),
            required=False,
            type=int,
        )

        ux_args_group.add_argument(
            "--gantt",
            dest="show_gantt",
            action=argparse.BooleanOptionalAction,
            default=False,
            help="also show a terminal timeline of phases, jobs, and commands",
            required=False,
        )

        config_dir: pathlib.Path = _get_config_dir(self._cfg_filepath)
        inbuilt_args.add_argument(
            "--root",
            dest="root_path",
            default=config_dir,
            help=(
                "which dir to use as the base-dir for testing, "
                f"defaults to directory containing the config '{config_dir}'"
            ),
            required=False,
        )

        inbuilt_args.add_argument(
            "--root-show",
            dest="show_root_path_and_exit",
            help="show the root-path of runem and exit",
            action=argparse.BooleanOptionalAction,
            default=False,
            required=False,
        )

        logging_args_group.add_argument(
            "--silent",
            "-s",
            dest="silent",
            action=argparse.BooleanOptionalAction,
            default=False,
            help=("Whether to show warning messages or not. "),
            required=False,
        )

        ux_args_group.add_argument(
            "--spinner",
            dest="show_spinner",
            action=argparse.BooleanOptionalAction,
            default=True,
            help=(
                "Whether to show the progress spinner or not. "
                "Helps reduce log-spam in ci/cd."
            ),
            required=False,
        )

        logging_args_group.add_argument(
            "--verbose",
            dest="verbose",
            help="runs runem in in verbose mode, and streams jobs stdout/stderr to console",
            action=argparse.BooleanOptionalAction,
            default=False,
            required=False,
        )

        inbuilt_args.add_argument(
            "--version",
            "-v",
            dest="show_version_and_exit",
            help="show the version of runem and exit",
            action=argparse.BooleanOptionalAction,
            default=False,
            required=False,
        )

    def _define_args_from_config(  # pylint: disable=too-many-statements
        self,
        config_metadata: ConfigMetadata,
    ) -> None:
        """Use the loaded config for project-specific args in `--help` and cli.

        Args:
            config_metadata: the loaded config for populating available jobs,
                             tags, etc.
        """
        # First define the `--help` action to show the full help and exit
        self._help_args_group.add_argument(
            "-H", "--help", action="help", help="show this help message and exit"
        )

        all_job_names: JobNames = set(name for name in config_metadata.all_job_names)
        job_group = self._parser.add_argument_group(
            title="jobs",
            description=(
                "Job-name filters to run a specific set of jobs, or exclude jobs."
                f"Job-names are: {printable_set(all_job_names)}"
            ),
        )
        jobs_arg = job_group.add_argument(
            "--jobs",
            dest="jobs",
            nargs="+",
            default=sorted(list(all_job_names)),
            help=(
                "Run only specified jobs; defaults to all job-names. "
                "NOTE: Other filters will modify this list. "
            ),
            required=False,
        )
        _set_argcomplete_completer(jobs_arg, all_job_names)

        _set_argcomplete_completer(
            job_group.add_argument(
                "--not-jobs",
                dest="jobs_excluded",
                nargs="+",
                default=[],
                help="Excluded specific job-name(s) from running. Defaults to empty. ",
                required=False,
            ),
            all_job_names,
        )

        phase_group = self._parser.add_argument_group(
            title="phases",
            description=(
                "Control which phases are run and in which order. "
                f"Phases are: {printable_set(config_metadata.all_job_phases)}. "
            ),
        )
        phases_arg = phase_group.add_argument(
            "--phases",
            dest="phases",
            nargs="+",
            default=config_metadata.all_job_phases,
            help=(
                "Run only the given phases; can be used to "
                "change the phase order. Phases are run in the order given."
            ),
            required=False,
        )
        _set_argcomplete_completer(phases_arg, config_metadata.all_job_phases)

        phases_excluded_arg = phase_group.add_argument(
            "--not-phases",
            dest="phases_excluded",
            nargs="+",
            default=[],
            help=(
                "List of phases to NOT run. "
                "This option does not change the phase run order."
            ),
            required=False,
        )
        _set_argcomplete_completer(phases_excluded_arg, config_metadata.all_job_phases)

        tag_group = self._parser.add_argument_group(
            title="tags",
            description=(
                "Control job-selection via tags."
                f"Available tags are: '{sorted(config_metadata.all_job_tags)}'."
            ),
        )
        tags_arg = tag_group.add_argument(
            "--tags",
            dest="tags",
            nargs="+",
            default=config_metadata.all_job_tags,
            help=(
                # TODO: clarify the logic by which we add/remove jobs based on tags
                #       e.g. exclusive-in, union, x-or etc.
                "Only run jobs with the given tags. "
            ),
            required=False,
        )
        _set_argcomplete_completer(tags_arg, config_metadata.all_job_tags)

        tags_excluded_arg = tag_group.add_argument(
            "--not-tags",
            dest="tags_excluded",
            nargs="+",
            default=[],
            help=("Removes one or more tags from the list of job tags to be run. "),
            required=False,
        )
        _set_argcomplete_completer(tags_excluded_arg, config_metadata.all_job_tags)

        job_param_overrides_group = self._parser.add_argument_group(
            title="Config options",
            description=(
                "Config exposed option-overrides. "
                "Boolean overrides. Prefix any option with --no- to disable it."
            ),
        )
        _define_option_args(config_metadata, job_param_overrides_group)

        _enable_shell_completion(self._parser)

    def _parse(
        self,
        argv: typing.List[str],
        allow_unknown: bool,
    ) -> argparse.Namespace:
        args: argparse.Namespace
        if allow_unknown:
            args, _unknown = self._parser.parse_known_args(argv[1:])
        else:
            args = self._parser.parse_args(argv[1:])

        error_on_log_logic(args.verbose, args.silent)

        if args.show_root_path_and_exit:
            log(str(self._cfg_filepath.parent), prefix=False)
            # cleanly exit
            sys.exit(0)

        if args.show_version_and_exit:
            log(str(get_runem_version()), prefix=False)
            # cleanly exit
            sys.exit(0)
        return args


def _enable_shell_completion(parser: argparse.ArgumentParser) -> None:
    """Enable shell completion if optional dependency is installed.

    After `register-python-argcomplete` is configured in the shell, pressing
    tab re-invokes `runem` in completion mode. `argcomplete.autocomplete`
    detects that mode, prints completion candidates, and exits.
    """
    try:
        argcomplete_module = importlib.import_module("argcomplete")
    except ImportError:
        return
    argcomplete_module.autocomplete(parser)


def _option_was_provided(argv: typing.List[str], option: str) -> bool:
    """Detect explicit CLI input when argparse defaults expand configured values."""
    return any(
        argument == option or argument.startswith(f"{option}=") for argument in argv[1:]
    )


def _get_config_dir(cfg_filepath: pathlib.Path) -> pathlib.Path:
    """A function to get the path, that we can mock in tests."""
    return cfg_filepath.parent


def _validate_filters(
    config_metadata: ConfigMetadata,
    args: argparse.Namespace,
) -> bool:
    """Validates the command line filters given.

    returns True of success and False on failure
    """
    # validate the job-names passed in
    for name, name_list in (("--jobs", args.jobs), ("--not-jobs", args.jobs_excluded)):
        for job_name in name_list:
            if job_name not in config_metadata.all_job_names:
                error(
                    (
                        f"invalid job-name '{job_name}' for {name}, "
                        f"choose from one of {printable_set(config_metadata.all_job_names)}"
                    )
                )
                return False

    # validate the tags passed in
    for name, tag_list in (("--tags", args.tags), ("--not-tags", args.tags_excluded)):
        for tag in tag_list:
            if tag not in config_metadata.all_job_tags:
                error(
                    (
                        f"invalid tag '{tag}' for {name}, "
                        f"choose from one of {printable_set(config_metadata.all_job_tags)}"
                    )
                )
                return False

    # validate the phases passed in
    for name, phase_list in (
        ("--phases", args.phases),
        ("--not-phases", args.phases_excluded),
    ):
        for phase in phase_list:
            if phase not in config_metadata.all_job_phases:
                error(
                    (
                        f"invalid phase '{phase}' for {name}, "
                        f"choose from one of {printable_set(config_metadata.all_job_phases)}"
                    )
                )
                return False
    return True


def _define_option_args(
    config_metadata: ConfigMetadata, job_param_overrides_group: argparse._ArgumentGroup
) -> None:
    option: OptionConfig
    for option in config_metadata.options_config:
        switch_name = option["name"].replace("_", "-").replace(" ", "-")

        aliases: typing.List[str] = []
        aliases_no: typing.List[str] = []
        if "aliases" in option and option["aliases"]:
            aliases = [
                _alias_to_switch(switch_name_alias)
                for switch_name_alias in option["aliases"]
            ]
            aliases_no = [
                _alias_to_switch(switch_name_alias, negatise=True)
                for switch_name_alias in option["aliases"]
            ]
        if "alias" in option and option["alias"]:
            aliases.append(_alias_to_switch(option["alias"]))
            aliases_no.append(_alias_to_switch(option["alias"], negatise=True))

        job_param_overrides_group.add_argument(
            f"--{switch_name}",
            *aliases,
            dest="overrides_on",
            action="append_const",
            const=option["name"],
            help=f"{option.get('desc', '')} (default: {option['default']})",
            required=False,
        )
        job_param_overrides_group.add_argument(
            f"--no-{switch_name}",
            *aliases_no,
            dest="overrides_off",
            action="append_const",
            const=option["name"],
            help=argparse.SUPPRESS,
            required=False,
        )


def _alias_to_switch(switch_name_alias: str, negatise: bool = False) -> str:
    """Util function to generate a alias switch for argparse."""
    single_letter_variant = not negatise and len(switch_name_alias) == 1
    if single_letter_variant:
        return f"-{switch_name_alias}"
    if negatise:
        return f"--no-{switch_name_alias}"
    return f"--{switch_name_alias}"
