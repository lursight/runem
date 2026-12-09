import re
import typing


def sanitise_reports_footer(stdout: str) -> typing.List[str]:
    """Strip Gantt chart rows and variable timing values from stdout."""
    lines: typing.List[str] = []
    in_gantt = False
    for line in stdout.split("\n"):
        if "elapsed from run start" in line:
            in_gantt = True
            continue
        if in_gantt and (
            line.startswith("runem: report") or line.startswith("runem: DONE")
        ):
            in_gantt = False
        if not in_gantt:
            lines.append(line)
    stripped_of_floats: typing.List[str] = [
        re.sub(r"-?\b\d+\.\d+s?\b", "<float>", text).rstrip() for text in lines
    ]
    return stripped_of_floats
