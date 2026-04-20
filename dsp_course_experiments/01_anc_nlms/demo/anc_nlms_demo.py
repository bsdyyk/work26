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
FS = 8000
FRAME_LEN = 256
FILTER_LEN = 48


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


def voice_like_signal(fs: int, duration_s: float) -> np.ndarray:
    t = np.arange(int(fs * duration_s), dtype=np.float64) / fs
    pitch = 180.0 + 30.0 * np.sin(2.0 * np.pi * 0.5 * t)
    phase = 2.0 * np.pi * np.cumsum(pitch) / fs
    env = 0.5 + 0.35 * np.sin(2.0 * np.pi * 2.1 * t + 0.1) + 0.15 * np.sin(2.0 * np.pi * 3.7 * t)
    env = np.clip(env, 0.1, None)
    x = (
        np.sin(phase)
        + 0.45 * np.sin(2.0 * phase + 0.3)
        + 0.22 * np.sin(3.0 * phase + 0.5)
    )
    x *= env
    x /= np.max(np.abs(x)) + 1e-12
    return x


def generate_inputs(fs: int, duration_s: float, seed: int = 7) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    clean = voice_like_signal(fs, duration_s)
    rng = np.random.default_rng(seed)
    ref = signal.lfilter([1.0], [1.0, -0.92], rng.standard_normal(clean.size))
    ref = ref / (np.max(np.abs(ref)) + 1e-12)
    path = np.array([0.8, 0.25, -0.15, 0.05], dtype=np.float64)
    primary_noise = signal.lfilter(path, [1.0], ref) + 0.03 * rng.standard_normal(clean.size)
    primary = clean + 0.65 * primary_noise
    return clean, primary, ref


def snr_db(reference: np.ndarray, estimate: np.ndarray) -> float:
    noise = estimate - reference
    return float(10.0 * np.log10(np.sum(reference**2) / (np.sum(noise**2) + 1e-12)))


def nlms(primary: np.ndarray, reference: np.ndarray, filter_len: int, mu: float = 0.02, eps: float = 1e-6):
    weights = np.zeros(filter_len, dtype=np.float64)
    ref_buf = np.zeros(filter_len, dtype=np.float64)
    output = np.zeros_like(primary)
    error = np.zeros_like(primary)
    history = []

    for i in range(primary.size):
        ref_buf[1:] = ref_buf[:-1]
        ref_buf[0] = reference[i]
        y = float(np.dot(weights, ref_buf))
        e = primary[i] - y
        norm = eps + float(np.dot(ref_buf, ref_buf))
        weights += (mu / norm) * e * ref_buf
        output[i] = y
        error[i] = e
        if i % 100 == 0:
            history.append(weights.copy())
    return output, error, np.array(history)


class StreamingNLMSEmulator:
    def __init__(self, filter_len: int, mu: float = 0.02, eps: float = 1e-6):
        self.filter_len = filter_len
        self.mu = mu
        self.eps = eps
        self.weights = np.zeros(filter_len, dtype=np.float64)
        self.ref_buf = np.zeros(filter_len, dtype=np.float64)

    def process(self, primary: np.ndarray, reference: np.ndarray) -> np.ndarray:
        error = np.zeros_like(primary)
        for i in range(primary.size):
            self.ref_buf[1:] = self.ref_buf[:-1]
            self.ref_buf[0] = reference[i]
            y = float(np.dot(self.weights, self.ref_buf))
            e = primary[i] - y
            norm = self.eps + float(np.dot(self.ref_buf, self.ref_buf))
            self.weights += (self.mu / norm) * e * self.ref_buf
            error[i] = e
        return error


def board_emulation(primary: np.ndarray, reference: np.ndarray) -> np.ndarray:
    emulator = StreamingNLMSEmulator(FILTER_LEN)
    outputs = []
    for start in range(0, primary.size, FRAME_LEN):
        stop = min(primary.size, start + FRAME_LEN)
        outputs.append(emulator.process(primary[start:stop], reference[start:stop]))
    return np.concatenate(outputs)


def export_stream(primary: np.ndarray, reference: np.ndarray, output_dir: Path) -> None:
    stereo = np.empty(primary.size * 2, dtype=np.float32)
    stereo[0::2] = primary.astype(np.float32)
    stereo[1::2] = reference.astype(np.float32)
    norm = np.max(np.abs(stereo)) + 1e-12
    stereo /= norm
    q15 = np.round(np.clip(stereo, -1.0, 1.0) * 32767.0).astype(np.int16)
    (output_dir / "anc_input_q15.bin").write_bytes(q15.astype("<i2").tobytes())

    frame_samples = FRAME_LEN * 2
    packets = []
    for frame_id, start in enumerate(range(0, q15.size, frame_samples)):
        payload = q15[start : start + frame_samples]
        if payload.size < frame_samples:
            padded = np.zeros(frame_samples, dtype=np.int16)
            padded[: payload.size] = payload
            payload = padded
        payload_bytes = payload.astype("<i2").tobytes()
        header = frame_id.to_bytes(2, "little") + len(payload_bytes).to_bytes(2, "little")
        crc = crc16_ccitt(header + payload_bytes)
        packets.append((0x55AA).to_bytes(2, "little") + header + payload_bytes + crc.to_bytes(2, "little"))
    (output_dir / "anc_input_stream.bin").write_bytes(b"".join(packets))


def save_plots(clean: np.ndarray, primary: np.ndarray, enhanced: np.ndarray, board: np.ndarray, history: np.ndarray) -> None:
    t = np.arange(clean.size) / FS
    view = slice(0, min(clean.size, FS // 2))
    fig, axes = plt.subplots(3, 1, figsize=(12, 8), sharex=True, constrained_layout=True)
    axes[0].plot(t[view], primary[view], color="#b91c1c", linewidth=0.8, label="Primary")
    axes[0].plot(t[view], clean[view], color="#0f766e", linewidth=0.8, label="Clean")
    axes[0].legend()
    axes[0].set_title("Input vs clean")
    axes[1].plot(t[view], enhanced[view], color="#2563eb", linewidth=0.8, label="Offline NLMS")
    axes[1].plot(t[view], board[view], color="#7c3aed", linewidth=0.8, label="Board emulation")
    axes[1].legend()
    axes[1].set_title("Enhanced outputs")
    freqs = np.fft.rfftfreq(clean.size, d=1.0 / FS)
    axes[2].plot(freqs, 20 * np.log10(np.abs(np.fft.rfft(primary)) + 1e-8), color="#991b1b", label="Primary")
    axes[2].plot(freqs, 20 * np.log10(np.abs(np.fft.rfft(enhanced)) + 1e-8), color="#0f766e", label="Enhanced")
    axes[2].set_xlim(0, 3000)
    axes[2].legend()
    axes[2].set_title("Spectrum comparison")
    for ax in axes:
        ax.grid(alpha=0.25)
    fig.savefig(OUTPUT_DIR / "anc_overview.png", dpi=160)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(12, 4), constrained_layout=True)
    if history.size:
        ax.imshow(history.T, aspect="auto", origin="lower", cmap="viridis")
    ax.set_title("Adaptive filter weight evolution")
    ax.set_xlabel("Snapshot")
    ax.set_ylabel("Tap index")
    fig.savefig(OUTPUT_DIR / "anc_weights.png", dpi=160)
    plt.close(fig)


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    clean, primary, reference = generate_inputs(FS, duration_s=3.0)
    _, enhanced, history = nlms(primary, reference, FILTER_LEN)
    board = board_emulation(primary, reference)

    metrics = {
        "fs_hz": FS,
        "frame_len": FRAME_LEN,
        "filter_len": FILTER_LEN,
        "snr_in_db": snr_db(clean, primary),
        "snr_out_db": snr_db(clean, enhanced),
        "board_snr_out_db": snr_db(clean, board),
        "erle_db": float(10.0 * np.log10(np.sum(primary**2) / (np.sum(enhanced**2) + 1e-12))),
    }
    (OUTPUT_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    export_stream(primary, reference, OUTPUT_DIR)
    save_plots(clean, primary, enhanced, board, history)
    print("ANC/NLMS demo finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
