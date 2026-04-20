from __future__ import annotations

import json
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "outputs"
FS = 2048
FRAME_LEN = 1024
SHAFT_HZ = 30.0
FAULT_HZ = 120.0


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


def generate_frame(kind: str, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(FRAME_LEN, dtype=np.float64) / FS
    x = 0.9 * np.sin(2.0 * np.pi * SHAFT_HZ * t) + 0.35 * np.sin(2.0 * np.pi * 2.0 * SHAFT_HZ * t)
    if kind == "fault":
        x += 0.45 * np.sin(2.0 * np.pi * FAULT_HZ * t)
        x += 0.18 * np.sin(2.0 * np.pi * (FAULT_HZ - SHAFT_HZ) * t)
        x += 0.18 * np.sin(2.0 * np.pi * (FAULT_HZ + SHAFT_HZ) * t)
    x += 0.05 * rng.standard_normal(FRAME_LEN)
    return x


def classify_frame(x: np.ndarray) -> tuple[str, float, float]:
    windowed = x * np.hanning(x.size)
    mag = np.abs(np.fft.rfft(windowed))
    freqs = np.fft.rfftfreq(x.size, d=1.0 / FS)
    fault_band = (freqs >= 90.0) & (freqs <= 150.0)
    shaft_band = (freqs >= 20.0) & (freqs <= 40.0)
    fault_energy = float(np.sum(mag[fault_band] ** 2))
    shaft_energy = float(np.sum(mag[shaft_band] ** 2))
    ratio = fault_energy / (shaft_energy + 1e-12)
    label = "fault" if ratio > 0.10 else "normal"
    if np.any(fault_band):
        fault_freqs = freqs[fault_band]
        fault_mag = mag[fault_band]
        peak_hz = float(fault_freqs[np.argmax(fault_mag)])
    else:
        peak_hz = 0.0
    return label, ratio, peak_hz


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    labels = ["normal", "normal", "fault", "fault", "normal", "fault", "normal", "fault"]
    frames = np.stack([generate_frame(label, i + 1) for i, label in enumerate(labels)])
    pred = []
    ratios = []
    peaks = []
    for frame in frames:
        label, ratio, peak = classify_frame(frame)
        pred.append(label)
        ratios.append(ratio)
        peaks.append(peak)
    accuracy = float(np.mean(np.array(labels) == np.array(pred)))
    fault_peak_mae = float(np.mean([abs(p - FAULT_HZ) for p, y in zip(peaks, labels) if y == "fault"]))

    mono = frames.reshape(-1).astype(np.float32)
    mono /= np.max(np.abs(mono)) + 1e-12
    q15 = np.round(np.clip(mono, -1.0, 1.0) * 32767.0).astype(np.int16)
    (OUTPUT_DIR / "vibration_input_q15.bin").write_bytes(q15.astype("<i2").tobytes())
    packets = []
    frame_q15 = np.round(np.clip(frames / (np.max(np.abs(frames)) + 1e-12), -1.0, 1.0) * 32767.0).astype(np.int16)
    for frame_id, frame in enumerate(frame_q15):
        payload = frame.astype("<i2").tobytes()
        header = (0x55AA).to_bytes(2, "little") + frame_id.to_bytes(2, "little") + len(payload).to_bytes(2, "little")
        crc = crc16_ccitt(header + payload)
        packets.append(header + payload + crc.to_bytes(2, "little"))
    (OUTPUT_DIR / "vibration_input_stream.bin").write_bytes(b"".join(packets))
    np.save(OUTPUT_DIR / "frames.npy", frames)

    metrics = {
        "fs_hz": FS,
        "frame_len": FRAME_LEN,
        "shaft_hz": SHAFT_HZ,
        "fault_hz": FAULT_HZ,
        "labels": labels,
        "predicted": pred,
        "accuracy": accuracy,
        "fault_peak_mae_hz": fault_peak_mae,
    }
    (OUTPUT_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    freqs = np.fft.rfftfreq(FRAME_LEN, d=1.0 / FS)
    normal_mag = np.abs(np.fft.rfft(frames[0] * np.hanning(FRAME_LEN)))
    fault_mag = np.abs(np.fft.rfft(frames[2] * np.hanning(FRAME_LEN)))
    fig, axes = plt.subplots(2, 1, figsize=(12, 7), constrained_layout=True)
    axes[0].plot(freqs, 20 * np.log10(normal_mag + 1e-8), color="#2563eb", label="Normal")
    axes[0].plot(freqs, 20 * np.log10(fault_mag + 1e-8), color="#dc2626", label="Fault")
    axes[0].set_xlim(0, 300)
    axes[0].legend()
    axes[0].grid(alpha=0.25)
    axes[0].set_title("Spectrum comparison")
    axes[1].bar(np.arange(len(labels)) - 0.15, ratios, width=0.3, color="#7c3aed", label="Fault/shaft ratio")
    axes[1].plot(np.arange(len(labels)), [0.10] * len(labels), "--", color="#ea580c", label="Threshold")
    axes[1].set_xticks(range(len(labels)))
    axes[1].set_xticklabels([f"{gt}/{pd}" for gt, pd in zip(labels, pred)], rotation=20)
    axes[1].legend()
    axes[1].grid(alpha=0.25)
    axes[1].set_title("Frame diagnostics")
    fig.savefig(OUTPUT_DIR / "vibration_overview.png", dpi=160)
    plt.close(fig)
    print("Vibration FFT demo finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
