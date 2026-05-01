"""ECG + ANC + QRS 共享常量、Q15 工具、CRC 校验和协议打包/解包。

所有 Python 端和 C 端共享的数值常量在此统一定义，确保两端一致。
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import numpy as np

# ---------------------------------------------------------------------------
# 全局常量（与 STM32 端 ecg_anc_qrs_pipeline.h 保持一致）
# ---------------------------------------------------------------------------

ECG_FS: int = 360                     # 采样率 (Hz)，MIT-BIH 标准
FRAME_LEN: int = 64                   # 每帧样本数
ANC_FILTER_LEN: int = 32              # NLMS 自适应滤波器阶数
ANC_MU: float = 0.01                  # NLMS 步长因子（Python 与 C 端统一）
ANC_EPS: float = 1e-6                 # NLMS 正则化常数
MWI_SAMPLES: int = 54                 # 移动窗积分窗口长度 (~150 ms)
REFRACTORY_SAMPLES: int = int(0.2 * ECG_FS)   # QRS 不应期 (72 样本 = 200 ms)
WARMUP_SAMPLES: int = ECG_FS          # 检测器预热期 (360 样本 = 1 s)
RR_HISTORY_LEN: int = 8               # RR 间期历史缓冲区深度

# ---------------------------------------------------------------------------
# 协议常量
# ---------------------------------------------------------------------------

INPUT_SYNC_WORD: int = 0x55AA         # PC → STM32 数据帧同步字
RESULT_SYNC_WORD: int = 0xA55A        # STM32 → PC 结果帧同步字
HEADER_SIZE: int = 6                  # 帧头大小: sync(2) + frame_id(2) + payload_len(2)
CRC_SIZE: int = 2                     # CRC-16 校验码大小

# 输入帧 payload = FRAME_LEN × 2 通道 × 2 字节/样本 = 256 字节
INPUT_PAYLOAD_BYTES: int = FRAME_LEN * 2 * 2
# 输出帧 payload = beat_count(2) + hr(4) + valid(1) + denoised(128) + flags(64) = 199 字节
RESULT_PAYLOAD_BYTES: int = 2 + 4 + 1 + FRAME_LEN * 2 + FRAME_LEN

# ---------------------------------------------------------------------------
# 滤波器系数（与 C 端一致）
# ---------------------------------------------------------------------------

# 带通 IIR (SOS 格式，标准直接 II 型)，~5-15 Hz
BANDPASS_SOS = np.array(
    [
        [0.006765413257112544, 0.013530826514225089, 0.006765413257112544,
         1.0, -1.7919338331533654, 0.8412220576077553],
        [1.0, -2.0, 1.0,
         1.0, -1.9193726170801984, 0.9287446452057326],
    ],
    dtype=np.float64,
)

# CMSIS-DSP biquad 系数格式：[b0, b1, b2, -a1, -a2] (注意 a 系数取负)
CMSIS_BIQUAD_COEFFS = np.array(
    [
        0.006765413257112544,
        0.013530826514225089,
        0.006765413257112544,
        1.7919338331533654,      # -a1 (CMSIS 约定)
        -0.8412220576077553,     # -a2 (CMSIS 约定)
        1.0,
        -2.0,
        1.0,
        1.9193726170801984,      # -a1
        -0.9287446452057326,     # -a2
    ],
    dtype=np.float64,
)

# 微分器 FIR 系数: [-1, -2, 0, 2, 1] × (fs/8)
DERIVATIVE_TAPS = np.array([-1.0, -2.0, 0.0, 2.0, 1.0], dtype=np.float64) * (ECG_FS / 8.0)

# 移动窗积分 FIR 系数: 均匀窗
MWI_TAPS = np.ones(MWI_SAMPLES, dtype=np.float64) / MWI_SAMPLES

# MIT-BIH 中合法的 QRS 标注符号集合
QRS_SYMBOLS = {
    "N", "L", "R", "A", "a", "J", "S", "V", "r", "F",
    "e", "j", "n", "E", "/", "f", "Q", "?",
}

# ---------------------------------------------------------------------------
# 数据结构定义
# ---------------------------------------------------------------------------


@dataclass
class ECGSegment:
    """一段 ECG 数据（含噪声和参考标注）。"""
    record_name: str
    fs: int
    clean_mv: np.ndarray          # 干净 ECG (mV)
    noisy_primary_mv: np.ndarray  # 含噪主通道 (mV)
    reference_noise_mv: np.ndarray  # 参考噪声通道 (mV)
    qrs_reference_samples: np.ndarray  # 标注 QRS 位置（样本索引）


@dataclass
class QRSResult:
    """QRS 检测结果。"""
    bandpassed: np.ndarray
    derivative: np.ndarray
    squared: np.ndarray
    integrated: np.ndarray
    r_peaks: np.ndarray
    threshold: float
    mean_hr_bpm: float


@dataclass
class DetectionEvaluation:
    """QRS 检测评估指标。"""
    tp: int
    fp: int
    fn: int
    sensitivity: float
    ppv: float
    f1: float
    mean_abs_error_ms: float


@dataclass
class FrameResult:
    """板端/仿真单帧处理结果。"""
    frame_id: int
    denoised_norm: np.ndarray
    beat_flags: np.ndarray
    beat_count: int
    latest_hr_bpm: float
    valid_samples: int = FRAME_LEN


@dataclass
class InputMeta:
    """输入流元数据。"""
    sample_rate_hz: int
    frame_len: int
    frame_count: int
    sample_count: int
    last_frame_valid_samples: int
    input_gain_mv_to_unit: float
    input_inverse_gain_unit_to_mv: float

    def to_dict(self) -> dict:
        return {
            "sample_rate_hz": self.sample_rate_hz,
            "frame_len": self.frame_len,
            "frame_count": self.frame_count,
            "sample_count": self.sample_count,
            "last_frame_valid_samples": self.last_frame_valid_samples,
            "input_gain_mv_to_unit": self.input_gain_mv_to_unit,
            "input_inverse_gain_unit_to_mv": self.input_inverse_gain_unit_to_mv,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "InputMeta":
        return cls(
            sample_rate_hz=d["sample_rate_hz"],
            frame_len=d["frame_len"],
            frame_count=d["frame_count"],
            sample_count=d["sample_count"],
            last_frame_valid_samples=d.get("last_frame_valid_samples", FRAME_LEN),
            input_gain_mv_to_unit=d["input_gain_mv_to_unit"],
            input_inverse_gain_unit_to_mv=d["input_inverse_gain_unit_to_mv"],
        )


# ---------------------------------------------------------------------------
# Q15 定点数工具（统一使用 32768 缩放因子）
# ---------------------------------------------------------------------------


def float_to_q15(x: np.ndarray) -> np.ndarray:
    """浮点 [-1, 1] → Q15 定点整数。

    编码公式: round(clip(x, -1, 1) * 32768)，结果裁剪到 [-32768, 32767]
    与 C 端 FloatToQ15 一致。
    """
    scaled = np.round(np.clip(x, -1.0, 1.0) * 32768.0)
    return np.clip(scaled, -32768, 32767).astype(np.int16)


def q15_to_float(x: np.ndarray) -> np.ndarray:
    """Q15 定点整数 → 浮点。

    解码公式: x / 32768.0
    与 C 端 q15_to_float 一致。
    """
    return x.astype(np.float64) / 32768.0


def normalize_for_q15(
    primary: np.ndarray, reference: np.ndarray
) -> tuple[np.ndarray, np.ndarray, float]:
    """将信号归一化到 [-0.9, 0.9] 范围，留出 Q15 编码余量。

    Returns:
        (primary_norm, reference_norm, gain)
    """
    peak = max(float(np.max(np.abs(primary))),
               float(np.max(np.abs(reference))), 1e-12)
    gain = 0.9 / peak
    return (
        np.clip(primary * gain, -1.0, 1.0),
        np.clip(reference * gain, -1.0, 1.0),
        gain,
    )


# ---------------------------------------------------------------------------
# CRC-16-CCITT
# ---------------------------------------------------------------------------


def crc16_ccitt(data: bytes, poly: int = 0x1021, init: int = 0xFFFF) -> int:
    """CRC-16-CCITT 校验，与 C 端 Crc16Ccitt 完全一致。"""
    crc = init
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ poly) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


# ---------------------------------------------------------------------------
# 协议打包/解包
# ---------------------------------------------------------------------------


def pack_input_frame(
    frame_id: int,
    primary_q15: np.ndarray,
    reference_q15: np.ndarray,
) -> bytes:
    """打包一帧输入数据为二进制协议帧。

    帧格式: sync(2) + frame_id(2) + payload_len(2) + payload + crc(2)
    """
    # 交织: [pri_0, ref_0, pri_1, ref_1, ...]
    interleaved = np.empty(FRAME_LEN * 2, dtype=np.int16)
    interleaved[0::2] = primary_q15[:FRAME_LEN]
    interleaved[1::2] = reference_q15[:FRAME_LEN]
    payload_bytes = interleaved.astype("<i2").tobytes()
    header = struct.pack("<HHH", INPUT_SYNC_WORD, frame_id, len(payload_bytes))
    crc = crc16_ccitt(header + payload_bytes)
    return header + payload_bytes + struct.pack("<H", crc)


def unpack_input_frame(
    packet: bytes,
) -> Optional[tuple[int, np.ndarray, np.ndarray]]:
    """解包一帧输入数据。

    Returns:
        (frame_id, primary_q15, reference_q15) 或 None（解包失败）
    """
    if len(packet) < HEADER_SIZE + CRC_SIZE:
        return None
    sync, frame_id, payload_len = struct.unpack_from("<HHH", packet, 0)
    if sync != INPUT_SYNC_WORD:
        return None
    expected_len = HEADER_SIZE + payload_len + CRC_SIZE
    if len(packet) < expected_len:
        return None
    crc_recv = struct.unpack_from("<H", packet, HEADER_SIZE + payload_len)[0]
    crc_calc = crc16_ccitt(packet[:HEADER_SIZE + payload_len])
    if crc_recv != crc_calc:
        return None
    payload = np.frombuffer(
        packet[HEADER_SIZE:HEADER_SIZE + payload_len], dtype="<i2"
    ).astype(np.int16)
    return frame_id, payload[0::2].copy(), payload[1::2].copy()


def pack_result_frame(
    frame_id: int,
    beat_count: int,
    latest_hr_bpm: float,
    valid_samples: int,
    denoised_q15: np.ndarray,
    beat_flags: np.ndarray,
) -> bytes:
    """打包一帧结果数据为二进制协议帧。"""
    payload_bytes = (
        struct.pack("<Hf", beat_count, float(latest_hr_bpm))
        + struct.pack("<B", valid_samples)
        + denoised_q15[:FRAME_LEN].astype("<i2").tobytes()
        + beat_flags[:FRAME_LEN].astype(np.uint8).tobytes()
    )
    header = struct.pack("<HHH", RESULT_SYNC_WORD, frame_id, len(payload_bytes))
    crc = crc16_ccitt(header + payload_bytes)
    return header + payload_bytes + struct.pack("<H", crc)


def unpack_result_frame(
    packet: bytes,
) -> Optional[FrameResult]:
    """解包一帧结果数据。

    Returns:
        FrameResult 或 None（解包失败）
    """
    if len(packet) < HEADER_SIZE + CRC_SIZE:
        return None
    sync, frame_id, payload_len = struct.unpack_from("<HHH", packet, 0)
    if sync != RESULT_SYNC_WORD:
        return None
    expected_len = HEADER_SIZE + payload_len + CRC_SIZE
    if len(packet) < expected_len:
        return None
    crc_recv = struct.unpack_from("<H", packet, HEADER_SIZE + payload_len)[0]
    crc_calc = crc16_ccitt(packet[:HEADER_SIZE + payload_len])
    if crc_recv != crc_calc:
        return None
    payload = memoryview(packet)[HEADER_SIZE:HEADER_SIZE + payload_len]
    beat_count, hr = struct.unpack_from("<Hf", payload, 0)
    cursor = struct.calcsize("<Hf")
    valid_samples = struct.unpack_from("<B", payload, cursor)[0]
    cursor += 1
    denoised = np.frombuffer(
        payload[cursor:cursor + FRAME_LEN * 2], dtype="<i2"
    ).astype(np.int16)
    cursor += FRAME_LEN * 2
    flags = np.frombuffer(
        payload[cursor:cursor + FRAME_LEN], dtype=np.uint8
    ).copy()
    return FrameResult(
        frame_id=frame_id,
        denoised_norm=q15_to_float(denoised),
        beat_flags=flags,
        beat_count=beat_count,
        latest_hr_bpm=float(hr),
        valid_samples=valid_samples,
    )


# ---------------------------------------------------------------------------
# 输入流导出
# ---------------------------------------------------------------------------


def export_input_stream(
    primary_mv: np.ndarray,
    reference_mv: np.ndarray,
    output_dir: Path,
) -> InputMeta:
    """将 ECG 信号导出为 STM32 输入流文件。

    生成文件:
    - input_q15.bin: 交织的原始 Q15 数据
    - input_stream.bin: 带协议头的数据帧流
    - input_meta.json: 元数据

    Returns:
        InputMeta 元数据对象
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    # 归一化到 Q15 安全范围
    primary_norm, reference_norm, gain = normalize_for_q15(primary_mv, reference_mv)

    # 生成交织的 Q15 数据
    interleaved = np.empty(primary_norm.size * 2, dtype=np.int16)
    interleaved[0::2] = float_to_q15(primary_norm)
    interleaved[1::2] = float_to_q15(reference_norm)
    (output_dir / "input_q15.bin").write_bytes(interleaved.astype("<i2").tobytes())

    # 分帧打包
    total_samples = primary_mv.size
    frame_samples = FRAME_LEN * 2  # 交织后每帧的 int16 数量
    packets: list[bytes] = []
    last_valid = FRAME_LEN

    for frame_id, start in enumerate(range(0, interleaved.size, frame_samples)):
        chunk = interleaved[start:start + frame_samples]
        actual_pairs = chunk.size // 2  # 实际的样本对数

        if chunk.size < frame_samples:
            # 末帧需要零填充
            padded = np.zeros(frame_samples, dtype=np.int16)
            padded[:chunk.size] = chunk
            chunk = padded
            last_valid = actual_pairs

        pri = chunk[0::2]
        ref = chunk[1::2]
        packets.append(pack_input_frame(frame_id, pri, ref))

    stream_path = output_dir / "input_stream.bin"
    stream_path.write_bytes(b"".join(packets))

    meta = InputMeta(
        sample_rate_hz=ECG_FS,
        frame_len=FRAME_LEN,
        frame_count=len(packets),
        sample_count=total_samples,
        last_frame_valid_samples=last_valid,
        input_gain_mv_to_unit=gain,
        input_inverse_gain_unit_to_mv=1.0 / gain,
    )
    (output_dir / "input_meta.json").write_text(
        json.dumps(meta.to_dict(), indent=2), encoding="utf-8"
    )

    return meta


# ---------------------------------------------------------------------------
# 结果流解析
# ---------------------------------------------------------------------------


def parse_result_stream(
    result_stream: bytes,
    sample_count: int,
    inverse_gain: float,
) -> tuple[np.ndarray, np.ndarray, list[float]]:
    """解析板端/仿真器返回的结果流。

    Returns:
        (denoised_mv, beat_indices, hr_values)
    """
    denoised = np.zeros(sample_count, dtype=np.float64)
    beat_indices: list[int] = []
    hr_values: list[float] = []

    offset = 0
    while offset + HEADER_SIZE + CRC_SIZE <= len(result_stream):
        # 查找同步字
        sync = struct.unpack_from("<H", result_stream, offset)[0]
        if sync != RESULT_SYNC_WORD:
            offset += 1
            continue

        # 尝试解析帧头
        if offset + HEADER_SIZE > len(result_stream):
            break
        _, frame_id, payload_len = struct.unpack_from("<HHH", result_stream, offset)
        packet_len = HEADER_SIZE + payload_len + CRC_SIZE
        if offset + packet_len > len(result_stream):
            break

        packet = result_stream[offset:offset + packet_len]
        frame = unpack_result_frame(packet)
        if frame is None:
            offset += 1
            continue

        start = frame.frame_id * FRAME_LEN
        valid = min(frame.valid_samples, FRAME_LEN)
        stop = min(sample_count, start + valid)
        length = stop - start

        if length > 0:
            denoised[start:stop] = frame.denoised_norm[:length] * inverse_gain
            # 仅在有效样本范围内提取 beat 位置（修复末帧伪峰问题）
            local_flags = np.where(frame.beat_flags[:length] > 0)[0]
            beat_indices.extend((start + local_flags).tolist())

        hr_values.append(frame.latest_hr_bpm)
        offset += packet_len

    return denoised, np.array(beat_indices, dtype=np.int32), hr_values
