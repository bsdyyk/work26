from __future__ import annotations

import argparse
import json
from itertools import permutations
from pathlib import Path

import matplotlib
import numpy as np
from scipy.io import wavfile
from scipy.signal import spectrogram

matplotlib.use("Agg")
import matplotlib.pyplot as plt


EPS = 1e-12
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Self-contained 2-channel blind source separation demo."
    )
    parser.add_argument("--sample-rate", type=int, default=16000)
    parser.add_argument("--duration", type=float, default=2.0)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "outputs",
        help="Directory used to store plots, audio, and exported STM32 input frames.",
    )
    parser.add_argument(
        "--frame-len",
        type=int,
        default=256,
        help="Frame length used when exporting interleaved data for STM32.",
    )
    parser.add_argument(
        "--noise-std",
        type=float,
        default=0.01,
        help="Gaussian noise added after mixing to avoid over-clean synthetic data.",
    )
    return parser.parse_args()


def normalize(x: np.ndarray) -> np.ndarray:
    peak = np.max(np.abs(x)) + EPS
    return x / peak


def generate_sources(fs: int, duration: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    sample_count = int(fs * duration)
    t = np.arange(sample_count, dtype=np.float64) / fs

    pitch = 170.0 + 35.0 * np.sin(2.0 * np.pi * 0.45 * t)
    phase = 2.0 * np.pi * np.cumsum(pitch) / fs
    envelope = (
        0.55
        + 0.30 * np.sin(2.0 * np.pi * 2.0 * t + 0.4)
        + 0.15 * np.sin(2.0 * np.pi * 3.7 * t)
    )
    envelope = np.clip(envelope, 0.1, None)
    voice = (
        np.sin(phase)
        + 0.45 * np.sin(2.0 * phase + 0.2)
        + 0.22 * np.sin(3.0 * phase + 0.35)
        + 0.10 * np.sin(4.0 * phase)
    )
    voice *= envelope

    chord_1 = np.sin(2.0 * np.pi * 440.0 * t)
    chord_2 = np.sin(2.0 * np.pi * 554.37 * t + 0.4)
    chord_3 = np.sin(2.0 * np.pi * 659.25 * t + 0.7)
    bass = np.sin(2.0 * np.pi * 110.0 * t)
    beat = 0.55 + 0.45 * (np.sin(2.0 * np.pi * 2.5 * t) > 0).astype(np.float64)
    music = beat * (0.55 * chord_1 + 0.35 * chord_2 + 0.25 * chord_3) + 0.30 * bass

    voice = normalize(voice)
    music = normalize(music)
    sources = np.vstack([voice, music]).astype(np.float64)
    return t, sources[0], sources[1]


def center(X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mean = X.mean(axis=1, keepdims=True)
    return X - mean, mean


def whiten(X: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    cov = (X @ X.T) / X.shape[1]
    eigvals, eigvecs = np.linalg.eigh(cov)
    order = np.argsort(eigvals)[::-1]
    eigvals = eigvals[order]
    eigvecs = eigvecs[:, order]

    whitening = np.diag(1.0 / np.sqrt(eigvals + EPS)) @ eigvecs.T
    dewhitening = eigvecs @ np.diag(np.sqrt(eigvals + EPS))
    X_white = whitening @ X
    return X_white, whitening, dewhitening, cov


def symmetric_decorrelation(W: np.ndarray) -> np.ndarray:
    eigvals, eigvecs = np.linalg.eigh(W @ W.T)
    return (eigvecs @ np.diag(1.0 / np.sqrt(eigvals + EPS)) @ eigvecs.T) @ W


def fastica(
    X: np.ndarray,
    n_components: int,
    seed: int,
    max_iter: int = 200,
    tol: float = 1e-6,
) -> tuple[np.ndarray, np.ndarray, int]:
    rng = np.random.default_rng(seed)
    W = rng.standard_normal((n_components, n_components))
    W = symmetric_decorrelation(W)

    for iteration in range(1, max_iter + 1):
        WX = W @ X
        gwx = np.tanh(WX)
        gprime = 1.0 - gwx**2

        W_new = (gwx @ X.T) / X.shape[1] - np.diag(gprime.mean(axis=1)) @ W
        W_new = symmetric_decorrelation(W_new)

        delta = np.max(np.abs(np.abs(np.diag(W_new @ W.T)) - 1.0))
        W = W_new
        if delta < tol:
            return W, W @ X, iteration

    return W, W @ X, max_iter


def best_alignment(
    reference: np.ndarray, estimate: np.ndarray
) -> tuple[np.ndarray, np.ndarray, list[float]]:
    n_sources = reference.shape[0]
    best_perm: tuple[int, ...] | None = None
    best_score = -np.inf
    best_signs: np.ndarray | None = None

    for perm in permutations(range(n_sources)):
        aligned = estimate[list(perm)].copy()
        signs = np.ones(n_sources, dtype=np.float64)
        score = 0.0
        for idx in range(n_sources):
            corr = np.corrcoef(reference[idx], aligned[idx])[0, 1]
            if corr < 0:
                aligned[idx] *= -1.0
                signs[idx] = -1.0
                corr = -corr
            score += corr
        if score > best_score:
            best_score = score
            best_perm = perm
            best_signs = signs

    assert best_perm is not None
    assert best_signs is not None

    aligned = estimate[list(best_perm)].copy()
    correlations: list[float] = []
    for idx in range(n_sources):
        aligned[idx] *= best_signs[idx]
        correlations.append(float(np.corrcoef(reference[idx], aligned[idx])[0, 1]))
    return aligned, np.array(best_perm), correlations


def scale_invariant_snr(reference: np.ndarray, estimate: np.ndarray) -> float:
    scale = float(np.dot(estimate, reference) / (np.dot(reference, reference) + EPS))
    target = scale * reference
    noise = estimate - target
    return float(10.0 * np.log10(np.sum(target**2) / (np.sum(noise**2) + EPS)))


def save_audio(path: Path, fs: int, signal: np.ndarray) -> None:
    clipped = np.clip(signal, -1.0, 1.0)
    wavfile.write(path, fs, (clipped * 32767.0).astype(np.int16))


def export_stm32_input(
    mixed: np.ndarray, output_dir: Path, frame_len: int, sample_rate: int
) -> dict[str, object]:
    interleaved = np.empty(mixed.shape[1] * 2, dtype=np.float32)
    interleaved[0::2] = mixed[0].astype(np.float32)
    interleaved[1::2] = mixed[1].astype(np.float32)

    float_path = output_dir / "stm32_input_float32.bin"
    float_path.write_bytes(interleaved.tobytes())

    q15 = np.clip(interleaved, -1.0, 1.0)
    q15 = (q15 * 32767.0).astype(np.int16)
    q15_path = output_dir / "stm32_input_q15.bin"
    q15_path.write_bytes(q15.tobytes())

    frame_count = int(np.ceil(mixed.shape[1] / frame_len))
    meta = {
        "sample_rate": sample_rate,
        "channel_count": 2,
        "frame_len": frame_len,
        "sample_count_per_channel": int(mixed.shape[1]),
        "frame_count": frame_count,
        "float32_file": float_path.name,
        "q15_file": q15_path.name,
        "wire_order": "ch1_0,ch2_0,ch1_1,ch2_1,...",
    }
    (output_dir / "stm32_input_meta.json").write_text(
        json.dumps(meta, indent=2), encoding="utf-8"
    )
    return meta


def plot_results(
    output_dir: Path,
    t: np.ndarray,
    sources: np.ndarray,
    mixed: np.ndarray,
    recovered: np.ndarray,
    sample_rate: int,
) -> None:
    view = slice(0, min(len(t), sample_rate // 8))

    fig, axes = plt.subplots(3, 2, figsize=(12, 8), constrained_layout=True)
    axes[0, 0].plot(t[view], sources[0, view], color="#0f766e")
    axes[0, 0].set_title("Source 1: Voice-like signal")
    axes[0, 1].plot(t[view], sources[1, view], color="#b45309")
    axes[0, 1].set_title("Source 2: Music-like signal")

    axes[1, 0].plot(t[view], mixed[0, view], color="#1d4ed8")
    axes[1, 0].set_title("Observed channel 1")
    axes[1, 1].plot(t[view], mixed[1, view], color="#7c3aed")
    axes[1, 1].set_title("Observed channel 2")

    axes[2, 0].plot(t[view], recovered[0, view], color="#059669")
    axes[2, 0].set_title("Recovered source 1")
    axes[2, 1].plot(t[view], recovered[1, view], color="#dc2626")
    axes[2, 1].set_title("Recovered source 2")

    for ax in axes.ravel():
        ax.grid(alpha=0.25)
        ax.set_xlabel("Time (s)")
    fig.savefig(output_dir / "overview.png", dpi=160)
    plt.close(fig)

    fig, axes = plt.subplots(2, 2, figsize=(12, 7), constrained_layout=True)
    signal_titles = [
        ("Observed ch1 spectrogram", mixed[0]),
        ("Observed ch2 spectrogram", mixed[1]),
        ("Recovered src1 spectrogram", recovered[0]),
        ("Recovered src2 spectrogram", recovered[1]),
    ]
    for ax, (title, signal) in zip(axes.ravel(), signal_titles):
        freqs, times, spec = spectrogram(
            signal,
            fs=sample_rate,
            window="hann",
            nperseg=256,
            noverlap=128,
            scaling="spectrum",
            mode="magnitude",
        )
        ax.pcolormesh(times, freqs, 20.0 * np.log10(spec + 1e-8), shading="gouraud")
        ax.set_ylim(0, 3000)
        ax.set_title(title)
        ax.set_xlabel("Time (s)")
        ax.set_ylabel("Freq (Hz)")
    fig.savefig(output_dir / "spectrograms.png", dpi=160)
    plt.close(fig)


def main() -> None:
    args = parse_args()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(args.seed)
    t, source_1, source_2 = generate_sources(args.sample_rate, args.duration)
    sources = np.vstack([source_1, source_2])

    mixing_matrix = np.array([[0.85, 0.35], [0.45, 0.90]], dtype=np.float64)
    mixed = mixing_matrix @ sources
    mixed += args.noise_std * rng.standard_normal(mixed.shape)
    mixed = normalize(mixed)

    centered, mean = center(mixed)
    white, whitening, dewhitening, covariance = whiten(centered)
    W, estimated, iterations = fastica(
        white, n_components=2, seed=args.seed, max_iter=200, tol=1e-6
    )
    recovered, permutation, correlations = best_alignment(sources, estimated)
    recovered = np.vstack([normalize(recovered[0]), normalize(recovered[1])])

    metrics = {
        "fastica_iterations": iterations,
        "mixing_matrix": mixing_matrix.tolist(),
        "separation_matrix_whitened_domain": W.tolist(),
        "reconstruction_matrix_input_domain": (W @ whitening).tolist(),
        "channel_covariance": covariance.tolist(),
        "input_mean": mean.ravel().tolist(),
        "permutation": permutation.tolist(),
        "correlation_source_1": correlations[0],
        "correlation_source_2": correlations[1],
        "si_snr_source_1_db": scale_invariant_snr(sources[0], recovered[0]),
        "si_snr_source_2_db": scale_invariant_snr(sources[1], recovered[1]),
    }

    np.save(output_dir / "sources.npy", sources)
    np.save(output_dir / "mixed.npy", mixed)
    np.save(output_dir / "recovered.npy", recovered)
    np.savetxt(output_dir / "mixing_matrix.csv", mixing_matrix, delimiter=",", fmt="%.6f")
    np.savetxt(output_dir / "separation_matrix.csv", W @ whitening, delimiter=",", fmt="%.6f")
    (output_dir / "metrics.json").write_text(
        json.dumps(metrics, indent=2), encoding="utf-8"
    )

    save_audio(output_dir / "source_voice.wav", args.sample_rate, sources[0])
    save_audio(output_dir / "source_music.wav", args.sample_rate, sources[1])
    save_audio(output_dir / "observed_ch1.wav", args.sample_rate, mixed[0])
    save_audio(output_dir / "observed_ch2.wav", args.sample_rate, mixed[1])
    save_audio(output_dir / "recovered_voice.wav", args.sample_rate, recovered[0])
    save_audio(output_dir / "recovered_music.wav", args.sample_rate, recovered[1])

    export_meta = export_stm32_input(
        mixed=mixed,
        output_dir=output_dir,
        frame_len=args.frame_len,
        sample_rate=args.sample_rate,
    )
    plot_results(output_dir, t, sources, mixed, recovered, args.sample_rate)

    print("Blind source separation demo finished.")
    print(f"Output directory: {output_dir}")
    print(f"FastICA iterations: {iterations}")
    print(
        "Correlations:",
        f"src1={metrics['correlation_source_1']:.4f},",
        f"src2={metrics['correlation_source_2']:.4f}",
    )
    print(
        "SI-SNR(dB):",
        f"src1={metrics['si_snr_source_1_db']:.2f},",
        f"src2={metrics['si_snr_source_2_db']:.2f}",
    )
    print(
        "STM32 input export:",
        export_meta["float32_file"],
        export_meta["q15_file"],
    )


if __name__ == "__main__":
    main()
