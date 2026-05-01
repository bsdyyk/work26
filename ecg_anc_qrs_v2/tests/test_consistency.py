"""Python↔C 一致性 / 协议正确性单测。

覆盖:
- CRC-16-CCITT 已知向量
- Q15 编解码往返误差
- 协议帧打包/解包双向一致
- 流式 ANC vs 离线 ANC 在帧边界对齐误差
- 末帧 valid_samples 正确传递
"""
from __future__ import annotations

import numpy as np
import pytest

from ecg_common import (
    ANC_FILTER_LEN,
    ANC_MU,
    FRAME_LEN,
    crc16_ccitt,
    float_to_q15,
    pack_input_frame,
    pack_result_frame,
    q15_to_float,
    unpack_input_frame,
    unpack_result_frame,
)
from ecg_algorithms import nlms
from ecg_board_emulator import StreamingANC


# ---------------------------------------------------------------------------
# CRC-16-CCITT
# ---------------------------------------------------------------------------


class TestCRC:
    def test_known_vector_123456789(self):
        # CRC-16-CCITT-FALSE: poly=0x1021, init=0xFFFF, no reflect, xorout=0
        assert crc16_ccitt(b"123456789") == 0x29B1

    def test_empty(self):
        assert crc16_ccitt(b"") == 0xFFFF

    def test_deterministic(self):
        # 同样输入应得同样 CRC
        assert crc16_ccitt(b"hello") == crc16_ccitt(b"hello")
        # 不同输入应（极大概率）不同
        assert crc16_ccitt(b"hello") != crc16_ccitt(b"world")


# ---------------------------------------------------------------------------
# Q15 编解码
# ---------------------------------------------------------------------------


class TestQ15:
    def test_roundtrip_random(self):
        rng = np.random.default_rng(0)
        x = rng.uniform(-0.95, 0.95, size=10000)
        q = float_to_q15(x)
        y = q15_to_float(q)
        # 1 LSB = 1/32768 ≈ 3.05e-5
        assert np.max(np.abs(x - y)) < 1.0 / 32768.0 + 1e-9

    def test_clip_above_one(self):
        q = float_to_q15(np.array([2.0, 1.0, 0.999]))
        assert q[0] == 32767  # clip(2.0)*32768 = 32768 → clipped to 32767
        assert q[1] == 32767
        assert q[2] == int(round(0.999 * 32768))

    def test_clip_below_minus_one(self):
        q = float_to_q15(np.array([-2.0, -1.0]))
        assert q[0] == -32768
        assert q[1] == -32768

    def test_zero(self):
        q = float_to_q15(np.array([0.0]))
        assert q[0] == 0
        assert q15_to_float(q)[0] == 0.0

    def test_dtype(self):
        q = float_to_q15(np.zeros(8))
        assert q.dtype == np.int16


# ---------------------------------------------------------------------------
# 协议帧双向一致
# ---------------------------------------------------------------------------


class TestProtocol:
    def test_input_frame_roundtrip(self):
        rng = np.random.default_rng(1)
        pri = rng.integers(-30000, 30000, size=FRAME_LEN, dtype=np.int16)
        ref = rng.integers(-30000, 30000, size=FRAME_LEN, dtype=np.int16)
        pkt = pack_input_frame(42, pri, ref)
        out = unpack_input_frame(pkt)
        assert out is not None
        fid, pri2, ref2 = out
        assert fid == 42
        np.testing.assert_array_equal(pri, pri2)
        np.testing.assert_array_equal(ref, ref2)

    def test_input_frame_corrupt_crc(self):
        pkt = pack_input_frame(0,
                                np.zeros(FRAME_LEN, dtype=np.int16),
                                np.zeros(FRAME_LEN, dtype=np.int16))
        # 翻转最后一字节（CRC 高字节）
        bad = bytearray(pkt)
        bad[-1] ^= 0xFF
        assert unpack_input_frame(bytes(bad)) is None

    def test_input_frame_bad_sync(self):
        pkt = pack_input_frame(0,
                                np.zeros(FRAME_LEN, dtype=np.int16),
                                np.zeros(FRAME_LEN, dtype=np.int16))
        bad = bytearray(pkt)
        bad[0] = 0x00
        assert unpack_input_frame(bytes(bad)) is None

    def test_result_frame_roundtrip(self):
        rng = np.random.default_rng(2)
        denoised = rng.integers(-30000, 30000, size=FRAME_LEN, dtype=np.int16)
        flags = np.zeros(FRAME_LEN, dtype=np.uint8)
        flags[3] = 1
        flags[40] = 1
        pkt = pack_result_frame(7, beat_count=2, latest_hr_bpm=72.5,
                                 valid_samples=FRAME_LEN,
                                 denoised_q15=denoised, beat_flags=flags)
        fr = unpack_result_frame(pkt)
        assert fr is not None
        assert fr.frame_id == 7
        assert fr.beat_count == 2
        assert abs(fr.latest_hr_bpm - 72.5) < 1e-3
        assert fr.valid_samples == FRAME_LEN
        np.testing.assert_array_equal(fr.beat_flags, flags)
        # denoised 经过 Q15 解码，对比 q15_to_float(原值)
        np.testing.assert_allclose(fr.denoised_norm, q15_to_float(denoised),
                                    atol=1e-6)

    def test_result_frame_partial_valid(self):
        denoised = np.zeros(FRAME_LEN, dtype=np.int16)
        flags = np.zeros(FRAME_LEN, dtype=np.uint8)
        pkt = pack_result_frame(99, 0, 0.0, valid_samples=16,
                                 denoised_q15=denoised, beat_flags=flags)
        fr = unpack_result_frame(pkt)
        assert fr is not None
        assert fr.valid_samples == 16


# ---------------------------------------------------------------------------
# 流式 vs 离线 ANC 对齐
# ---------------------------------------------------------------------------


class TestANCConsistency:
    def test_streaming_matches_offline(self):
        """流式 NLMS（按 64 样本帧处理）应与离线 NLMS 完全一致。"""
        rng = np.random.default_rng(7)
        n_frames = 20
        n = n_frames * FRAME_LEN
        primary = rng.standard_normal(n) * 0.3
        reference = rng.standard_normal(n) * 0.3

        # 离线
        offline = nlms(primary, reference,
                        filter_len=ANC_FILTER_LEN, mu=ANC_MU)

        # 流式
        streaming = StreamingANC(filter_len=ANC_FILTER_LEN, mu=ANC_MU)
        out = np.zeros(n)
        for f in range(n_frames):
            s = f * FRAME_LEN
            e = s + FRAME_LEN
            out[s:e] = streaming.process(primary[s:e], reference[s:e])

        # 完全一致（双精度算术，逐样本逻辑相同）
        np.testing.assert_allclose(out, offline.enhanced, atol=1e-10)

    def test_anc_reduces_correlated_noise(self):
        """ANC 应对相关噪声有显著抑制。"""
        rng = np.random.default_rng(3)
        n = FRAME_LEN * 200  # 12800 样本，足够 mu=0.01 收敛
        signal_clean = np.sin(2 * np.pi * 1.0 * np.arange(n) / 360.0)
        ref = rng.standard_normal(n) * 0.5
        from scipy.signal import lfilter
        path = lfilter([0.9, 0.15], [1.0], ref)
        primary = signal_clean + path

        res = nlms(primary, ref, filter_len=ANC_FILTER_LEN, mu=ANC_MU)
        early = np.mean(res.error_curve[:n // 8])
        late = np.mean(res.error_curve[7 * n // 8:])
        assert late < early * 0.8, f"ANC did not converge: early={early}, late={late}"


# ---------------------------------------------------------------------------
# 末帧 valid_samples
# ---------------------------------------------------------------------------


class TestEndOfStream:
    def test_export_input_meta_last_valid(self, tmp_path):
        from ecg_common import export_input_stream
        # 总样本数不是 64 的整数倍：100 → 1 整帧 + 36 样本
        rng = np.random.default_rng(0)
        pri = rng.standard_normal(100) * 0.1
        ref = rng.standard_normal(100) * 0.1
        meta = export_input_stream(pri, ref, tmp_path)
        # 100 / 64 = 1 满帧 + 36 → frame_count=2, last_valid=36
        assert meta.frame_count == 2
        assert meta.last_frame_valid_samples == 36

    def test_export_input_meta_exact_multiple(self, tmp_path):
        from ecg_common import export_input_stream
        rng = np.random.default_rng(0)
        pri = rng.standard_normal(FRAME_LEN * 3) * 0.1
        ref = rng.standard_normal(FRAME_LEN * 3) * 0.1
        meta = export_input_stream(pri, ref, tmp_path)
        assert meta.frame_count == 3
        assert meta.last_frame_valid_samples == FRAME_LEN
