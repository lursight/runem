"""Render the Runem timing hierarchy as a terminal Gantt chart."""

import math
import typing
from dataclasses import dataclass

from rich.cells import cell_len, set_cell_size
from rich.text import Text

from runem.report.metrics.time_entry import TimeEntry
from runem.report.metrics.timing_hierarchy import TimingHierarchy
from runem.report.metrics.timing_info import TimeInfo
from runem.report.visualisations.timing_filter import non_zero_duration_timings
from runem.ux.blocking_print import RICH_CONSOLE


@dataclass(frozen=True)
class _GanttRow:
    label: str
    info: TimeInfo
    kind: str


def _child_kind(parent_label: str, parent_kind: str) -> str:
    if parent_label == "run-phases":
        return "phase"
    return "job" if parent_kind == "phase" else "group"


def _timing_descendants(
    timing: TimingHierarchy,
    parent_label: str,
    parent_kind: str,
) -> typing.List[typing.Tuple[str, typing.Union[TimingHierarchy, TimeEntry], str]]:
    child_trees = timing.sub_trees
    if parent_kind == "phase":
        child_trees = non_zero_duration_timings(child_trees)
    kind = _child_kind(parent_label, parent_kind)
    descendants: typing.List[
        typing.Tuple[str, typing.Union[TimingHierarchy, TimeEntry], str]
    ] = [(child.total.label, child, kind) for child in child_trees]
    if len(timing.children) > 1:
        descendants.extend(
            (f"{child.label} (+)", child, "command") for child in timing.children
        )
    return descendants


def _flatten_timing_hierarchy(app_timing: TimingHierarchy) -> typing.List[_GanttRow]:
    rows: typing.List[_GanttRow] = [_GanttRow("runem", app_timing.total.info, "run")]

    def add_node(
        timing: TimingHierarchy,
        label: str,
        prefix: str,
        last_sibling: bool,
        kind: str,
    ) -> None:
        branch = "└─ " if last_sibling else "├─ "
        rows.append(_GanttRow(f"{prefix}{branch}{label}", timing.total.info, kind))
        child_prefix = prefix + ("   " if last_sibling else "│  ")
        descendants = _timing_descendants(timing, label, kind)

        for index, (child_label, child_timing, child_kind) in enumerate(descendants):
            if isinstance(child_timing, TimeEntry):
                child_branch = "└─ " if index == len(descendants) - 1 else "├─ "
                rows.append(
                    _GanttRow(
                        f"{child_prefix}{child_branch}{child_label}",
                        child_timing.info,
                        child_kind,
                    )
                )
                continue
            assert isinstance(child_timing, TimingHierarchy)
            add_node(
                child_timing,
                child_label,
                child_prefix,
                index == len(descendants) - 1,
                child_kind,
            )

    children = app_timing.sub_trees
    for index, child in enumerate(children):
        add_node(
            child,
            child.total.label,
            "",
            index == len(children) - 1,
            "group",
        )
    return rows


def _format_elapsed(seconds: float) -> str:
    if seconds == 0:
        return "0s"
    if abs(seconds) < 1:
        return f"{seconds * 1000:.0f}ms"
    if abs(seconds) >= 60:
        minutes, remaining_seconds = divmod(seconds, 60)
        return f"{minutes:.0f}m{remaining_seconds:.0f}s"
    return f"{seconds:.1f}s"


def _tick_step(span: float, plot_width: int) -> float:
    target_ticks = max(2, plot_width // 12)
    raw_step = span / target_ticks
    magnitude: float = math.pow(10.0, math.floor(math.log10(raw_step)))
    factor = next(factor for factor in (1, 2, 5, 10) if factor * magnitude >= raw_step)
    return factor * magnitude


def _time_ticks(span: float, plot_width: int) -> typing.List[typing.Tuple[int, str]]:
    if span <= 0:
        return [(0, "0s")]
    step = _tick_step(span, plot_width)
    ticks = [step * index for index in range(math.floor(span / step) + 1)]
    if span - ticks[-1] > step * 0.35:
        ticks.append(span)
    return [
        (round(value / span * (plot_width - 1)), _format_elapsed(value))
        for value in ticks
    ]


def _axis_line(label_width: int, plot_width: int, span: float) -> str:
    axis = ["─"] * plot_width
    labels: typing.List[typing.Tuple[int, str]] = []
    last_label_end = -1
    for position, label in _time_ticks(span, plot_width):
        axis[position] = "┬"
        label_start = max(
            0, min(plot_width - cell_len(label), position - cell_len(label) // 2)
        )
        label_end = label_start + cell_len(label)
        if label_start > last_label_end:
            labels.append((label_start, label))
            last_label_end = label_end

    labels_line = [" "] * plot_width
    for start, label in labels:
        text = set_cell_size(label, cell_len(label))
        labels_line[start : start + len(text)] = text
    prefix = " " * label_width + " │ "
    title = set_cell_size("elapsed from run start", plot_width)
    return "\n".join(
        (
            prefix + title + "│",
            prefix + "".join(axis) + "│",
            prefix + "".join(labels_line) + "│",
        )
    )


def _label_for_width(label: str, width: int) -> str:
    text = Text(label)
    text.truncate(width, overflow="ellipsis")
    return set_cell_size(text.plain, width)


def _row_line(
    row: _GanttRow,
    label_width: int,
    plot_width: int,
    origin: float,
    span: float,
) -> str:
    label = _label_for_width(row.label, label_width)
    cells = [" "] * plot_width
    start = row.info.start - origin
    end = row.info.end - origin

    if end < start:
        return label + " │ " + "!" + " " * (plot_width - 1) + "│"

    start = min(max(start, 0), span)
    end = min(max(end, 0), span)
    if span <= 0:
        start_pos = end_pos = 0
    else:
        start_pos = round(start / span * (plot_width - 1))
        end_pos = round(end / span * (plot_width - 1))

    marker = (
        "·"
        if end == start
        else {
            "run": "━",
            "group": "─",
            "phase": "═",
            "job": "█",
            "command": "░",
        }[row.kind]
    )
    if end > start and end_pos == start_pos:
        end_pos = min(start_pos + 1, plot_width - 1)
    for position in range(start_pos, end_pos + 1):
        cells[position] = marker
    return label + " │ " + "".join(cells) + "│"


def render_run_gantt(
    app_timing: TimingHierarchy,
    width: typing.Optional[int] = None,
) -> str:
    """Return a shared-scale Gantt chart, sized to the supplied terminal width."""
    terminal_width = width or RICH_CONSOLE.size.width
    terminal_width = max(terminal_width, 12)
    label_width = min(34, max(3, terminal_width // 3))
    plot_width = max(1, terminal_width - label_width - 4)
    origin = app_timing.total.info.start
    span = max(0, app_timing.total.info.end - origin)
    rows = _flatten_timing_hierarchy(app_timing)

    lines = [_axis_line(label_width, plot_width, span)]
    lines.extend(_row_line(row, label_width, plot_width, origin, span) for row in rows)
    return "\n".join(lines)


def plot_run_gantt(app_timing: TimingHierarchy) -> None:
    """Print the Gantt chart using the current terminal width."""
    terminal_width = max(RICH_CONSOLE.size.width, 12)
    label_width = min(34, max(3, terminal_width // 3))
    lines = render_run_gantt(app_timing, terminal_width).splitlines()
    for line in lines[:3]:
        RICH_CONSOLE.print(Text(line, style="dim"), soft_wrap=True)

    row_styles = {
        "run": "bold cyan",
        "group": "cyan",
        "phase": "bright_blue",
        "job": "green",
        "command": "yellow",
    }
    for row, line in zip(_flatten_timing_hierarchy(app_timing), lines[3:]):
        text = Text()
        text.append(line[:label_width], style=row_styles[row.kind])
        text.append(" │ ", style="dim")
        marker = {
            "run": "━",
            "group": "─",
            "phase": "═",
            "job": "█",
            "command": "░",
        }[row.kind]
        for character in line[label_width + 3 :]:
            text.append(
                character, style=row_styles[row.kind] if character == marker else "dim"
            )
        RICH_CONSOLE.print(text, soft_wrap=True)
