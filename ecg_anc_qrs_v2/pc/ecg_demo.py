"""ECG + ANC + QRS 离线全流程实验 (v2 增强版)。

功能:
- 加载 MIT-BIH 记录，生成仿真噪声
- 运行离线 ANC + QRS 检测
- 运行板端仿真（Python 流式模拟 STM32 流水线）
- 生成波形图、频谱图、ANC 收敛曲线、QRS 中间步骤
- 输出 metrics.json 和 .npy 中间数据

用法:
    python ecg_demo.py --record 100 --duration 30 --mu 0.01
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

# --- 本项目模块 ---
from ecg_common import (
    ANC_FILTER_LEN,
    ANC_MU,
    CMSIS_BIQUAD_COEFFS,
    DERIVATIVE_TAPS,
    ECG_FS,
    FRAME_LEN,
    MWI_SAMPLES,
    export_input_stream,
    parse_result_stream,
)
from ecg_algorithms import (
    build_segment,
    evaluate,
    nlms,
    pan_tompkins,
    snr_db,
    rmse,
    correlation_coefficient,
)
from ecg_board_emulator import emulate_result_stream


PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "outputs"


# ---------------------------------------------------------------------------
# 绘图函数
# ---------------------------------------------------------------------------


def plot_overview(
    clean, noisy, anc, board,
    ref_qrs, base_qrs, anc_qrs, board_qrs,
    output_dir: Path,
):
    """四面板波形总览图。"""
    t = np.arange(clean.size, dtype=np.float64) / ECG_FS
    view = slice(0, 5 * ECG_FS)

    fig, axes = plt.subplots(4, 1, figsize=(14, 11), sharex=True,
                             constrained_layout=True)

    # 1. 干净 vs 含噪
    axes[0].plot(t[view], clean[view], color="#0f766e", lw=0.8, label="Clean ECG")
    axes[0].plot(t[view], noisy[view], color="#b91c1c", lw=0.8, alpha=0.7,
                 label="Noisy primary")
    axes[0].legend(fontsize=8)
    axes[0].set_title("Clean vs Noisy ECG")
    axes[0].set_ylabel("mV")

    # 2. ANC 输出对比
    axes[1].plot(t[view], anc[view], color="#2563eb", lw=0.8,
                 label="Offline ANC output")
    axes[1].plot(t[view], board[view], color="#7c3aed", lw=0.8, alpha=0.7,
                 label="Board emulation output")
    axes[1].legend(fontsize=8)
    axes[1].set_title("ANC Outputs (offline vs board emulation)")
    axes[1].set_ylabel("mV")

    # 3. QRS on noisy
    axes[2].plot(t[view], noisy[view], color="#b91c1c", lw=0.7)
    ref = ref_qrs[(ref_qrs >= 0) & (ref_qrs < view.stop)]
    base = base_qrs[(base_qrs >= 0) & (base_qrs < view.stop)]
    axes[2].scatter(ref / ECG_FS, noisy[ref], color="#059669", s=20, zorder=3,
                    label="Reference QRS")
    axes[2].scatter(base / ECG_FS, noisy[base], color="#ea580c", s=20, zorder=3,
                    label="Noisy detection")
    axes[2].legend(fontsize=8)
    axes[2].set_title("QRS Detection on Noisy ECG (baseline)")
    axes[2].set_ylabel("mV")

    # 4. QRS on ANC
    axes[3].plot(t[view], anc[view], color="#2563eb", lw=0.7)
    ancv = anc_qrs[(anc_qrs >= 0) & (anc_qrs < view.stop)]
    boardv = board_qrs[(board_qrs >= 0) & (board_qrs < view.stop)]
    axes[3].scatter(ancv / ECG_FS, anc[ancv], color="#0f766e", s=20, zorder=3,
                    label="Offline ANC+QRS")
    axes[3].scatter(boardv / ECG_FS, anc[boardv], color="#dc2626", s=20, zorder=3,
                    label="Board emulation")
    axes[3].legend(fontsize=8)
    axes[3].set_title("QRS Detection on ANC-Enhanced ECG")
    axes[3].set_ylabel("mV")
    axes[3].set_xlabel("Time (s)")

    for ax in axes:
        ax.grid(alpha=0.25)

    fig.savefig(output_dir / "ecg_anc_overview.png", dpi=160)
    plt.close(fig)


def plot_spectrum(clean, noisy, anc, output_dir: Path):
    """频谱对比图。"""
    fig, ax = plt.subplots(figsize=(12, 4), constrained_layout=True)
    freqs = np.fft.rfftfreq(clean.size, d=1.0 / ECG_FS)

    ax.plot(freqs, 20 * np.log10(np.abs(np.fft.rfft(noisy)) + 1e-8),
            color="#991b1b", alpha=0.8, label="Noisy")
    ax.plot(freqs, 20 * np.log10(np.abs(np.fft.rfft(anc)) + 1e-8),
            color="#0f766e", alpha=0.8, label="ANC output")
    ax.plot(freqs, 20 * np.log10(np.abs(np.fft.rfft(clean)) + 1e-8),
            color="#2563eb", alpha=0.5, label="Clean (reference)")

    # 标注噪声频段
    ax.axvspan(8, 20, alpha=0.08, color="red", label="Noise band (8-20 Hz)")
    ax.axvline(50, color="orange", ls="--", lw=0.8, alpha=0.6, label="50 Hz powerline")

    ax.set_xlim(0, 80)
    ax.legend(fontsize=8)
    ax.grid(alpha=0.25)
    ax.set_xlabel("Frequency (Hz)")
    ax.set_ylabel("Magnitude (dB)")
    ax.set_title("Spectrum: Before vs After ANC")
    fig.savefig(output_dir / "ecg_anc_spectrum.png", dpi=160)
    plt.close(fig)


def plot_anc_convergence(anc_result, output_dir: Path):
    """ANC 收敛曲线（误差和权值范数）。"""
    fig, axes = plt.subplots(2, 1, figsize=(12, 6), constrained_layout=True)

    t = np.arange(anc_result.error_curve.size) / ECG_FS

    # 滑动平均误差
    window = min(360, anc_result.error_curve.size // 4)
    if window > 0:
        smoothed = np.convolve(anc_result.error_curve,
                               np.ones(window) / window, mode="same")
    else:
        smoothed = anc_result.error_curve

    axes[0].plot(t, smoothed, color="#dc2626", lw=0.8)
    axes[0].set_title("ANC Convergence: Squared Error (smoothed)")
    axes[0].set_ylabel("MSE")
    axes[0].set_xlabel("Time (s)")
    axes[0].grid(alpha=0.25)

    axes[1].plot(t, anc_result.weight_norm_curve, color="#2563eb", lw=0.8)
    axes[1].set_title("ANC Weight Vector Norm ||w||")
    axes[1].set_ylabel("||w||")
    axes[1].set_xlabel("Time (s)")
    axes[1].grid(alpha=0.25)

    fig.savefig(output_dir / "ecg_anc_convergence.png", dpi=160)
    plt.close(fig)


def plot_qrs_pipeline(qrs_result, signal_mv, output_dir: Path, prefix="anc"):
    """QRS 检测中间步骤可视化。"""
    view = slice(0, 5 * ECG_FS)
    t = np.arange(signal_mv.size, dtype=np.float64) / ECG_FS

    fig, axes = plt.subplots(5, 1, figsize=(14, 12), sharex=True,
                             constrained_layout=True)

    axes[0].plot(t[view], signal_mv[view], color="#1e3a5f", lw=0.7)
    axes[0].set_title("1. Input Signal")
    axes[0].set_ylabel("mV")

    axes[1].plot(t[view], qrs_result.bandpassed[view], color="#2563eb", lw=0.7)
    axes[1].set_title("2. Bandpass Filtered (5-15 Hz)")

    axes[2].plot(t[view], qrs_result.derivative[view], color="#7c3aed", lw=0.7)
    axes[2].set_title("3. Derivative")

    axes[3].plot(t[view], qrs_result.squared[view], color="#dc2626", lw=0.7)
    axes[3].set_title("4. Squared")

    axes[4].plot(t[view], qrs_result.integrated[view], color="#059669", lw=0.7)
    axes[4].axhline(qrs_result.threshold, color="#f97316", ls="--", lw=1,
                     label=f"Threshold = {qrs_result.threshold:.4f}")
    rp = qrs_result.r_peaks[(qrs_result.r_peaks >= 0) &
                             (qrs_result.r_peaks < view.stop)]
    if rp.size > 0:
        axes[4].scatter(rp / ECG_FS, qrs_result.integrated[rp],
                        color="#dc2626", s=25, zorder=3, label="Detected R-peak")
    axes[4].legend(fontsize=8)
    axes[4].set_title("5. Moving Window Integration + Peak Detection")
    axes[4].set_xlabel("Time (s)")

    for ax in axes:
        ax.grid(alpha=0.25)

    fig.savefig(output_dir / f"ecg_qrs_pipeline_{prefix}.png", dpi=160)
    plt.close(fig)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="ECG+ANC+QRS offline demo (v2)")
    p.add_argument("--record", default="100", help="MIT-BIH record name")
    p.add_argument("--duration", type=float, default=30.0, help="Duration (s)")
    p.add_argument("--mu", type=float, default=ANC_MU, help="NLMS step size")
    p.add_argument("--seed", type=int, default=7, help="Random seed")
    p.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    return p.parse_args()


def main() -> None:
    args = parse_args()
    od = args.output_dir
    od.mkdir(parents=True, exist_ok=True)

    print(f"[1/7] Loading MIT-BIH record {args.record} ({args.duration}s)...")
    segment = build_segment(args.record, args.duration, args.seed)
    clean = segment.clean_mv
    noisy = segment.noisy_primary_mv
    reference = segment.reference_noise_mv

    # --- Baseline: QRS on noisy ---
    print("[2/7] Baseline QRS detection (no ANC)...")
    baseline_result = pan_tompkins(noisy)
    baseline_eval = evaluate(segment.qrs_reference_samples, baseline_result.r_peaks)

    # --- Offline ANC + QRS ---
    print(f"[3/7] Offline ANC (mu={args.mu}, L={ANC_FILTER_LEN}) + QRS...")
    anc_result = nlms(noisy, reference, filter_len=ANC_FILTER_LEN, mu=args.mu)
    anc_signal = anc_result.enhanced
    anc_qrs_result = pan_tompkins(anc_signal)
    anc_eval = evaluate(segment.qrs_reference_samples, anc_qrs_result.r_peaks)

    # --- Export input stream ---
    print("[4/7] Exporting input stream for STM32...")
    input_meta = export_input_stream(noisy, reference, od)

    # --- Board emulation ---
    print("[5/7] Running board emulation...")
    result_stream = emulate_result_stream(
        (od / "input_stream.bin").read_bytes(),
        od,
        mu=args.mu,
        last_frame_valid=input_meta.last_frame_valid_samples,
    )
    board_signal, board_qrs, hr_values = parse_result_stream(
        result_stream, clean.size, input_meta.input_inverse_gain_unit_to_mv,
    )
    board_eval = evaluate(segment.qrs_reference_samples, board_qrs)

    # --- Metrics ---
    print("[6/7] Computing metrics...")
    metrics = {
        "record_name": segment.record_name,
        "sample_rate_hz": segment.fs,
        "duration_s": args.duration,
        "anc_mu": args.mu,
        "anc_filter_len": ANC_FILTER_LEN,
        "moving_window_samples": MWI_SAMPLES,
        "frame_len": FRAME_LEN,
        "cmsis_biquad_coeffs": CMSIS_BIQUAD_COEFFS.tolist(),
        "derivative_taps": DERIVATIVE_TAPS.tolist(),
        # SNR
        "snr_noisy_db": snr_db(clean, noisy),
        "snr_anc_db": snr_db(clean, anc_signal),
        "snr_board_db": snr_db(clean, board_signal),
        # RMSE
        "rmse_noisy": rmse(clean, noisy),
        "rmse_anc": rmse(clean, anc_signal),
        "rmse_board": rmse(clean, board_signal),
        # Correlation
        "corr_noisy": correlation_coefficient(clean, noisy),
        "corr_anc": correlation_coefficient(clean, anc_signal),
        "corr_board": correlation_coefficient(clean, board_signal),
        # Detection
        "baseline_detection": baseline_eval.__dict__,
        "anc_detection": anc_eval.__dict__,
        "board_detection": board_eval.__dict__,
        # Heart rate
        "baseline_mean_hr_bpm": baseline_result.mean_hr_bpm,
        "anc_mean_hr_bpm": anc_qrs_result.mean_hr_bpm,
        "board_last_hr_bpm": float(hr_values[-1]) if hr_values else 0.0,
        # Input meta
        "input_meta": input_meta.to_dict(),
    }
    (od / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    # Save npy
    np.save(od / "clean_ecg_mv.npy", clean)
    np.save(od / "noisy_ecg_mv.npy", noisy)
    np.save(od / "anc_ecg_mv.npy", anc_signal)
    np.save(od / "board_ecg_mv.npy", board_signal)
    np.save(od / "reference_qrs.npy", segment.qrs_reference_samples)
    np.save(od / "baseline_qrs.npy", baseline_result.r_peaks)
    np.save(od / "anc_qrs.npy", anc_qrs_result.r_peaks)
    np.save(od / "board_qrs.npy", board_qrs)

    # --- Plots ---
    print("[7/7] Generating plots...")
    plot_overview(
        clean, noisy, anc_signal, board_signal,
        segment.qrs_reference_samples, baseline_result.r_peaks,
        anc_qrs_result.r_peaks, board_qrs, od,
    )
    plot_spectrum(clean, noisy, anc_signal, od)
    plot_anc_convergence(anc_result, od)
    plot_qrs_pipeline(anc_qrs_result, anc_signal, od, prefix="anc")
    plot_qrs_pipeline(baseline_result, noisy, od, prefix="baseline")

    print("\n========== RESULTS ==========")
    print(json.dumps(metrics, indent=2))
    print(f"\nOutputs saved to: {od}")
    print("Done.")


if __name__ == "__main__":
    main()
