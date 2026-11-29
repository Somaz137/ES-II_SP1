"""Write a short sample of the serial lines that the simulated board sends (no hardware, no patient data)."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from simulated_input import SimulatedTransport  # noqa: E402

POLL_STEP_S = 3  # the simulated board makes one reading and one dust line every 3 s


def sample_lines(seconds):
    """Return (time_s, line) pairs from the simulated board on a fake clock."""
    board = SimulatedTransport()
    pairs = []
    for tick in range(0, seconds + 1, POLL_STEP_S):
        pairs.extend((tick, line) for line in board.poll(float(tick)))
    return pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=300, help="length of the sample (300 s shows every episode once)")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[2] / "data" / "serial_sample.txt")
    args = parser.parse_args()
    lines = [line for _, line in sample_lines(args.seconds)]
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {len(lines)} lines to {args.out}")


if __name__ == "__main__":
    main()
