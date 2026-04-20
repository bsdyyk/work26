from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from anc_nlms_demo import FILTER_LEN, FS, FRAME_LEN, StreamingNLMSEmulator, generate_inputs, snr_db

try:
    import serial
except ImportError:  # pragma: no cover
    serial = None


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ANC/NLMS board runner.")
    parser.add_argument("--mode", choices=["emulate", "serial"], default="emulate")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "outputs")
    parser.add_argument("--runner-dir", type=Path, default=PROJECT_ROOT / "runner_outputs")
    parser.add_argument("--port", default="COM3")
    parser.add_argument("--baud", type=int, default=921600)
    parser.add_argument("--timeout", type=float, default=0.5)
    return parser.parse_args()


def emulate_board(primary: np.ndarray, reference: np.ndarray) -> np.ndarray:
    emulator = StreamingNLMSEmulator(FILTER_LEN)
    out = []
    for start in range(0, primary.size, FRAME_LEN):
        stop = min(primary.size, start + FRAME_LEN)
        out.append(emulator.process(primary[start:stop], reference[start:stop]))
    return np.concatenate(out)


def main() -> None:
    args = parse_args()
    args.runner_dir.mkdir(parents=True, exist_ok=True)
    clean, primary, reference = generate_inputs(FS, duration_s=3.0)
    if args.mode == "serial":
        if serial is None:
            raise RuntimeError("pyserial is not installed.")
        raise RuntimeError("Serial mode placeholder: use emulate mode or adapt to your board protocol.")
    enhanced = emulate_board(primary, reference)
    metrics = {
        "mode": args.mode,
        "snr_in_db": snr_db(clean, primary),
        "snr_out_db": snr_db(clean, enhanced),
    }
    np.save(args.runner_dir / "enhanced.npy", enhanced)
    (args.runner_dir / "runner_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    t = np.arange(clean.size) / FS
    fig, axes = plt.subplots(2, 1, figsize=(12, 6), constrained_layout=True)
    axes[0].plot(t[: FS // 2], primary[: FS // 2], color="#b91c1c", linewidth=0.8, label="Primary")
    axes[0].plot(t[: FS // 2], clean[: FS // 2], color="#0f766e", linewidth=0.8, label="Clean")
    axes[0].legend()
    axes[0].grid(alpha=0.25)
    axes[1].plot(t[: FS // 2], enhanced[: FS // 2], color="#2563eb", linewidth=0.8, label="Board output")
    axes[1].legend()
    axes[1].grid(alpha=0.25)
    fig.savefig(args.runner_dir / "runner_overview.png", dpi=160)
    plt.close(fig)
    print("ANC runner finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Runner failed: {exc}", file=sys.stderr)
        raise
