# Demo

Screenshots of the dashboard in the hardware-free demo (`monitor.py --demo` and `dashboard.py --demo`, three simulated rooms, 29 November 2026, 1280 x 900 px).

| File | What it shows |
|---|---|
| `01_all_rooms.png` | The All rooms page with three calm rooms. |
| `02_all_rooms_alert.png` | The same page while the demo temperature is above the example limit. Rooms with alerts come first. |
| `03_room_alert.png` | The Overview page of room 1 during a limit alert: the red alert row, "Silence alarm", the local alarm state and the events. |
| `04_trends.png` | The Trends page. The history before the run was added to a scratch copy of the demo data, so the charts have 6 hours of made-up values. |
| `05_not_watched.png` | The red "not watched" cover. It shows when the monitor has stopped for more than 60 s. |

Not shown: the amber "restored" row. The demo cannot cause a communication fault, so no screenshot exists. It is checked by `tests/test_restored_rows.py`.

The screen recording (2 to 3 minutes) is a step for the group: TODO (group). Put the file here, or put a link here.
