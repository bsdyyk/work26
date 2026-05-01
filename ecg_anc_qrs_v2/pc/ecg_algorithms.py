"""ECG 核心算法模块：NLMS 自适应噪声消除、Pan-Tompkins QRS 检测、信号质量评估。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import wfdb
from scipy import signal as sp_signal

from ecg_common import (
    ANC_EPS,
    ANC_FILTER_LEN,
    ANC_MU,
    BANDPASS_SOS,
    DERIVATIVE_TAPS,
    ECG_FS,
    MWI_SAMPLES,
    MWI_TAPS,
    QRS_SYMBOLS,
    DetectionEvaluation,
    ECGSegment,
    QRSResult,
)


# ---------------------------------------------------------------------------
# 数据加载
# ---------------------------------------------------------------------------


def load_segment(
    record_name: str = "100",
    duration_s: float = 30.0,
) -> tuple[np.ndarray, np.ndarray]:
    """从 MIT-BIH 数据库加载一段 ECG 记录。

    Args:
        record_name: MIT-BIH 记录编号
        duration_s: 加载时长 (秒)

    Returns:
        (clean_mv, qrs_indices)
    """
    sampto = int(duration_s * ECG_FS)
    record = wfdb.rdrecord(
        record_name, pn_dir="mitdb", sampfrom=0, sampto=sampto, channels=[0]
    )
    ann = wfdb.rdann(
        record_name, "atr", pn_dir="mitdb", sampfrom=0, sampto=sampto
    )
    clean = record.p_signal[:, 0].astype(np.float64)
    qrs = np.array(
        [s for s, sym in zip(ann.sample, ann.symbol) if sym in QRS_SYMBOLS],
        dtype=np.int32,
    )
    return clean, qrs


def generate_correlated_noise(
    clean_mv: np.ndarray,
    seed: int = 7,
    ref_band_hz: tuple[float, float] = (8.0, 20.0),
    noise_path: list[float] | None = None,
    powerline_amp_mv: float = 0.005,
    noise_scale: float = 0.70,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """生成与 ECG 信号相关的仿真噪声。

    噪声模型:
    1. 参考信号: 带通 (ref_band_hz) 滤波的白噪声
    2. 噪声路径: 参考信号经 FIR 滤波器 H(z) = noise_path[0] + noise_path[1]*z^{-1}
    3. 工频干扰: 50 Hz 正弦波
    4. primary = clean + noise_scale * (H(z) * ref) + powerline

    Args:
        clean_mv: 干净 ECG 信号
        seed: 随机种子
        ref_band_hz: 参考噪声带通范围
        noise_path: 噪声路径 FIR 系数，默认 [0.9, 0.15]
        powerline_amp_mv: 工频干扰幅度 (mV)
        noise_scale: 噪声缩放因子

    Returns:
        (noisy_primary, reference_noise, noise_meta)
    """
    if noise_path is None:
        noise_path = [0.9, 0.15]

    rng = np.random.default_rng(seed)
    t = np.arange(clean_mv.size, dtype=np.float64) / ECG_FS

    # 生成参考噪声：带通滤波的白噪声
    noise_sos = sp_signal.butter(3, list(ref_band_hz), btype="bandpass",
                                  fs=ECG_FS, output="sos")
    ref = sp_signal.sosfilt(noise_sos, rng.standard_normal(clean_mv.size))
    ref /= np.max(np.abs(ref)) + 1e-12

    # 噪声路径: ref → correlated noise
    # H(z) = noise_path[0] + noise_path[1] * z^{-1} + ...
    correlated = sp_signal.lfilter(np.array(noise_path, dtype=np.float64),
                                    [1.0], ref)

    # 工频干扰
    powerline = powerline_amp_mv * np.sin(2.0 * np.pi * 50.0 * t)

    # 合成含噪主通道
    primary_noise = noise_scale * correlated + powerline
    noisy = clean_mv + primary_noise

    meta = {
        "reference_band_hz": list(ref_band_hz),
        "powerline_amp_mv": powerline_amp_mv,
        "noise_path": noise_path,
        "noise_scale": noise_scale,
        "noise_path_z_transform": " + ".join(
            f"{c:.4f}*z^{{-{i}}}" for i, c in enumerate(noise_path)
        ),
    }
    return noisy, ref * noise_scale, meta


def build_segment(
    record_name: str = "100",
    duration_s: float = 30.0,
    seed: int = 7,
    **noise_kwargs,
) -> ECGSegment:
    """构建完整的 ECG 数据段（含噪声）。"""
    clean_mv, qrs = load_segment(record_name, duration_s)
    noisy, reference, _ = generate_correlated_noise(clean_mv, seed=seed, **noise_kwargs)
    return ECGSegment(
        record_name=record_name,
        fs=ECG_FS,
        clean_mv=clean_mv,
        noisy_primary_mv=noisy,
        reference_noise_mv=reference,
        qrs_reference_samples=qrs,
    )


# ---------------------------------------------------------------------------
# NLMS 自适应噪声消除
# ---------------------------------------------------------------------------


@dataclass
class ANCResult:
    """ANC 处理结果，包含收敛信息。"""
    enhanced: np.ndarray         # 降噪后信号
    estimated_noise: np.ndarray  # 估计的噪声
    final_weights: np.ndarray    # 最终权值
    error_curve: np.ndarray      # 逐样本误差（用于收敛分析）
    weight_norm_curve: np.ndarray  # 权值范数曲线


def nlms(
    primary: np.ndarray,
    reference: np.ndarray,
    filter_len: int = ANC_FILTER_LEN,
    mu: float = ANC_MU,
    eps: float = ANC_EPS,
) -> ANCResult:
    """NLMS 自适应噪声消除（离线版）。

    d[n] = s[n] + v_p[n]   (主通道 = ECG + 主路噪声)
    x[n] = v_r[n]           (参考 = 参考噪声)
    y[n] = w^T[n] * x_buf   (噪声估计)
    e[n] = d[n] - y[n]      (误差 = 降噪后信号)
    w[n+1] = w[n] + mu/(eps + ||x||^2) * e[n] * x_buf

    Args:
        primary: 主通道信号 d[n]
        reference: 参考信号 x[n]
        filter_len: 自适应滤波器阶数
        mu: 步长因子
        eps: 正则化常数

    Returns:
        ANCResult 包含降噪信号和收敛信息
    """
    n = primary.size
    weights = np.zeros(filter_len, dtype=np.float64)
    buf = np.zeros(filter_len, dtype=np.float64)
    enhanced = np.zeros(n, dtype=np.float64)
    estimated_noise = np.zeros(n, dtype=np.float64)
    error_curve = np.zeros(n, dtype=np.float64)
    weight_norms = np.zeros(n, dtype=np.float64)

    for i in range(n):
        # 移位参考缓冲区
        buf[1:] = buf[:-1]
        buf[0] = reference[i]

        # 滤波
        y = float(np.dot(weights, buf))

        # 误差
        e = primary[i] - y

        # 权值更新
        norm_sq = float(np.dot(buf, buf))
        weights += (mu / (eps + norm_sq)) * e * buf

        estimated_noise[i] = y
        enhanced[i] = e
        error_curve[i] = e * e
        weight_norms[i] = float(np.sqrt(np.dot(weights, weights)))

    return ANCResult(
        enhanced=enhanced,
        estimated_noise=estimated_noise,
        final_weights=weights.copy(),
        error_curve=error_curve,
        weight_norm_curve=weight_norms,
    )


# ---------------------------------------------------------------------------
# Pan-Tompkins QRS 检测
# ---------------------------------------------------------------------------


def pan_tompkins(signal_mv: np.ndarray) -> QRSResult:
    """Pan-Tompkins QRS 检测算法（离线版）。

    处理流程:
    1. 带通滤波 (5-15 Hz)
    2. 微分
    3. 平方
    4. 移动窗积分
    5. 峰值检测 + 自适应阈值

    Args:
        signal_mv: 输入 ECG 信号 (mV)

    Returns:
        QRSResult 包含中间信号和检测结果
    """
    # 1. 带通滤波
    bandpassed = sp_signal.sosfilt(BANDPASS_SOS, signal_mv)

    # 2. 微分
    derivative = sp_signal.lfilter(DERIVATIVE_TAPS, [1.0], bandpassed)

    # 3. 平方
    squared = derivative ** 2

    # 4. 移动窗积分
    integrated = sp_signal.lfilter(MWI_TAPS, [1.0], squared)

    # 5. 峰值检测
    threshold = float(np.mean(integrated) + 0.45 * np.std(integrated))
    peaks, _ = sp_signal.find_peaks(
        integrated, distance=int(0.2 * ECG_FS), height=threshold
    )

    # 在原始带通信号中搜索 R 峰精确位置
    search_window = int(0.08 * ECG_FS)
    r_peaks = []
    for p in peaks:
        lo = max(0, p - search_window)
        hi = min(signal_mv.size, p + 1)
        r_peaks.append(lo + int(np.argmax(np.abs(bandpassed[lo:hi]))))
    r_peaks = np.array(r_peaks, dtype=np.int32)

    # 计算平均心率
    if r_peaks.size >= 2:
        mean_hr = float(np.mean(60.0 * ECG_FS / np.diff(r_peaks)))
    else:
        mean_hr = 0.0

    return QRSResult(
        bandpassed=bandpassed,
        derivative=derivative,
        squared=squared,
        integrated=integrated,
        r_peaks=r_peaks,
        threshold=threshold,
        mean_hr_bpm=mean_hr,
    )


# ---------------------------------------------------------------------------
# 检测评估
# ---------------------------------------------------------------------------


def evaluate(
    reference: np.ndarray,
    detected: np.ndarray,
    tolerance_ms: float = 150.0,
) -> DetectionEvaluation:
    """评估 QRS 检测性能。

    使用贪心匹配策略，在 tolerance_ms 容差内匹配检测峰与参考标注。

    Args:
        reference: 参考 QRS 位置（样本索引）
        detected: 检测到的 QRS 位置（样本索引）
        tolerance_ms: 匹配容差 (ms)

    Returns:
        DetectionEvaluation 评估指标
    """
    tol = int(tolerance_ms / 1000.0 * ECG_FS)
    used = np.zeros(reference.size, dtype=bool)
    matched_errors: list[int] = []
    tp = 0

    for peak in detected:
        candidates = np.where((np.abs(reference - peak) <= tol) & (~used))[0]
        if candidates.size == 0:
            continue
        best = int(candidates[np.argmin(np.abs(reference[candidates] - peak))])
        used[best] = True
        tp += 1
        matched_errors.append(abs(int(reference[best]) - int(peak)))

    fp = int(detected.size - tp)
    fn = int(reference.size - tp)
    se = tp / (tp + fn) if (tp + fn) else 0.0
    ppv = tp / (tp + fp) if (tp + fp) else 0.0
    f1 = 2 * se * ppv / (se + ppv) if (se + ppv) else 0.0
    mae_ms = float(np.mean(matched_errors) * 1000.0 / ECG_FS) if matched_errors else 0.0

    return DetectionEvaluation(
        tp=tp, fp=fp, fn=fn,
        sensitivity=float(se), ppv=float(ppv), f1=float(f1),
        mean_abs_error_ms=mae_ms,
    )


# ---------------------------------------------------------------------------
# 信号质量指标
# ---------------------------------------------------------------------------


def snr_db(reference: np.ndarray, estimate: np.ndarray) -> float:
    """计算信噪比 (dB)。

    SNR = 10 * log10( sum(reference^2) / sum((estimate - reference)^2) )

    注意: 当 reference 与 estimate 使用不同的 ANC 参数或经过量化时，
    SNR 不可直接跨条件比较——请参阅报告中的说明。
    """
    noise = estimate - reference
    return float(10.0 * np.log10(np.sum(reference ** 2) / (np.sum(noise ** 2) + 1e-12)))


def rmse(reference: np.ndarray, estimate: np.ndarray) -> float:
    """均方根误差。"""
    return float(np.sqrt(np.mean((reference - estimate) ** 2)))


def correlation_coefficient(reference: np.ndarray, estimate: np.ndarray) -> float:
    """Pearson 相关系数。"""
    return float(np.corrcoef(reference, estimate)[0, 1])
