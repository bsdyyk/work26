from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from vibration_fft_demo import FRAME_LEN, FAULT_HZ, FS, classify_frame, generate_frame

try:
    import serial
except ImportError:  # pragma: no cover
    serial = None

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Vibration FFT board runner.")
    parser.add_argument("--mode", choices=["emulate", "serial"], default="emulate")
    parser.add_argument("--runner-dir", type=Path, default=PROJECT_ROOT / "runner_outputs")
    parser.add_argument("--port", default="COM3")
    parser.add_argument("--baud", type=int, default=921600)
    parser.add_argument("--timeout", type=float, default=0.5)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.runner_dir.mkdir(parents=True, exist_ok=True)
    labels = ["normal", "normal", "fault", "fault", "normal", "fault", "normal", "fault"]
    frames = np.stack([generate_frame(label, i + 1) for i, label in enumerate(labels)])
    if args.mode == "serial":
        if serial is None:
            raise RuntimeError("pyserial is not installed.")
        raise RuntimeError("Serial mode placeholder: use emulate mode or adapt to your board protocol.")
    pred = []
    ratios = []
    for frame in frames:
        label, ratio, _ = classify_frame(frame)
        pred.append(label)
        ratios.append(ratio)
    metrics = {"mode": args.mode, "accuracy": float(np.mean(np.array(labels) == np.array(pred))), "predicted": pred}
    (args.runner_dir / "runner_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    fig, ax = plt.subplots(figsize=(10, 4), constrained_layout=True)
    ax.bar(range(len(ratios)), ratios, color="#7c3aed")
    ax.grid(alpha=0.25)
    ax.set_title("Board frame fault/shaft ratio")
    fig.savefig(args.runner_dir / "runner_overview.png", dpi=160)
    plt.close(fig)
    print("Vibration runner finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Runner failed: {exc}", file=sys.stderr)
        raise
