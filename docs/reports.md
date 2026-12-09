## Reports on your tasks

Runem has a built-in support for reporting on tasks

### Task timings report

Runem will run the task and report how long the task took and whether it saved you any
time, for example:

```text
# summary output from runem when run on runem's project
runem: Running 'pre-run' with 2 workers (of 8 max) processing 2 jobs
runem: Running 'edit' with 1 workers (of 8 max) processing 1 jobs
runem: Running 'analysis' with 7 workers (of 8 max) processing 7 jobs
runem: reports:
runem: report: coverage html: ./reports/coverage_python/index.html
runem: report: coverage cobertura: ./reports/coverage_python/cobertura.xml
runem: DONE: runem took: 8.820488s, saving you 13.268196s
```

### Timing timeline

Runem renders a terminal Gantt chart after the report header by default. Use
`--no-gantt` to hide it. The chart uses the full terminal width, truncates long labels
to fit, and gives every concurrent job its own row within its phase:

```text
                                  │ elapsed from run start                          │
                                  │ ┬──────────────────────┬────────────────────────│
                                  │ 0s                    5.0s                   10s│
runem                             │ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━│
├─ pre-build                      │ ─                                               │
└─ run-phases                     │  ─────────────────────────────────────────────━─│
   ├─ pre-run                     │  ═══                                            │
   │  ├─ yarn:deps                │   ██                                            │
   │  └─ install requirements     │   ██                                            │
   └─ edit                        │    ═════                                        │
      ├─ prettier markdown        │     █████                                       │
      └─ reformat Python          │     ██                                          │
```

The row markers distinguish the run (`━`), phase groups (`─`), phases (`═`), jobs (`█`),
and command timings (`░`). The shared axis shows when work ran, so overlapping jobs
remain visible on separate rows. The timeline is rendered from the timing data's common
clock; it displays elapsed time from the start of the run.

The final `saving you` summary compares total job work time with the run's elapsed
wall-clock time. Concurrent jobs can make total work time exceed elapsed time.
