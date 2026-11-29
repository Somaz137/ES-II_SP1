"""Draw report/figures/results_stress.svg (timing results of the long runs) with the standard library only."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Measured on the laptop, 29 November 2026 (report/reference_files/LINUX_VERIFICATION_2026-11-29.md).
ONE_ROOM = {"minutes": 30, "largest_gap_s": 3.05, "gaps_over_5_5_s": 0, "largest_write_ms": 78,
            "cleanups": 87, "rows_deleted": 308464, "largest_cleanup_ms": 29}
CAMERA_S = {"median": 0.43, "slowest": 0.66, "interval": 5.0}
GAP_LIMIT_S = 5.5  # a status gap above this counts as a miss (status is written about every 3 s)

PANELS = [  # title, unit, key of the bar series, limit line (None for no line)
    ("Largest gap between status writes", "s", "gap", GAP_LIMIT_S),
    ("Largest status write", "ms", "write", None),
    ("Largest cleanup delete (old rows)", "ms", "cleanup", None),
    ("Camera check, slowest of 20", "s", "camera", CAMERA_S["interval"]),
]


def three_room_numbers(path):
    """Read the 3-room report.json written by the stress run, or return None if it is not there."""
    if path is None or not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    rooms = {name: row for name, row in data.items() if isinstance(row, dict)}
    return {"gap": max(row["largest_gap_s"] for row in rooms.values()),
            "over": sum(row["gaps_over_5_5_s"] for row in rooms.values()),
            "write": data["largest_write_ms"], "rooms": len(rooms),
            "writes": sum(row["writes"] for row in rooms.values())}


def bars(three):
    """Return the bar values for each panel: (label, value) pairs."""
    one = {"gap": ONE_ROOM["largest_gap_s"], "write": ONE_ROOM["largest_write_ms"],
           "cleanup": ONE_ROOM["largest_cleanup_ms"], "camera": CAMERA_S["slowest"]}
    series = {key: [("1 room, 30 min", value)] for key, value in one.items()}
    series["camera"] = [("20 checks in a row", CAMERA_S["slowest"])]
    if three:
        series["gap"].append((f"{three['rooms']} rooms", three["gap"]))
        series["write"].append((f"{three['rooms']} rooms", three["write"]))
    return series


def draw(three):
    series = bars(three)
    width, left, right, row_h = 900, 250, 80, 34
    parts = []
    y = 70
    for title, unit, key, limit in PANELS:
        values = series[key]
        top = max([v for _, v in values] + ([limit] if limit else [])) * 1.15
        scale = (width - left - right) / top
        parts.append(f'<text x="20" y="{y}" font-weight="bold" font-size="14">{title} ({unit})</text>')
        y += 14
        for label, value in values:
            bar = max(value * scale, 2)
            parts.append(f'<text x="{left - 10}" y="{y + 19}" text-anchor="end" font-size="12" fill="#4a5a52">{label}</text>')
            parts.append(f'<rect x="{left}" y="{y + 4}" width="{bar:.1f}" height="20" fill="#1f7a5a"/>')
            parts.append(f'<text x="{left + bar + 6:.1f}" y="{y + 19}" font-size="12">{value:g}</text>')
            y += row_h
        if limit:
            lx = left + limit * scale
            parts.append(f'<line x1="{lx:.1f}" y1="{y - row_h * len(values) + 2}" x2="{lx:.1f}" y2="{y + 4}" stroke="#a8332a" stroke-width="2" stroke-dasharray="5 3"/>')
            parts.append(f'<text x="{lx + 5:.1f}" y="{y + 4}" font-size="11" fill="#a8332a">limit {limit:g} {unit}</text>')
        y += 30
    notes = [
        f"1 room, {ONE_ROOM['minutes']} min: {ONE_ROOM['gaps_over_5_5_s']} status gaps over {GAP_LIMIT_S:g} s. "
        f"{ONE_ROOM['cleanups']} cleanups deleted {ONE_ROOM['rows_deleted']:,} rows.",
        f"Camera check: median {CAMERA_S['median']} s, slowest {CAMERA_S['slowest']} s, about {CAMERA_S['slowest'] / CAMERA_S['interval']:.0%} of the {CAMERA_S['interval']:g} s interval.",
    ]
    if three:
        notes.insert(1, f"{three['rooms']} simulated rooms at once: {three['writes']} status writes, "
                        f"{three['over']} gaps over {GAP_LIMIT_S:g} s.")
    else:
        notes.insert(1, "3-room run: not in this drawing yet.")
    for note in notes:
        parts.append(f'<text x="20" y="{y}" font-size="12" fill="#4a5a52">{note}</text>')
        y += 18
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {y + 10}" font-family="DejaVu Sans, Arial, sans-serif">'
            f'<title>Timing results of the long runs on the laptop</title><rect width="{width}" height="{y + 10}" fill="#ffffff"/>'
            '<text x="20" y="30" font-weight="bold" font-size="17">Timing results of the long runs (laptop, 29 November 2026)</text>')
    return head + "".join(parts) + "</svg>\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--three-room-json", type=Path, help="report.json of the 3-room stress run")
    parser.add_argument("--out", type=Path, default=ROOT / "report" / "figures" / "results_stress.svg")
    args = parser.parse_args()
    args.out.write_text(draw(three_room_numbers(args.three_room_json)), encoding="utf-8")
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
