from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from ecg_anc_qrs_shared import ECG_FS, emulate_result_stream, evaluate, parse_result_stream

try:
    import serial
except ImportError:  # pragma: no cover
    serial = None


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ECG+ANC+QRS runner.")
    parser.add_argument("--mode", choices=["emulate", "serial", "replay"], default="emulate")
    parser.add_argument("--input-stream", type=Path, default=PROJECT_ROOT / "outputs" / "input_stream.bin")
    parser.add_argument("--result-stream", type=Path, default=PROJECT_ROOT / "outputs" / "board_result_stream.bin")
    parser.add_argument("--meta", type=Path, default=PROJECT_ROOT / "outputs" / "input_meta.json")
    parser.add_argument("--reference-dir", type=Path, default=PROJECT_ROOT / "outputs")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "runner_outputs")
    parser.add_argument("--port", default="COM3")
    parser.add_argument("--baud", type=int, default=921600)
    parser.add_argument("--timeout", type=float, default=0.5)
    return parser.parse_args()


def run_serial_mode(args: argparse.Namespace, input_stream: bytes) -> bytes:
    if serial is None:
        raise RuntimeError("pyserial is not installed.")
    with serial.Serial(args.port, args.baud, timeout=args.timeout) as ser:
        ser.write(input_stream)
        ser.flush()
        data = ser.read_all()
    return data


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    meta = json.loads(args.meta.read_text(encoding="utf-8"))
    input_stream = args.input_stream.read_bytes()
    if args.mode == "emulate":
        result_stream = emulate_result_stream(input_stream, args.reference_dir)
        args.result_stream.write_bytes(result_stream)
    elif args.mode == "serial":
        result_stream = run_serial_mode(args, input_stream)
        args.result_stream.write_bytes(result_stream)
    else:
        result_stream = args.result_stream.read_bytes()

    clean = np.load(args.reference_dir / "clean_ecg_mv.npy")
    ref_qrs = np.load(args.reference_dir / "reference_qrs.npy")
    board_signal, board_qrs, hr_values = parse_result_stream(result_stream, clean.size, meta["input_inverse_gain_unit_to_mv"])
    eval_res = evaluate(ref_qrs, board_qrs)
    np.save(args.output_dir / "board_ecg_mv.npy", board_signal)
    np.save(args.output_dir / "board_qrs.npy", board_qrs)

    t = np.arange(clean.size, dtype=np.float64) / ECG_FS
    view = slice(0, 5 * ECG_FS)
    fig, ax = plt.subplots(figsize=(12, 4), constrained_layout=True)
    ax.plot(t[view], board_signal[view], color="#2563eb", linewidth=0.8)
    qrs = board_qrs[(board_qrs >= 0) & (board_qrs < view.stop)]
    ax.scatter(qrs / ECG_FS, board_signal[qrs], color="#dc2626", s=18)
    ax.grid(alpha=0.25)
    ax.set_title("Board output ECG and detected QRS")
    fig.savefig(args.output_dir / "board_output_overview.png", dpi=160)
    plt.close(fig)

    metrics = {
        "mode": args.mode,
        "tp": eval_res.tp,
        "fp": eval_res.fp,
        "fn": eval_res.fn,
        "sensitivity": eval_res.sensitivity,
        "ppv": eval_res.ppv,
        "f1": eval_res.f1,
        "mean_abs_error_ms": eval_res.mean_abs_error_ms,
        "last_hr_bpm": float(hr_values[-1]) if hr_values else 0.0,
    }
    (args.output_dir / "runner_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print("ECG+ANC+QRS runner finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Runner failed: {exc}", file=sys.stderr)
        raise
