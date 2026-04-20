from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from gcc_tdoa_demo import MAX_DELAY, build_dataset, gcc_phat

try:
    import serial
except ImportError:  # pragma: no cover
    serial = None

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="GCC/TDOA board runner.")
    parser.add_argument("--mode", choices=["emulate", "serial"], default="emulate")
    parser.add_argument("--runner-dir", type=Path, default=PROJECT_ROOT / "runner_outputs")
    parser.add_argument("--port", default="COM3")
    parser.add_argument("--baud", type=int, default=921600)
    parser.add_argument("--timeout", type=float, default=0.5)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.runner_dir.mkdir(parents=True, exist_ok=True)
    xs, ys, true_delays = build_dataset()
    if args.mode == "serial":
        if serial is None:
            raise RuntimeError("pyserial is not installed.")
        raise RuntimeError("Serial mode placeholder: use emulate mode or adapt to your board protocol.")
    estimated = np.array([gcc_phat(x, y, MAX_DELAY)[0] for x, y in zip(xs, ys)], dtype=np.int32)
    mae = float(np.mean(np.abs(estimated - true_delays)))
    metrics = {"mode": args.mode, "mae_samples": mae, "accuracy_exact": float(np.mean(estimated == true_delays))}
    (args.runner_dir / "runner_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    fig, ax = plt.subplots(figsize=(10, 4), constrained_layout=True)
    ax.plot(true_delays, "o-", label="True")
    ax.plot(estimated, "s--", label="Board")
    ax.legend()
    ax.grid(alpha=0.25)
    ax.set_title("Delay estimation comparison")
    fig.savefig(args.runner_dir / "runner_overview.png", dpi=160)
    plt.close(fig)
    print("GCC runner finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Runner failed: {exc}", file=sys.stderr)
        raise
