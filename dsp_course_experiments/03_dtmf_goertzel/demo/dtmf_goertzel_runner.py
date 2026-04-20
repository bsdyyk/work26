from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from dtmf_goertzel_demo import TARGET_SEQUENCE, detect_symbol, tone_for_symbol

try:
    import serial
except ImportError:  # pragma: no cover
    serial = None

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DTMF/Goertzel board runner.")
    parser.add_argument("--mode", choices=["emulate", "serial"], default="emulate")
    parser.add_argument("--runner-dir", type=Path, default=PROJECT_ROOT / "runner_outputs")
    parser.add_argument("--port", default="COM3")
    parser.add_argument("--baud", type=int, default=921600)
    parser.add_argument("--timeout", type=float, default=0.5)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.runner_dir.mkdir(parents=True, exist_ok=True)
    if args.mode == "serial":
        if serial is None:
            raise RuntimeError("pyserial is not installed.")
        raise RuntimeError("Serial mode placeholder: use emulate mode or adapt to your board protocol.")
    frames = np.stack([tone_for_symbol(s) for s in TARGET_SEQUENCE])
    detected = [detect_symbol(frame)[0] for frame in frames]
    metrics = {
        "mode": args.mode,
        "target_sequence": TARGET_SEQUENCE,
        "detected_sequence": "".join(detected),
        "accuracy": float(np.mean(np.array(list(TARGET_SEQUENCE)) == np.array(detected))),
    }
    (args.runner_dir / "runner_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    fig, ax = plt.subplots(figsize=(10, 4), constrained_layout=True)
    ax.plot(frames[0], color="#2563eb", linewidth=0.8)
    ax.grid(alpha=0.25)
    ax.set_title("Example board tone frame")
    fig.savefig(args.runner_dir / "runner_overview.png", dpi=160)
    plt.close(fig)
    print("DTMF runner finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Runner failed: {exc}", file=sys.stderr)
        raise
