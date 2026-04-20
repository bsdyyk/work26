from __future__ import annotations

import json
from pathlib import Path

import matplotlib
import numpy as np
import wfdb
from scipy import interpolate

matplotlib.use("Agg")
import matplotlib.pyplot as plt


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "outputs"
FS = 360
DOWNSAMPLE = 4


def crc16_ccitt(data: bytes, poly: int = 0x1021, init: int = 0xFFFF) -> int:
    crc = init
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ poly) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def load_ecg_segment(duration_s: float = 10.0) -> np.ndarray:
    record = wfdb.rdrecord("100", pn_dir="mitdb", sampfrom=0, sampto=int(duration_s * FS), channels=[0])
    return record.p_signal[:, 0].astype(np.float64)


def snr_db(reference: np.ndarray, estimate: np.ndarray) -> float:
    noise = estimate - reference
    return float(10.0 * np.log10(np.sum(reference**2) / (np.sum(noise**2) + 1e-12)))


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    x = load_ecg_segment()
    t = np.arange(x.size, dtype=np.float64) / FS
    x_lr = x[::DOWNSAMPLE]
    t_lr = t[::DOWNSAMPLE]
    spline = interpolate.CubicSpline(t_lr, x_lr, bc_type="natural")
    x_rec = spline(t)
    rmse = float(np.sqrt(np.mean((x - x_rec) ** 2)))
    metrics = {
        "fs_hz": FS,
        "duration_s": float(t[-1]),
        "downsample_factor": DOWNSAMPLE,
        "rmse": rmse,
        "snr_reconstruction_db": snr_db(x, x_rec),
        "correlation": float(np.corrcoef(x, x_rec)[0, 1]),
    }
    (OUTPUT_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    np.savetxt(OUTPUT_DIR / "downsampled_points.csv", np.column_stack([t_lr, x_lr]), delimiter=",", fmt="%.8f")
    q15 = np.round(np.clip((x_lr / (np.max(np.abs(x_lr)) + 1e-12)) * 0.9, -1.0, 1.0) * 32767.0).astype(np.int16)
    (OUTPUT_DIR / "spline_input_q15.bin").write_bytes(q15.astype("<i2").tobytes())
    np.save(OUTPUT_DIR / "original.npy", x)
    np.save(OUTPUT_DIR / "reconstructed.npy", x_rec)
    np.save(OUTPUT_DIR / "downsampled.npy", x_lr)
    packets = []
    frame_len = 64
    padded = np.zeros(int(np.ceil(q15.size / frame_len)) * frame_len, dtype=np.int16)
    padded[: q15.size] = q15
    for frame_id, start in enumerate(range(0, padded.size, frame_len)):
        frame = padded[start : start + frame_len]
        payload = frame.astype("<i2").tobytes()
        header = (0x55AA).to_bytes(2, "little") + frame_id.to_bytes(2, "little") + len(payload).to_bytes(2, "little")
        crc = crc16_ccitt(header + payload)
        packets.append(header + payload + crc.to_bytes(2, "little"))
    (OUTPUT_DIR / "spline_input_stream.bin").write_bytes(b"".join(packets))

    view = slice(0, 5 * FS)
    fig, axes = plt.subplots(3, 1, figsize=(12, 8), constrained_layout=True)
    axes[0].plot(t[view], x[view], color="#1d4ed8", linewidth=0.8, label="Original")
    axes[0].plot(t[view], x_rec[view], color="#dc2626", linewidth=0.8, label="Spline reconstructed")
    axes[0].legend()
    axes[0].set_title("ECG reconstruction")
    axes[1].stem(t_lr[:100], x_lr[:100], linefmt="#0f766e", markerfmt=" ", basefmt=" ")
    axes[1].set_title("Downsampled points")
    axes[2].plot(t[view], x[view] - x_rec[view], color="#7c3aed", linewidth=0.8)
    axes[2].set_title("Reconstruction error")
    for ax in axes:
        ax.grid(alpha=0.25)
    fig.savefig(OUTPUT_DIR / "spline_overview.png", dpi=160)
    plt.close(fig)
    print("Spline interpolation demo finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
