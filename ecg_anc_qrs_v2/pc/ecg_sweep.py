"""多记录 + NLMS mu 参数扫描实验。

针对 MIT-BIH 多条记录、多个 mu 值，运行离线 ANC + Pan-Tompkins QRS，
输出对比表 (CSV) 和扫描曲线图，验证算法在不同记录与不同步长下的稳健性。

用法:
    python ecg_sweep.py
    python ecg_sweep.py --records 100 101 103 105 --mu-sweep 0.005 0.01 0.02 0.05
    python ecg_sweep.py --records 100 --mu-sweep 0.001 0.005 0.01 0.02 0.05 0.1 0.3
"""

from __future__ import annotations

import argparse
import csv
import json
from dataclasses import asdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from ecg_common import ANC_FILTER_LEN, ANC_MU, ECG_FS
from ecg_algorithms import (
    build_segment,
    correlation_coefficient,
    evaluate,
    nlms,
    pan_tompkins,
    rmse,
    snr_db,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "outputs" / "sweep"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="ECG ANC mu / record sweep")
    p.add_argument("--records", nargs="+",
                    default=["100", "101", "103", "105"],
                    help="MIT-BIH 记录编号列表")
    p.add_argument("--mu-sweep", nargs="+", type=float,
                    default=[0.001, 0.005, 0.01, 0.02, 0.05, 0.1, 0.3],
                    help="NLMS 步长扫描值")
    p.add_argument("--duration", type=float, default=30.0)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return p.parse_args()


def run_one(record: str, duration: float, mu: float, seed: int) -> dict:
    """单次实验：load + 注噪 + ANC + QRS + 评估。"""
    segment = build_segment(record, duration, seed)
    clean = segment.clean_mv
    noisy = segment.noisy_primary_mv
    reference = segment.reference_noise_mv

    # baseline
    base_qrs = pan_tompkins(noisy)
    base_eval = evaluate(segment.qrs_reference_samples, base_qrs.r_peaks)

    # ANC + QRS
    anc_res = nlms(noisy, reference, filter_len=ANC_FILTER_LEN, mu=mu)
    anc_qrs = pan_tompkins(anc_res.enhanced)
    anc_eval = evaluate(segment.qrs_reference_samples, anc_qrs.r_peaks)

    # 收敛指标：取第二个 1/4 段 vs 最后 1/4 段平均误差能量比，越接近 1 越稳态
    n = anc_res.error_curve.size
    early = float(np.mean(anc_res.error_curve[n // 4: n // 2]))
    late = float(np.mean(anc_res.error_curve[3 * n // 4:]))
    converge_ratio = late / (early + 1e-12)

    return {
        "record": record,
        "mu": mu,
        "snr_noisy_db": snr_db(clean, noisy),
        "snr_anc_db": snr_db(clean, anc_res.enhanced),
        "rmse_noisy": rmse(clean, noisy),
        "rmse_anc": rmse(clean, anc_res.enhanced),
        "corr_anc": correlation_coefficient(clean, anc_res.enhanced),
        "baseline_f1": base_eval.f1,
        "anc_f1": anc_eval.f1,
        "anc_se": anc_eval.sensitivity,
        "anc_ppv": anc_eval.ppv,
        "anc_mae_ms": anc_eval.mean_abs_error_ms,
        "converge_ratio": converge_ratio,
        "final_weight_norm": float(anc_res.weight_norm_curve[-1]),
        "n_qrs_ref": int(segment.qrs_reference_samples.size),
    }


def write_csv(rows: list[dict], path: Path) -> None:
    if not rows:
        return
    fieldnames = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


def plot_mu_sweep(rows: list[dict], output_dir: Path) -> None:
    """对每条记录画 mu vs (SNR, F1, 收敛比) 三联图。"""
    records = sorted({r["record"] for r in rows})
    fig, axes = plt.subplots(1, 3, figsize=(16, 4.5), constrained_layout=True)

    cmap = plt.get_cmap("tab10")
    for k, rec in enumerate(records):
        sub = sorted([r for r in rows if r["record"] == rec], key=lambda x: x["mu"])
        mus = [r["mu"] for r in sub]
        color = cmap(k % 10)
        axes[0].plot(mus, [r["snr_anc_db"] for r in sub], "o-", color=color,
                      label=f"rec {rec}")
        axes[1].plot(mus, [r["anc_f1"] for r in sub], "o-", color=color,
                      label=f"rec {rec}")
        axes[2].plot(mus, [r["converge_ratio"] for r in sub], "o-", color=color,
                      label=f"rec {rec}")

    for ax, ylabel, title in zip(
        axes,
        ["SNR (dB)", "F1", "late / early MSE"],
        ["ANC SNR vs mu", "QRS F1 vs mu", "Convergence ratio (smaller = more stable)"],
    ):
        ax.set_xscale("log")
        ax.set_xlabel("mu")
        ax.set_ylabel(ylabel)
        ax.set_title(title)
        ax.grid(alpha=0.3)
        ax.legend(fontsize=8)

    fig.savefig(output_dir / "mu_sweep.png", dpi=160)
    plt.close(fig)


def plot_record_summary(rows: list[dict], default_mu: float, output_dir: Path) -> None:
    """对默认 mu，列出每条记录的 baseline F1 / ANC F1 / SNR 提升。"""
    sub = [r for r in rows if abs(r["mu"] - default_mu) < 1e-9]
    if not sub:
        return
    sub = sorted(sub, key=lambda x: x["record"])
    records = [r["record"] for r in sub]
    base_f1 = [r["baseline_f1"] for r in sub]
    anc_f1 = [r["anc_f1"] for r in sub]
    snr_gain = [r["snr_anc_db"] - r["snr_noisy_db"] for r in sub]

    x = np.arange(len(records))
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.5), constrained_layout=True)

    w = 0.38
    axes[0].bar(x - w / 2, base_f1, w, label="Baseline (noisy)", color="#b91c1c")
    axes[0].bar(x + w / 2, anc_f1, w, label="ANC + QRS", color="#0f766e")
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(records)
    axes[0].set_ylabel("F1")
    axes[0].set_title(f"QRS F1 across records (mu = {default_mu})")
    axes[0].legend(fontsize=8)
    axes[0].grid(alpha=0.3, axis="y")
    axes[0].set_ylim(0, 1.05)

    axes[1].bar(x, snr_gain, color="#2563eb")
    axes[1].set_xticks(x)
    axes[1].set_xticklabels(records)
    axes[1].set_ylabel("ΔSNR (dB)")
    axes[1].set_title("SNR gain after ANC")
    axes[1].grid(alpha=0.3, axis="y")

    fig.savefig(output_dir / "records_summary.png", dpi=160)
    plt.close(fig)


def main() -> None:
    args = parse_args()
    od = args.output_dir
    od.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    total = len(args.records) * len(args.mu_sweep)
    counter = 0

    print(f"[Sweep] records={args.records} mu={args.mu_sweep} duration={args.duration}s")
    for rec in args.records:
        for mu in args.mu_sweep:
            counter += 1
            print(f"  ({counter}/{total}) record={rec} mu={mu}")
            try:
                rows.append(run_one(rec, args.duration, mu, args.seed))
            except Exception as exc:
                print(f"    [skip] {rec}@mu={mu}: {exc}")

    write_csv(rows, od / "sweep_results.csv")
    (od / "sweep_results.json").write_text(
        json.dumps(rows, indent=2), encoding="utf-8"
    )

    plot_mu_sweep(rows, od)
    plot_record_summary(rows, ANC_MU, od)

    # 总结
    print("\n========== SWEEP SUMMARY ==========")
    print(f"Total runs: {len(rows)}")
    if rows:
        best = max(rows, key=lambda r: r["anc_f1"])
        worst = min(rows, key=lambda r: r["anc_f1"])
        print(f"Best  F1: rec={best['record']} mu={best['mu']} F1={best['anc_f1']:.4f}")
        print(f"Worst F1: rec={worst['record']} mu={worst['mu']} F1={worst['anc_f1']:.4f}")

        # 默认 mu 的平均
        default_rows = [r for r in rows if abs(r["mu"] - ANC_MU) < 1e-9]
        if default_rows:
            avg_f1 = np.mean([r["anc_f1"] for r in default_rows])
            avg_snr = np.mean([r["snr_anc_db"] - r["snr_noisy_db"]
                                for r in default_rows])
            print(f"At default mu={ANC_MU}: avg F1={avg_f1:.4f}, "
                  f"avg ΔSNR={avg_snr:.2f} dB across {len(default_rows)} records")
    print(f"Outputs: {od}")


if __name__ == "__main__":
    main()
