from __future__ import annotations

import json
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "outputs"
FS = 8000
TONE_LEN = 320

ROW_FREQS = [697, 770, 852, 941]
COL_FREQS = [1209, 1336, 1477, 1633]
KEYPAD = np.array(
    [
        ["1", "2", "3", "A"],
        ["4", "5", "6", "B"],
        ["7", "8", "9", "C"],
        ["*", "0", "#", "D"],
    ]
)
TARGET_SEQUENCE = "123A456B789C*0#D"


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


def goertzel_power(x: np.ndarray, freq: float, fs: int) -> float:
    n = x.size
    k = int(0.5 + (n * freq / fs))
    omega = 2.0 * np.pi * k / n
    coeff = 2.0 * np.cos(omega)
    s0 = s1 = s2 = 0.0
    for sample in x:
        s0 = sample + coeff * s1 - s2
        s2 = s1
        s1 = s0
    return float(s1 * s1 + s2 * s2 - coeff * s1 * s2)


def tone_for_symbol(symbol: str) -> np.ndarray:
    idx = np.argwhere(KEYPAD == symbol)[0]
    row = ROW_FREQS[int(idx[0])]
    col = COL_FREQS[int(idx[1])]
    t = np.arange(TONE_LEN, dtype=np.float64) / FS
    tone = 0.5 * np.sin(2.0 * np.pi * row * t) + 0.5 * np.sin(2.0 * np.pi * col * t)
    tone *= np.hanning(TONE_LEN)
    return tone


def detect_symbol(frame: np.ndarray) -> tuple[str, np.ndarray]:
    row_powers = np.array([goertzel_power(frame, f, FS) for f in ROW_FREQS])
    col_powers = np.array([goertzel_power(frame, f, FS) for f in COL_FREQS])
    symbol = KEYPAD[int(np.argmax(row_powers)), int(np.argmax(col_powers))]
    return str(symbol), np.concatenate([row_powers, col_powers])


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    frames = np.stack([tone_for_symbol(sym) for sym in TARGET_SEQUENCE])
    detected = []
    energy_matrix = []
    for frame in frames:
        sym, energies = detect_symbol(frame)
        detected.append(sym)
        energy_matrix.append(energies)
    detected_str = "".join(detected)
    accuracy = float(np.mean(np.array(list(TARGET_SEQUENCE)) == np.array(detected)))

    mono = frames.reshape(-1).astype(np.float32)
    mono /= np.max(np.abs(mono)) + 1e-12
    q15 = np.round(np.clip(mono, -1.0, 1.0) * 32767.0).astype(np.int16)
    (OUTPUT_DIR / "dtmf_input_q15.bin").write_bytes(q15.astype("<i2").tobytes())
    packets = []
    for frame_id, frame in enumerate(np.round(np.clip(frames, -1.0, 1.0) * 32767.0).astype(np.int16)):
        payload = frame.astype("<i2").tobytes()
        header = (0x55AA).to_bytes(2, "little") + frame_id.to_bytes(2, "little") + len(payload).to_bytes(2, "little")
        crc = crc16_ccitt(header + payload)
        packets.append(header + payload + crc.to_bytes(2, "little"))
    (OUTPUT_DIR / "dtmf_input_stream.bin").write_bytes(b"".join(packets))
    np.save(OUTPUT_DIR / "dtmf_frames.npy", frames)
    np.save(OUTPUT_DIR / "dtmf_energy_matrix.npy", np.array(energy_matrix))

    metrics = {
        "fs_hz": FS,
        "tone_len": TONE_LEN,
        "target_sequence": TARGET_SEQUENCE,
        "detected_sequence": detected_str,
        "accuracy": accuracy,
    }
    (OUTPUT_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    t = np.arange(TONE_LEN) / FS
    fig, axes = plt.subplots(2, 1, figsize=(12, 7), constrained_layout=True)
    axes[0].plot(t, frames[0], color="#1d4ed8", linewidth=0.8)
    axes[0].set_title(f"Example DTMF tone: {TARGET_SEQUENCE[0]}")
    axes[0].grid(alpha=0.25)
    im = axes[1].imshow(np.array(energy_matrix).T, aspect="auto", origin="lower", cmap="magma")
    axes[1].set_yticks(range(8))
    axes[1].set_yticklabels([str(f) for f in (ROW_FREQS + COL_FREQS)])
    axes[1].set_xticks(range(len(TARGET_SEQUENCE)))
    axes[1].set_xticklabels(list(TARGET_SEQUENCE))
    axes[1].set_title("Goertzel energy by symbol")
    fig.colorbar(im, ax=axes[1], shrink=0.9)
    fig.savefig(OUTPUT_DIR / "dtmf_overview.png", dpi=160)
    plt.close(fig)

    print("DTMF/Goertzel demo finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
