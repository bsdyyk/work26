from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np
from scipy import interpolate

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from spline_interpolation_demo import DOWNSAMPLE, FS, load_ecg_segment, snr_db

try:
    import serial
except ImportError:  # pragma: no cover
    serial = None

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Spline interpolation board runner.")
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
    x = load_ecg_segment()
    t = np.arange(x.size, dtype=np.float64) / FS
    x_lr = x[::DOWNSAMPLE]
    t_lr = t[::DOWNSAMPLE]
    rec = interpolate.CubicSpline(t_lr, x_lr, bc_type="natural")(t)
    metrics = {
        "mode": args.mode,
        "rmse": float(np.sqrt(np.mean((x - rec) ** 2))),
        "snr_reconstruction_db": snr_db(x, rec),
        "correlation": float(np.corrcoef(x, rec)[0, 1]),
    }
    (args.runner_dir / "runner_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    fig, ax = plt.subplots(figsize=(10, 4), constrained_layout=True)
    ax.plot(t[: 5 * FS], x[: 5 * FS], color="#2563eb", linewidth=0.8, label="Original")
    ax.plot(t[: 5 * FS], rec[: 5 * FS], color="#dc2626", linewidth=0.8, label="Board reconstruction")
    ax.legend()
    ax.grid(alpha=0.25)
    ax.set_title("Spline reconstruction")
    fig.savefig(args.runner_dir / "runner_overview.png", dpi=160)
    plt.close(fig)
    print("Spline runner finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Runner failed: {exc}", file=sys.stderr)
        raise
