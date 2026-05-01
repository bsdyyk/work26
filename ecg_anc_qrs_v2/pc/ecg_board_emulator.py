"""板端流式仿真器：模拟 STM32F407 上的 DSP 流水线行为。

提供与 C 端 ecg_anc_qrs_pipeline 逻辑一致的 Python 实现，
用于在无硬件条件下验证算法正确性。
"""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
from scipy import signal as sp_signal

from ecg_common import (
    ANC_EPS,
    ANC_FILTER_LEN,
    ANC_MU,
    BANDPASS_SOS,
    CRC_SIZE,
    DERIVATIVE_TAPS,
    ECG_FS,
    FRAME_LEN,
    HEADER_SIZE,
    INPUT_SYNC_WORD,
    MWI_SAMPLES,
    MWI_TAPS,
    REFRACTORY_SAMPLES,
    RR_HISTORY_LEN,
    WARMUP_SAMPLES,
    FrameResult,
    crc16_ccitt,
    float_to_q15,
    pack_result_frame,
    q15_to_float,
    unpack_input_frame,
)


# ---------------------------------------------------------------------------
# 流式 ANC（帧处理模式，与 C 端逐样本一致）
# ---------------------------------------------------------------------------


class StreamingANC:
    """流式 NLMS 自适应噪声消除器。

    与 C 端 anc_process() 完全一致，逐样本更新权值。
    """

    def __init__(
        self,
        filter_len: int = ANC_FILTER_LEN,
        mu: float = ANC_MU,
        eps: float = ANC_EPS,
    ):
        self.filter_len = filter_len
        self.mu = mu
        self.eps = eps
        self.weights = np.zeros(filter_len, dtype=np.float64)
        self.buf = np.zeros(filter_len, dtype=np.float64)

    def process(self, primary: np.ndarray, reference: np.ndarray) -> np.ndarray:
        """处理一帧数据，返回降噪信号。"""
        enhanced = np.zeros_like(primary)
        for i in range(primary.size):
            # 移位参考缓冲区（与 C 端一致：从后向前）
            self.buf[1:] = self.buf[:-1]
            self.buf[0] = reference[i]

            # 滤波
            y = float(np.dot(self.weights, self.buf))

            # 误差
            e = primary[i] - y

            # 权值更新
            norm_sq = float(np.dot(self.buf, self.buf))
            self.weights += (self.mu / (self.eps + norm_sq)) * e * self.buf

            enhanced[i] = e
        return enhanced


# ---------------------------------------------------------------------------
# 流式 Pan-Tompkins QRS 检测器（帧处理模式，与 C 端逐样本一致）
# ---------------------------------------------------------------------------


class StreamingPanTompkins:
    """流式 Pan-Tompkins QRS 检测器。

    与 C 端 update_detector() 完全一致，包含：
    - 带通滤波（SOS IIR）
    - 微分（FIR）
    - 平方
    - 移动窗积分（FIR）
    - 逐样本峰值检测 + 自适应阈值
    """

    def __init__(self):
        # 滤波器状态
        self.bandpass_zi = sp_signal.sosfilt_zi(BANDPASS_SOS) * 0.0
        self.deriv_zi = np.zeros(DERIVATIVE_TAPS.size - 1, dtype=np.float64)
        self.mwi_zi = np.zeros(MWI_TAPS.size - 1, dtype=np.float64)

        # 检测器状态
        self.sample_index = 0
        self.prev2 = 0.0
        self.prev1 = 0.0
        self.last_peak = -1000000
        self.signal_level = 0.0
        self.noise_level = 0.0
        self.threshold = 0.0
        self.warmup = WARMUP_SAMPLES
        self.refractory = REFRACTORY_SAMPLES
        self.rr: list[int] = []
        self.latest_hr = 0.0

    def process(self, frame: np.ndarray) -> tuple[np.ndarray, int, float]:
        """处理一帧，返回 (beat_flags, beat_count, latest_hr_bpm)。"""
        # 信号处理链
        bandpassed, self.bandpass_zi = sp_signal.sosfilt(
            BANDPASS_SOS, frame, zi=self.bandpass_zi
        )
        derivative, self.deriv_zi = sp_signal.lfilter(
            DERIVATIVE_TAPS, [1.0], bandpassed, zi=self.deriv_zi
        )
        squared = derivative ** 2
        integrated, self.mwi_zi = sp_signal.lfilter(
            MWI_TAPS, [1.0], squared, zi=self.mwi_zi
        )

        # 逐样本峰值检测
        beat_flags = np.zeros(frame.size, dtype=np.uint8)
        frame_start = self.sample_index

        for local_idx, value in enumerate(integrated):
            idx = self.sample_index + local_idx

            if idx < 2:
                self.prev2, self.prev1 = self.prev1, float(value)
                continue

            candidate_idx = idx - 1
            candidate_val = self.prev1
            is_peak = self.prev1 > self.prev2 and self.prev1 >= value

            if idx < self.warmup:
                # 预热阶段：仅更新噪声水平
                if is_peak:
                    self.noise_level = 0.125 * candidate_val + 0.875 * self.noise_level
                if idx == self.warmup - 1:
                    self.signal_level = 0.35 * candidate_val
                    self.threshold = (
                        self.noise_level
                        + 0.25 * (self.signal_level - self.noise_level)
                    )
            elif is_peak:
                if (
                    candidate_val > self.threshold
                    and (candidate_idx - self.last_peak) > self.refractory
                ):
                    # 检测到 QRS
                    flag_idx = candidate_idx - frame_start
                    if 0 <= flag_idx < frame.size:
                        beat_flags[flag_idx] = 1
                    self.signal_level = (
                        0.125 * candidate_val + 0.875 * self.signal_level
                    )
                    if self.last_peak > 0:
                        rr = candidate_idx - self.last_peak
                        self.rr.append(rr)
                        self.rr = self.rr[-RR_HISTORY_LEN:]
                        self.latest_hr = 60.0 * ECG_FS / float(np.mean(self.rr))
                    self.last_peak = candidate_idx
                else:
                    self.noise_level = (
                        0.125 * candidate_val + 0.875 * self.noise_level
                    )
                self.threshold = (
                    self.noise_level
                    + 0.25 * (self.signal_level - self.noise_level)
                )

            self.prev2, self.prev1 = self.prev1, float(value)

        self.sample_index += frame.size
        return beat_flags, int(beat_flags.sum()), float(self.latest_hr)


# ---------------------------------------------------------------------------
# 板端完整仿真器
# ---------------------------------------------------------------------------


class StreamingBoardEmulator:
    """模拟 STM32 板端完整 DSP 流水线。

    处理流程：Q15→float → ANC → 带通 → 微分 → 平方 → MWI → 峰值检测
    """

    def __init__(self, mu: float = ANC_MU):
        self.anc = StreamingANC(mu=mu)
        self.qrs = StreamingPanTompkins()

    def process_frame(
        self,
        frame_id: int,
        primary_q15: np.ndarray,
        reference_q15: np.ndarray,
        valid_samples: int = FRAME_LEN,
    ) -> FrameResult:
        """处理一帧 Q15 数据。"""
        primary = q15_to_float(primary_q15)
        reference = q15_to_float(reference_q15)
        denoised = self.anc.process(primary, reference)
        beat_flags, beat_count, hr = self.qrs.process(denoised)
        return FrameResult(
            frame_id=frame_id,
            denoised_norm=denoised,
            beat_flags=beat_flags,
            beat_count=beat_count,
            latest_hr_bpm=hr,
            valid_samples=valid_samples,
        )


# ---------------------------------------------------------------------------
# 输入流仿真
# ---------------------------------------------------------------------------


def emulate_result_stream(
    input_stream: bytes,
    output_dir: Path,
    mu: float = ANC_MU,
    last_frame_valid: int = FRAME_LEN,
) -> bytes:
    """用 Python 仿真器处理输入流，生成结果流。

    Args:
        input_stream: 二进制输入帧流
        output_dir: 输出目录
        mu: ANC 步长（与 C 端统一）
        last_frame_valid: 最后一帧的有效样本数

    Returns:
        二进制结果帧流
    """
    emulator = StreamingBoardEmulator(mu=mu)
    packets: list[bytes] = []
    offset = 0
    frame_count = 0

    # 先统计总帧数以确定末帧
    total_frames = 0
    scan = 0
    while scan + HEADER_SIZE + CRC_SIZE <= len(input_stream):
        sync = struct.unpack_from("<H", input_stream, scan)[0]
        if sync != INPUT_SYNC_WORD:
            scan += 1
            continue
        _, _, plen = struct.unpack_from("<HHH", input_stream, scan)
        pkt_len = HEADER_SIZE + plen + CRC_SIZE
        if scan + pkt_len > len(input_stream):
            break
        total_frames += 1
        scan += pkt_len

    # 处理每一帧
    while offset + HEADER_SIZE + CRC_SIZE <= len(input_stream):
        sync = struct.unpack_from("<H", input_stream, offset)[0]
        if sync != INPUT_SYNC_WORD:
            offset += 1
            continue

        _, frame_id, payload_len = struct.unpack_from("<HHH", input_stream, offset)
        packet_len = HEADER_SIZE + payload_len + CRC_SIZE
        if offset + packet_len > len(input_stream):
            break

        packet = input_stream[offset:offset + packet_len]
        parsed = unpack_input_frame(packet)
        if parsed is None:
            offset += 1
            continue

        fid, primary_q15, reference_q15 = parsed
        frame_count += 1

        # 末帧使用实际有效样本数
        valid = last_frame_valid if frame_count == total_frames else FRAME_LEN

        result = emulator.process_frame(fid, primary_q15, reference_q15, valid)
        denoised_q15 = float_to_q15(result.denoised_norm)
        packets.append(pack_result_frame(
            fid, result.beat_count, result.latest_hr_bpm,
            valid, denoised_q15, result.beat_flags,
        ))
        offset += packet_len

    stream = b"".join(packets)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "board_result_stream.bin").write_bytes(stream)
    return stream
