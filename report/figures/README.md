# Figures

| File | What it is |
|---|---|
| `architecture.svg` | The system: board, serial link, monitor, store, dashboard and alarm. |
| `results_stress.svg` | The timing results of the long runs: status gaps, write time, cleanup time and camera check time. |

`src/tools/make_results_figure.py` draws `results_stress.svg` from the stress-run numbers. It uses only the Python standard library. Run `python3 src/tools/make_results_figure.py` to draw it again.
