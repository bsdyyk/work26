"""ECG + ANC + QRS PC-Board 通信工具 (v2 增强版)。

三种运行模式:
- emulate: Python 仿真（无需硬件）
- serial:  通过串口与 STM32 板通信
- replay:  回放已有结果流文件

用法:
    python ecg_runner.py --mode emulate
    python ecg_runner.py --mode serial --port COM3 --baud 921600
    python ecg_runner.py --mode replay --result-stream ../outputs/board_result_stream.bin
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import time
from pathlib import Path
from typing import Iterator

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from ecg_common import (
    ANC_MU,
    ECG_FS,
    FRAME_LEN,
    HEADER_SIZE,
    CRC_SIZE,
    INPUT_SYNC_WORD,
    InputMeta,
    parse_result_stream,
)
from ecg_algorithms import evaluate, snr_db
from ecg_board_emulator import emulate_result_stream

try:
    import serial
except ImportError:
    serial = None


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="ECG+ANC+QRS runner (v2)")
    p.add_argument("--mode", choices=["emulate", "serial", "replay"],
                    default="emulate")
    p.add_argument("--input-stream", type=Path,
                    default=PROJECT_ROOT / "outputs" / "input_stream.bin")
    p.add_argument("--result-stream", type=Path,
                    default=PROJECT_ROOT / "outputs" / "board_result_stream.bin")
    p.add_argument("--meta", type=Path,
                    default=PROJECT_ROOT / "outputs" / "input_meta.json")
    p.add_argument("--reference-dir", type=Path,
                    default=PROJECT_ROOT / "outputs")
    p.add_argument("--output-dir", type=Path,
                    default=PROJECT_ROOT / "runner_outputs")
    p.add_argument("--port", default="COM3")
    p.add_argument("--baud", type=int, default=921600)
    p.add_argument("--timeout", type=float, default=2.0,
                    help="Serial read timeout (s)")
    p.add_argument("--frame-delay", type=float, default=0.002,
                    help="Delay between frames in serial mode (s)")
    p.add_argument("--mu", type=float, default=ANC_MU)
    return p.parse_args()


def _iter_frames(stream: bytes) -> Iterator[bytes]:
    """生成器：按顺序产出输入流中每一完整帧的字节切片。"""
    offset = 0
    n = len(stream)
    while offset + HEADER_SIZE + CRC_SIZE <= n:
        sync = struct.unpack_from("<H", stream, offset)[0]
        if sync != INPUT_SYNC_WORD:
            offset += 1
            continue
        _, _, plen = struct.unpack_from("<HHH", stream, offset)
        pkt = HEADER_SIZE + plen + CRC_SIZE
        if offset + pkt > n:
            break
        yield stream[offset:offset + pkt]
        offset += pkt


def _count_frames(stream: bytes) -> int:
    return sum(1 for _ in _iter_frames(stream))


def run_serial_mode(args: argparse.Namespace, input_stream: bytes) -> bytes:
    """逐帧发送到 STM32 并收集返回结果。"""
    if serial is None:
        raise RuntimeError("pyserial is not installed. Run: pip install pyserial")

    frames = list(_iter_frames(input_stream))
    total_frames = len(frames)
    print(f"  Total frames to send: {total_frames}")

    result_chunks: list[bytes] = []
    tx_bytes = 0
    rx_bytes = 0
    write_errors = 0

    with serial.Serial(args.port, args.baud, timeout=args.timeout) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        time.sleep(0.1)

        for i, frame in enumerate(frames):
            try:
                ser.write(frame)
                ser.flush()
                tx_bytes += len(frame)
            except serial.SerialException as exc:
                write_errors += 1
                print(f"  [WARN] frame {i} write failed: {exc}", file=sys.stderr)

            time.sleep(args.frame_delay)

            waiting = ser.in_waiting
            if waiting > 0:
                chunk = ser.read(waiting)
                result_chunks.append(chunk)
                rx_bytes += len(chunk)

            if (i + 1) % 20 == 0 or i == total_frames - 1:
                pct = 100.0 * (i + 1) / total_frames
                print(f"  Progress: {i+1}/{total_frames} ({pct:.0f}%)  "
                      f"tx={tx_bytes}B rx={rx_bytes}B")

        time.sleep(0.5)
        remaining = ser.in_waiting
        if remaining > 0:
            tail = ser.read(remaining)
            result_chunks.append(tail)
            rx_bytes += len(tail)

    result = b"".join(result_chunks)
    print(f"  Received {rx_bytes} bytes total ({write_errors} write errors)")
    return result


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    # 加载元数据
    meta_dict = json.loads(args.meta.read_text(encoding="utf-8"))
    meta = InputMeta.from_dict(meta_dict)

    input_stream = args.input_stream.read_bytes()

    # --- 模式选择 ---
    if args.mode == "emulate":
        print("[Runner] Mode: emulate (Python board simulation)")
        result_stream = emulate_result_stream(
            input_stream, args.output_dir,
            mu=args.mu,
            last_frame_valid=meta.last_frame_valid_samples,
        )
    elif args.mode == "serial":
        print(f"[Runner] Mode: serial ({args.port} @ {args.baud})")
        result_stream = run_serial_mode(args, input_stream)
        (args.result_stream).write_bytes(result_stream)
    else:  # replay
        print(f"[Runner] Mode: replay ({args.result_stream})")
        result_stream = args.result_stream.read_bytes()

    # --- 解析结果 ---
    clean = np.load(args.reference_dir / "clean_ecg_mv.npy")
    ref_qrs = np.load(args.reference_dir / "reference_qrs.npy")

    board_signal, board_qrs, hr_values = parse_result_stream(
        result_stream, clean.size, meta.input_inverse_gain_unit_to_mv,
    )
    eval_res = evaluate(ref_qrs, board_qrs)

    np.save(args.output_dir / "board_ecg_mv.npy", board_signal)
    np.save(args.output_dir / "board_qrs.npy", board_qrs)

    # --- 绘图 ---
    t = np.arange(clean.size, dtype=np.float64) / ECG_FS
    view = slice(0, 5 * ECG_FS)

    fig, axes = plt.subplots(2, 1, figsize=(13, 7), constrained_layout=True)

    axes[0].plot(t[view], clean[view], color="#0f766e", lw=0.8, alpha=0.5,
                 label="Clean ref")
    axes[0].plot(t[view], board_signal[view], color="#2563eb", lw=0.8,
                 label="Board output")
    axes[0].legend(fontsize=8)
    axes[0].set_title("Board Output vs Clean Reference")
    axes[0].set_ylabel("mV")
    axes[0].grid(alpha=0.25)

    axes[1].plot(t[view], board_signal[view], color="#2563eb", lw=0.7)
    qrs_view = board_qrs[(board_qrs >= 0) & (board_qrs < view.stop)]
    if qrs_view.size > 0:
        axes[1].scatter(qrs_view / ECG_FS, board_signal[qrs_view],
                        color="#dc2626", s=25, zorder=3, label="QRS detected")
    ref_view = ref_qrs[(ref_qrs >= 0) & (ref_qrs < view.stop)]
    if ref_view.size > 0:
        axes[1].scatter(ref_view / ECG_FS, board_signal[ref_view],
                        color="#059669", s=15, zorder=2, marker="x",
                        label="Reference QRS")
    axes[1].legend(fontsize=8)
    axes[1].set_title("Board QRS Detection")
    axes[1].set_ylabel("mV")
    axes[1].set_xlabel("Time (s)")
    axes[1].grid(alpha=0.25)

    fig.savefig(args.output_dir / "board_output_overview.png", dpi=160)
    plt.close(fig)

    # --- Metrics ---
    run_metrics = {
        "mode": args.mode,
        "mu": args.mu,
        "snr_board_db": snr_db(clean, board_signal),
        "tp": eval_res.tp,
        "fp": eval_res.fp,
        "fn": eval_res.fn,
        "sensitivity": eval_res.sensitivity,
        "ppv": eval_res.ppv,
        "f1": eval_res.f1,
        "mean_abs_error_ms": eval_res.mean_abs_error_ms,
        "last_hr_bpm": float(hr_values[-1]) if hr_values else 0.0,
    }
    (args.output_dir / "runner_metrics.json").write_text(
        json.dumps(run_metrics, indent=2), encoding="utf-8"
    )

    print("\n========== RUNNER RESULTS ==========")
    print(json.dumps(run_metrics, indent=2))
    print(f"\nOutputs saved to: {args.output_dir}")
    print("Done.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Runner failed: {exc}", file=sys.stderr)
        raise
