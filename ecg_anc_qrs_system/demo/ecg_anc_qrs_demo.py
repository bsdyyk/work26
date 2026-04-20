from __future__ import annotations

import json
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from ecg_anc_qrs_shared import (
    ANC_FILTER_LEN,
    CMSIS_BIQUAD_COEFFS,
    DERIVATIVE_TAPS,
    ECG_FS,
    MWI_SAMPLES,
    build_segment,
    emulate_result_stream,
    evaluate,
    export_input_stream,
    generate_correlated_noise,
    nlms,
    pan_tompkins,
    parse_result_stream,
    snr_db,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "outputs"


def save_plots(clean: np.ndarray, noisy: np.ndarray, anc: np.ndarray, board: np.ndarray, ref_qrs: np.ndarray, base_qrs: np.ndarray, anc_qrs: np.ndarray, board_qrs: np.ndarray) -> None:
    t = np.arange(clean.size, dtype=np.float64) / ECG_FS
    view = slice(0, 5 * ECG_FS)
    fig, axes = plt.subplots(4, 1, figsize=(13, 10), sharex=True, constrained_layout=True)
    axes[0].plot(t[view], clean[view], color="#0f766e", linewidth=0.8, label="Clean ECG")
    axes[0].plot(t[view], noisy[view], color="#b91c1c", linewidth=0.8, label="Primary noisy ECG")
    axes[0].legend()
    axes[0].set_title("Clean vs noisy")
    axes[1].plot(t[view], anc[view], color="#2563eb", linewidth=0.8, label="Offline ANC output")
    axes[1].plot(t[view], board[view], color="#7c3aed", linewidth=0.8, label="Board emulation output")
    axes[1].legend()
    axes[1].set_title("ANC outputs")
    axes[2].plot(t[view], noisy[view], color="#b91c1c", linewidth=0.7)
    ref = ref_qrs[(ref_qrs >= 0) & (ref_qrs < view.stop)]
    base = base_qrs[(base_qrs >= 0) & (base_qrs < view.stop)]
    axes[2].scatter(ref / ECG_FS, noisy[ref], color="#059669", s=18, label="Reference")
    axes[2].scatter(base / ECG_FS, noisy[base], color="#ea580c", s=18, label="Noisy detection")
    axes[2].legend()
    axes[2].set_title("QRS on noisy ECG")
    axes[3].plot(t[view], anc[view], color="#2563eb", linewidth=0.7)
    ancv = anc_qrs[(anc_qrs >= 0) & (anc_qrs < view.stop)]
    boardv = board_qrs[(board_qrs >= 0) & (board_qrs < view.stop)]
    axes[3].scatter(ancv / ECG_FS, anc[ancv], color="#0f766e", s=18, label="Offline ANC+QRS")
    axes[3].scatter(boardv / ECG_FS, anc[boardv], color="#dc2626", s=18, label="Board emu")
    axes[3].legend()
    axes[3].set_title("QRS on ANC-enhanced ECG")
    for ax in axes:
        ax.grid(alpha=0.25)
    fig.savefig(OUTPUT_DIR / "ecg_anc_overview.png", dpi=160)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(12, 4), constrained_layout=True)
    freqs = np.fft.rfftfreq(clean.size, d=1.0 / ECG_FS)
    ax.plot(freqs, 20 * np.log10(np.abs(np.fft.rfft(noisy)) + 1e-8), color="#991b1b", label="Noisy")
    ax.plot(freqs, 20 * np.log10(np.abs(np.fft.rfft(anc)) + 1e-8), color="#0f766e", label="ANC output")
    ax.set_xlim(0, 80)
    ax.legend()
    ax.grid(alpha=0.25)
    ax.set_title("Spectrum before/after ANC")
    fig.savefig(OUTPUT_DIR / "ecg_anc_spectrum.png", dpi=160)
    plt.close(fig)


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    segment = build_segment(duration_s=30.0)
    clean = segment.clean_mv
    noisy = segment.noisy_primary_mv
    reference = segment.reference_noise_mv

    baseline_result = pan_tompkins(noisy)
    baseline_eval = evaluate(segment.qrs_reference_samples, baseline_result.r_peaks)

    anc_signal, _, _ = nlms(noisy, reference, filter_len=ANC_FILTER_LEN)
    anc_result = pan_tompkins(anc_signal)
    anc_eval = evaluate(segment.qrs_reference_samples, anc_result.r_peaks)

    input_meta = export_input_stream(noisy, reference, OUTPUT_DIR)
    result_stream = emulate_result_stream((OUTPUT_DIR / "input_stream.bin").read_bytes(), OUTPUT_DIR)
    board_signal, board_qrs, hr_values = parse_result_stream(result_stream, clean.size, input_meta["input_inverse_gain_unit_to_mv"])
    board_eval = evaluate(segment.qrs_reference_samples, board_qrs)

    metrics = {
        "record_name": segment.record_name,
        "sample_rate_hz": segment.fs,
        "anc_filter_len": ANC_FILTER_LEN,
        "moving_window_samples": MWI_SAMPLES,
        "cmsis_biquad_coeffs": CMSIS_BIQUAD_COEFFS.tolist(),
        "derivative_taps": DERIVATIVE_TAPS.tolist(),
        "snr_noisy_db": snr_db(clean, noisy),
        "snr_anc_db": snr_db(clean, anc_signal),
        "snr_board_db": snr_db(clean, board_signal),
        "baseline_detection": baseline_eval.__dict__,
        "anc_detection": anc_eval.__dict__,
        "board_detection": board_eval.__dict__,
        "baseline_mean_hr_bpm": baseline_result.mean_hr_bpm,
        "anc_mean_hr_bpm": anc_result.mean_hr_bpm,
        "board_last_hr_bpm": float(hr_values[-1]) if hr_values else 0.0,
        "input_meta": input_meta,
    }
    (OUTPUT_DIR / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    np.save(OUTPUT_DIR / "clean_ecg_mv.npy", clean)
    np.save(OUTPUT_DIR / "noisy_ecg_mv.npy", noisy)
    np.save(OUTPUT_DIR / "anc_ecg_mv.npy", anc_signal)
    np.save(OUTPUT_DIR / "board_ecg_mv.npy", board_signal)
    np.save(OUTPUT_DIR / "reference_qrs.npy", segment.qrs_reference_samples)
    np.save(OUTPUT_DIR / "baseline_qrs.npy", baseline_result.r_peaks)
    np.save(OUTPUT_DIR / "anc_qrs.npy", anc_result.r_peaks)
    np.save(OUTPUT_DIR / "board_qrs.npy", board_qrs)
    save_plots(clean, noisy, anc_signal, board_signal, segment.qrs_reference_samples, baseline_result.r_peaks, anc_result.r_peaks, board_qrs)

    print("ECG + ANC + QRS demo finished.")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
