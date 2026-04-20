from __future__ import annotations

import json
from pathlib import Path

import matplotlib
import numpy as np
from scipy import signal

matplotlib.use("Agg")
import matplotlib.pyplot as plt


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "outputs"
FS = 16000
FRAME_LEN = 1024
MAX_DELAY = 48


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


def gcc_phat(x: np.ndarray, y: np.ndarray, max_delay: int) -> tuple[int, np.ndarray, np.ndarray]:
    n = 1
    while n < x.size + y.size:
        n <<= 1
    X = np.fft.rfft(x, n=n)
    Y = np.fft.rfft(y, n=n)
    R = X * np.conj(Y)
    R /= np.abs(R) + 1e-12
    cc = np.fft.irfft(R, n=n)
    cc = np.concatenate([cc[-max_delay:], cc[: max_delay + 1]])
    lags = np.arange(-max_delay, max_delay + 1)
    delay = -int(lags[np.argmax(cc)])
    return delay, lags, cc


def generate_frame(delay_samples: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    t = np.arange(FRAME_LEN, dtype=np.float64) / FS
    burst = signal.chirp(t, f0=400.0, f1=2200.0, t1=t[-1] if t[-1] > 0 else 1.0, method="linear")
    window = signal.windows.tukey(FRAME_LEN, alpha=0.4)
    burst *= window
    x = burst + 0.02 * rng.standard_normal(FRAME_LEN)
    y = np.roll(burst, delay_samples) + 0.02 * rng.standard_normal(FRAME_LEN)
    return x, y


def build_dataset() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    true_delays = np.array([-18, -9, -3, 0, 5, 11, 17, 24], dtype=np.int32)
    xs = []
    ys = []
    for idx, delay in enumerate(true_delays):
        x, y = generate_frame(int(delay), seed=idx + 1)
        xs.append(x)
        ys.append(y)
    return np.stack(xs), np.stack(ys), true_delays


def export_stream(xs: np.ndarray, ys: np.ndarray) -> None:
    stereo = np.empty(xs.size * 2, dtype=np.float32)
    stereo[0::2] = xs.reshape(-1).astype(np.float32)
    stereo[1::2] = ys.reshape(-1).astype(np.float32)
    stereo /= np.max(np.abs(stereo)) + 1e-12
    q15 = np.round(np.clip(stereo, -1.0, 1.0) * 32767.0).astype(np.int16)
    (OUTPUT_DIR / "gcc_input_q15.bin").write_bytes(q15.astype("<i2").tobytes())

    payload_samples = FRAME_LEN * 2
    packets = []
    for frame_id in range(xs.shape[0]):
        payload = q15[frame_id * payload_samples : (frame_id + 1) * payload_samples]
        payload_bytes = payload.astype("<i2").tobytes()
        header = frame_id.to_bytes(2, "little") + len(payload_bytes).to_bytes(2, "little")
        crc = crc16_ccitt(header + payload_bytes)
        packets.append((0x55AA).to_bytes(2, "little") + header + payload_bytes + crc.to_bytes(2, "little"))
    (OUTPUT_DIR / "gcc_input_stream.bin").write_bytes(b"".join(packets))


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    xs, ys, true_delays = build_dataset()
    estimated = []
    example_lags = None
    example_cc = None
    for x, y in zip(xs, ys):
        delay, lags, cc = gcc_phat(x, y, MAX_DELAY)
        estimated.append(delay)
        if example_lags is None:
            example_lags = lags
            example_cc = cc
    estimated = np.array(estimated, dtype=np.int32)
    mae = float(np.mean(np.abs(estimated - true_delays)))
    accuracy = float(np.mean(estimated == true_delays))

    metrics = {
        "fs_hz": FS,
        "frame_len": FRAME_LEN,
        "max_delay_samples": MAX_DELAY,
        "mae_samples": mae,
        "accuracy_exact": accuracy,
        "true_delays": true_delays.tolist(),
        "estimated_delays": estimated.tolist(),
    }
    (OUTPUT_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    export_stream(xs, ys)

    t = np.arange(FRAME_LEN) / FS
    fig, axes = plt.subplots(3, 1, figsize=(12, 8), constrained_layout=True)
    axes[0].plot(t, xs[0], color="#1d4ed8", linewidth=0.8, label="Ch1")
    axes[0].plot(t, ys[0], color="#b91c1c", linewidth=0.8, label="Ch2")
    axes[0].legend()
    axes[0].set_title("Example delayed frame")
    axes[1].plot(example_lags, example_cc, color="#0f766e", linewidth=0.8)
    axes[1].set_title("GCC-PHAT correlation")
    axes[1].set_xlabel("Lag (samples)")
    axes[2].plot(true_delays, "o-", label="True", color="#7c3aed")
    axes[2].plot(estimated, "s--", label="Estimated", color="#ea580c")
    axes[2].set_title("Delay estimation across frames")
    axes[2].set_xlabel("Frame index")
    axes[2].legend()
    for ax in axes:
        ax.grid(alpha=0.25)
    fig.savefig(OUTPUT_DIR / "gcc_overview.png", dpi=160)
    plt.close(fig)
    print("GCC/TDOA demo finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
