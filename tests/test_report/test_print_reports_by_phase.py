import io
from contextlib import redirect_stdout

from runem.report.report_on_run import _print_reports_by_phase
from runem.report.runem_metrics import PhaseRunMetadataEntry, PhaseRunMetadatas
from runem.types.common import OrderedPhases


def test_print_reports_by_phase() -> None:
    # Test data
    phase_run_order: OrderedPhases = ("phase1", "phase2", "phase3", "phase4")

    phase_run_metadatas: PhaseRunMetadatas = {
        "ignored_phase": PhaseRunMetadataEntry(
            timings=[],
            reports=[("no log", "not run should not appear in logs")],
            job_metadatas=[],
        ),
        "phase1": PhaseRunMetadataEntry(
            timings=[],
            reports=[("report1", "path/to/report1"), ("report2", "path/to/report2")],
            job_metadatas=[],
        ),
        "phase2": PhaseRunMetadataEntry(
            timings=[], reports=[("report3", "path/to/report3")], job_metadatas=[]
        ),
        "phase3": PhaseRunMetadataEntry(timings=[], reports=[], job_metadatas=[]),
        "phase4": PhaseRunMetadataEntry(
            timings=[],
            reports=[()],  # type: ignore[list-item]  # Test malformed empty entries.
            job_metadatas=[],
        ),
    }

    # Call the function
    with io.StringIO() as buf, redirect_stdout(buf):
        _print_reports_by_phase(phase_run_order, phase_run_metadatas)
        run_command_stdout = buf.getvalue()

    # Assert that log is called with the expected messages
    expected_logs = [
        "runem: report: report1: path/to/report1",
        "runem: report: report2: path/to/report2",
        "runem: report: report3: path/to/report3",
        "",
    ]
    assert run_command_stdout.split("\n") == expected_logs
