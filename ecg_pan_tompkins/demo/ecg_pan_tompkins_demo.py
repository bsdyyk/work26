from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from ecg_pan_tompkins_shared import (
    BANDPASS_SOS,
    CMSIS_BIQUAD_COEFFS,
    DERIVATIVE_TAPS,
    ECG_FS,
    MWI_SAMPLES,
    add_ecg_noise,
    evaluate_detection,
    export_stm32_input_stream,
    load_mitdb_segment,
    run_offline_pan_tompkins,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MIT-BIH ECG denoising and Pan-Tompkins demo.")
    parser.add_argument("--record", default="100", help="MIT-BIH record id, for example 100 or 119.")
    parser.add_argument("--duration", type=float, default=30.0, help="Segment duration in seconds.")
    parser.add_argument("--start", type=float, default=0.0, help="Start time in seconds.")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "outputs")
    parser.add_argument("--seed", type=int, default=7)
    return parser.parse_args()


def save_plot_overview(
    output_dir: Path,
    fs: int,
    clean_mv: np.ndarray,
    noisy_mv: np.ndarray,
    bandpassed: np.ndarray,
    integrated: np.ndarray,
    ref_peaks: np.ndarray,
    det_peaks: np.ndarray,
) -> None:
    t = np.arange(clean_mv.size, dtype=np.float64) / fs
    fig, axes = plt.subplots(4, 1, figsize=(13, 10), sharex=True, constrained_layout=True)

    axes[0].plot(t, clean_mv, color="#0f766e", linewidth=0.9)
    axes[0].set_title("Clean ECG (MIT-BIH)")
    axes[0].set_ylabel("mV")

    axes[1].plot(t, noisy_mv, color="#b91c1c", linewidth=0.8)
    axes[1].set_title("Noisy ECG")
    axes[1].set_ylabel("mV")

    axes[2].plot(t, bandpassed, color="#1d4ed8", linewidth=0.8)
    axes[2].scatter(ref_peaks / fs, bandpassed[ref_peaks], color="#059669", s=18, label="Reference QRS")
    axes[2].scatter(det_peaks / fs, bandpassed[det_peaks], color="#dc2626", s=18, label="Detected R peaks")
    axes[2].set_title("Band-passed ECG with peaks")
    axes[2].set_ylabel("norm")
    axes[2].legend(loc="upper right")

    axes[3].plot(t, integrated, color="#7c3aed", linewidth=0.8)
    axes[3].scatter(det_peaks / fs, integrated[np.clip(det_peaks, 0, integrated.size - 1)], color="#ea580c", s=18)
    axes[3].set_title("Moving-window integrated signal")
    axes[3].set_ylabel("energy")
    axes[3].set_xlabel("Time (s)")

    for ax in axes:
        ax.grid(alpha=0.25)

    fig.savefig(output_dir / "ecg_overview.png", dpi=160)
    plt.close(fig)


def save_plot_zoom(
    output_dir: Path,
    fs: int,
    noisy_mv: np.ndarray,
    bandpassed: np.ndarray,
    integrated: np.ndarray,
    ref_peaks: np.ndarray,
    det_peaks: np.ndarray,
    start_s: float = 5.0,
    duration_s: float = 5.0,
) -> None:
    start = int(start_s * fs)
    stop = min(noisy_mv.size, int((start_s + duration_s) * fs))
    t = np.arange(start, stop, dtype=np.float64) / fs

    fig, axes = plt.subplots(3, 1, figsize=(13, 8), sharex=True, constrained_layout=True)
    axes[0].plot(t, noisy_mv[start:stop], color="#b91c1c", linewidth=0.9)
    axes[0].set_title("Noisy ECG zoom")
    axes[0].grid(alpha=0.25)

    axes[1].plot(t, bandpassed[start:stop], color="#1d4ed8", linewidth=0.9)
    ref = ref_peaks[(ref_peaks >= start) & (ref_peaks < stop)]
    det = det_peaks[(det_peaks >= start) & (det_peaks < stop)]
    axes[1].scatter(ref / fs, bandpassed[ref], color="#059669", s=20, label="Reference")
    axes[1].scatter(det / fs, bandpassed[det], color="#dc2626", s=20, label="Detected")
    axes[1].set_title("Band-passed ECG zoom")
    axes[1].legend(loc="upper right")
    axes[1].grid(alpha=0.25)

    axes[2].plot(t, integrated[start:stop], color="#7c3aed", linewidth=0.9)
    axes[2].scatter(det / fs, integrated[det], color="#ea580c", s=20)
    axes[2].set_title("Integrated signal zoom")
    axes[2].set_xlabel("Time (s)")
    axes[2].grid(alpha=0.25)

    fig.savefig(output_dir / "ecg_detection_zoom.png", dpi=160)
    plt.close(fig)


def save_plot_spectrum(output_dir: Path, fs: int, noisy_mv: np.ndarray, bandpassed: np.ndarray) -> None:
    freqs = np.fft.rfftfreq(noisy_mv.size, d=1.0 / fs)
    noisy_mag = np.abs(np.fft.rfft(noisy_mv))
    filtered_mag = np.abs(np.fft.rfft(bandpassed))

    fig, ax = plt.subplots(figsize=(12, 4), constrained_layout=True)
    ax.plot(freqs, 20.0 * np.log10(noisy_mag + 1e-8), label="Noisy ECG", color="#991b1b")
    ax.plot(freqs, 20.0 * np.log10(filtered_mag + 1e-8), label="Band-passed ECG", color="#0f766e")
    ax.set_xlim(0, 80)
    ax.set_xlabel("Frequency (Hz)")
    ax.set_ylabel("Magnitude (dB)")
    ax.set_title("Before/after denoising spectrum")
    ax.grid(alpha=0.25)
    ax.legend()
    fig.savefig(output_dir / "ecg_spectrum.png", dpi=160)
    plt.close(fig)


def main() -> None:
    args = parse_args()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    segment = load_mitdb_segment(record_name=args.record, duration_s=args.duration, start_s=args.start)
    noisy_mv, noise_meta = add_ecg_noise(segment.signal_clean_mv, segment.fs, seed=args.seed)
    result = run_offline_pan_tompkins(noisy_mv, segment.fs)
    evaluation = evaluate_detection(segment.qrs_reference_samples, result.r_peaks, segment.fs)

    np.save(output_dir / "clean_ecg_mv.npy", segment.signal_clean_mv)
    np.save(output_dir / "noisy_ecg_mv.npy", noisy_mv)
    np.save(output_dir / "bandpassed_ecg.npy", result.bandpassed)
    np.save(output_dir / "integrated_signal.npy", result.integrated)
    np.save(output_dir / "reference_qrs.npy", segment.qrs_reference_samples)
    np.save(output_dir / "detected_r_peaks.npy", result.r_peaks)
    np.savetxt(output_dir / "bandpass_sos.csv", BANDPASS_SOS, delimiter=",", fmt="%.12f")
    np.savetxt(output_dir / "cmsis_biquad_coeffs.csv", CMSIS_BIQUAD_COEFFS.reshape(1, -1), delimiter=",", fmt="%.12f")
    np.savetxt(output_dir / "derivative_taps.csv", DERIVATIVE_TAPS.reshape(1, -1), delimiter=",", fmt="%.12f")

    input_meta = export_stm32_input_stream(noisy_mv, output_dir)

    metrics = {
        "record_name": segment.record_name,
        "sample_rate_hz": segment.fs,
        "duration_s": args.duration,
        "start_s": args.start,
        "reference_qrs_count": int(segment.qrs_reference_samples.size),
        "detected_qrs_count": int(result.r_peaks.size),
        "threshold": result.threshold,
        "mean_hr_bpm": result.mean_hr_bpm,
        "tp": evaluation.tp,
        "fp": evaluation.fp,
        "fn": evaluation.fn,
        "sensitivity": evaluation.sensitivity,
        "positive_predictive_value": evaluation.positive_predictive_value,
        "f1_score": evaluation.f1_score,
        "mean_abs_error_ms": evaluation.mean_abs_error_ms,
        "moving_window_samples": MWI_SAMPLES,
        "noise_config": noise_meta,
        "stm32_input_meta": input_meta,
    }
    (output_dir / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    save_plot_overview(
        output_dir=output_dir,
        fs=segment.fs,
        clean_mv=segment.signal_clean_mv,
        noisy_mv=noisy_mv,
        bandpassed=result.bandpassed,
        integrated=result.integrated,
        ref_peaks=segment.qrs_reference_samples,
        det_peaks=result.r_peaks,
    )
    save_plot_zoom(
        output_dir=output_dir,
        fs=segment.fs,
        noisy_mv=noisy_mv,
        bandpassed=result.bandpassed,
        integrated=result.integrated,
        ref_peaks=segment.qrs_reference_samples,
        det_peaks=result.r_peaks,
    )
    save_plot_spectrum(output_dir=output_dir, fs=segment.fs, noisy_mv=noisy_mv, bandpassed=result.bandpassed)

    print("ECG Pan-Tompkins demo finished.")
    print(f"Output directory: {output_dir}")
    print(
        "Detection:",
        f"TP={evaluation.tp}, FP={evaluation.fp}, FN={evaluation.fn},",
        f"Se={evaluation.sensitivity:.4f}, PPV={evaluation.positive_predictive_value:.4f}, F1={evaluation.f1_score:.4f}",
    )
    print(
        "Timing:",
        f"mean_abs_error_ms={evaluation.mean_abs_error_ms:.2f}, mean_hr_bpm={result.mean_hr_bpm:.2f}",
    )
    print(
        "STM32 export:",
        input_meta["q15_file"],
        input_meta["stream_file"],
    )


if __name__ == "__main__":
    main()
