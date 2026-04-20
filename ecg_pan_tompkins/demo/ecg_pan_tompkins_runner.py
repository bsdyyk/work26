from __future__ import annotations

import argparse
import json
import struct
import sys
import time
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from ecg_pan_tompkins_shared import (
    ECG_FRAME_LEN,
    INPUT_HEADER_SIZE,
    INPUT_SYNC_WORD,
    RESULT_HEADER_SIZE,
    RESULT_SYNC_WORD,
    CRC_SIZE,
    crc16_ccitt,
    emulate_result_stream,
    evaluate_detection,
    iter_input_packets,
    iter_result_packets,
)

try:
    import serial
except ImportError:  # pragma: no cover - optional dependency at runtime
    serial = None

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ECG STM32 half-simulation runner.")
    parser.add_argument("--mode", choices=["emulate", "serial", "replay"], default="emulate")
    parser.add_argument("--input-stream", type=Path, default=PROJECT_ROOT / "outputs" / "ecg_input_stream.bin")
    parser.add_argument("--result-stream", type=Path, default=PROJECT_ROOT / "outputs" / "board_result_stream.bin")
    parser.add_argument("--meta", type=Path, default=PROJECT_ROOT / "outputs" / "ecg_input_meta.json")
    parser.add_argument("--reference-dir", type=Path, default=PROJECT_ROOT / "outputs")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "runner_outputs")
    parser.add_argument("--port", default="COM3")
    parser.add_argument("--baud", type=int, default=921600)
    parser.add_argument("--timeout", type=float, default=0.5)
    return parser.parse_args()


def iter_input_packet_bytes(stream: bytes) -> list[bytes]:
    packets: list[bytes] = []
    offset = 0
    while offset + INPUT_HEADER_SIZE + CRC_SIZE <= len(stream):
        sync_word, _, payload_len = struct.unpack_from("<HHH", stream, offset)
        if sync_word != INPUT_SYNC_WORD:
            offset += 1
            continue
        packet_len = INPUT_HEADER_SIZE + payload_len + CRC_SIZE
        if offset + packet_len > len(stream):
            break
        packet = stream[offset : offset + packet_len]
        crc_recv = struct.unpack_from("<H", packet, INPUT_HEADER_SIZE + payload_len)[0]
        crc_calc = crc16_ccitt(packet[: INPUT_HEADER_SIZE + payload_len])
        if crc_recv != crc_calc:
            offset += 1
            continue
        packets.append(packet)
        offset += packet_len
    return packets


def read_result_packet(ser: serial.Serial) -> bytes:
    sync = struct.pack("<H", RESULT_SYNC_WORD)
    buffer = bytearray()
    deadline = time.time() + ser.timeout + 2.0

    while time.time() < deadline:
        chunk = ser.read(1)
        if not chunk:
            continue
        buffer.extend(chunk)
        if len(buffer) >= 2 and buffer[-2:] == sync:
            header_rest = ser.read(4)
            if len(header_rest) != 4:
                break
            header = sync + header_rest
            _, _, payload_len = struct.unpack("<HHH", header)
            payload_crc = ser.read(payload_len + CRC_SIZE)
            if len(payload_crc) != payload_len + CRC_SIZE:
                break
            packet = header + payload_crc
            crc_recv = struct.unpack_from("<H", packet, RESULT_HEADER_SIZE + payload_len)[0]
            crc_calc = crc16_ccitt(packet[: RESULT_HEADER_SIZE + payload_len])
            if crc_recv == crc_calc:
                return packet
            buffer.clear()
    raise TimeoutError("Timed out while waiting for a valid result packet.")


def run_serial_mode(args: argparse.Namespace, input_stream: bytes) -> bytes:
    if serial is None:
        raise RuntimeError("pyserial is not installed, cannot use --mode serial.")

    packets = iter_input_packet_bytes(input_stream)
    results: list[bytes] = []
    with serial.Serial(args.port, args.baud, timeout=args.timeout) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        for packet in packets:
            ser.write(packet)
            ser.flush()
            results.append(read_result_packet(ser))
    return b"".join(results)


def reconstruct_result_arrays(
    result_stream: bytes,
    sample_count: int,
    inverse_gain: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[float]]:
    filtered = np.zeros(sample_count, dtype=np.float64)
    integrated = np.zeros(sample_count, dtype=np.float64)
    beat_flags = np.zeros(sample_count, dtype=np.uint8)
    beat_indices: list[int] = []
    latest_hr_values: list[float] = []

    for frame in iter_result_packets(result_stream):
        start = frame.frame_id * ECG_FRAME_LEN
        stop = min(sample_count, start + ECG_FRAME_LEN)
        length = stop - start
        filtered[start:stop] = frame.filtered_norm[:length] * inverse_gain
        integrated[start:stop] = frame.integrated_norm[:length]
        beat_flags[start:stop] = frame.beat_flags[:length]
        indices = np.where(frame.beat_flags[:length] > 0)[0]
        beat_indices.extend((start + indices).tolist())
        latest_hr_values.append(frame.latest_hr_bpm)

    return filtered, integrated, beat_flags, np.array(beat_indices, dtype=np.int32), latest_hr_values


def save_runner_plots(
    output_dir: Path,
    fs: int,
    noisy_mv: np.ndarray,
    filtered_mv: np.ndarray,
    integrated: np.ndarray,
    reference_qrs: np.ndarray,
    detected_qrs: np.ndarray,
) -> None:
    t = np.arange(noisy_mv.size, dtype=np.float64) / fs
    fig, axes = plt.subplots(3, 1, figsize=(13, 9), sharex=True, constrained_layout=True)
    axes[0].plot(t, noisy_mv, color="#b91c1c", linewidth=0.8)
    axes[0].set_title("Board input ECG")
    axes[0].set_ylabel("mV")
    axes[0].grid(alpha=0.25)

    axes[1].plot(t, filtered_mv, color="#0f766e", linewidth=0.8)
    ref = reference_qrs[(reference_qrs >= 0) & (reference_qrs < noisy_mv.size)]
    det = detected_qrs[(detected_qrs >= 0) & (detected_qrs < noisy_mv.size)]
    axes[1].scatter(ref / fs, filtered_mv[ref], color="#2563eb", s=18, label="Reference QRS")
    if det.size:
        axes[1].scatter(det / fs, filtered_mv[det], color="#dc2626", s=18, label="Board detections")
    axes[1].set_title("Board filtered ECG")
    axes[1].set_ylabel("mV")
    axes[1].legend(loc="upper right")
    axes[1].grid(alpha=0.25)

    axes[2].plot(t, integrated, color="#7c3aed", linewidth=0.8)
    if det.size:
        safe_det = np.clip(det, 0, integrated.size - 1)
        axes[2].scatter(det / fs, integrated[safe_det], color="#ea580c", s=18)
    axes[2].set_title("Board integrated signal")
    axes[2].set_xlabel("Time (s)")
    axes[2].grid(alpha=0.25)

    fig.savefig(output_dir / "runner_overview.png", dpi=160)
    plt.close(fig)


def main() -> None:
    args = parse_args()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    meta = json.loads(args.meta.read_text(encoding="utf-8"))
    input_stream = args.input_stream.read_bytes()

    if args.mode == "emulate":
        result_stream = emulate_result_stream(input_stream)
        args.result_stream.write_bytes(result_stream)
    elif args.mode == "serial":
        result_stream = run_serial_mode(args, input_stream)
        args.result_stream.write_bytes(result_stream)
    else:
        result_stream = args.result_stream.read_bytes()

    noisy_mv = np.load(args.reference_dir / "noisy_ecg_mv.npy")
    reference_qrs = np.load(args.reference_dir / "reference_qrs.npy")
    filtered_mv, integrated, beat_flags, detected_qrs, hr_values = reconstruct_result_arrays(
        result_stream=result_stream,
        sample_count=noisy_mv.size,
        inverse_gain=float(meta["input_inverse_gain_unit_to_mv"]),
    )
    evaluation = evaluate_detection(reference_qrs, detected_qrs, fs=int(meta["sample_rate_hz"]))

    np.save(output_dir / "board_filtered_mv.npy", filtered_mv)
    np.save(output_dir / "board_integrated.npy", integrated)
    np.save(output_dir / "board_beat_flags.npy", beat_flags)
    np.save(output_dir / "board_detected_qrs.npy", detected_qrs)

    save_runner_plots(
        output_dir=output_dir,
        fs=int(meta["sample_rate_hz"]),
        noisy_mv=noisy_mv,
        filtered_mv=filtered_mv,
        integrated=integrated,
        reference_qrs=reference_qrs,
        detected_qrs=detected_qrs,
    )

    runner_metrics = {
        "mode": args.mode,
        "result_packet_count": len(list(iter_result_packets(result_stream))),
        "detected_qrs_count": int(detected_qrs.size),
        "tp": evaluation.tp,
        "fp": evaluation.fp,
        "fn": evaluation.fn,
        "sensitivity": evaluation.sensitivity,
        "positive_predictive_value": evaluation.positive_predictive_value,
        "f1_score": evaluation.f1_score,
        "mean_abs_error_ms": evaluation.mean_abs_error_ms,
        "last_reported_hr_bpm": float(hr_values[-1]) if hr_values else 0.0,
    }
    (output_dir / "runner_metrics.json").write_text(json.dumps(runner_metrics, indent=2), encoding="utf-8")

    print("ECG runner finished.")
    print(f"Mode: {args.mode}")
    print(
        "Board detection:",
        f"TP={evaluation.tp}, FP={evaluation.fp}, FN={evaluation.fn},",
        f"Se={evaluation.sensitivity:.4f}, PPV={evaluation.positive_predictive_value:.4f}, F1={evaluation.f1_score:.4f}",
    )
    print(f"Result stream: {args.result_stream.resolve()}")
    print(f"Plot: {(output_dir / 'runner_overview.png').resolve()}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # pragma: no cover - command line convenience
        print(f"Runner failed: {exc}", file=sys.stderr)
        raise
