from pathlib import Path

import pytest

from runem.ux.cli.command_line import RunemArgsParse


def test_root_path_arg(tmp_path: Path) -> None:
    """Current unused! see the expected failure below.

    Update test_expected_failure_for_root_path_cli_arg if changing.
    """
    dummy_runem_cfg = tmp_path / "no exist"
    assert not dummy_runem_cfg.exists(), "should not be accessed during test"
    parse = RunemArgsParse(dummy_runem_cfg)
    parse.parse_early(["--root-path", str(dummy_runem_cfg.parent)])
    assert parse.args is not None
    assert parse.args.root_path == dummy_runem_cfg.parent


def test_gantt_flag_is_opt_in(tmp_path: Path) -> None:
    parse = RunemArgsParse(tmp_path / ".runem.yml")

    parse.parse_early([])
    assert parse.args is not None
    assert parse.args.show_gantt is False

    parse.parse_early(["runem", "--gantt"])
    assert parse.args is not None
    assert parse.args.show_gantt is True


@pytest.mark.xfail
def test_expected_failure_for_root_path_cli_arg() -> None:
    """FIXME!

    Update test_root_path_arg if changing.
    """
    raise RuntimeError("`--root-path=<x>` is not wired in yet!")
