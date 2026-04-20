from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np
import wfdb
from scipy import signal


ECG_FS = 360
FRAME_LEN = 64
ANC_FILTER_LEN = 32
MWI_SAMPLES = 54
INPUT_SYNC_WORD = 0x55AA
RESULT_SYNC_WORD = 0xA55A
INPUT_HEADER_SIZE = 6
RESULT_HEADER_SIZE = 6
CRC_SIZE = 2

BANDPASS_SOS = np.array(
    [
        [0.006765413257112544, 0.013530826514225089, 0.006765413257112544, 1.0, -1.7919338331533654, 0.8412220576077553],
        [1.0, -2.0, 1.0, 1.0, -1.9193726170801984, 0.9287446452057326],
    ],
    dtype=np.float64,
)
CMSIS_BIQUAD_COEFFS = np.array(
    [
        0.006765413257112544,
        0.013530826514225089,
        0.006765413257112544,
        1.7919338331533654,
        -0.8412220576077553,
        1.0,
        -2.0,
        1.0,
        1.9193726170801984,
        -0.9287446452057326,
    ],
    dtype=np.float64,
)
DERIVATIVE_TAPS = np.array([-1.0, -2.0, 0.0, 2.0, 1.0], dtype=np.float64) * (ECG_FS / 8.0)
MWI_TAPS = np.ones(MWI_SAMPLES, dtype=np.float64) / MWI_SAMPLES
QRS_SYMBOLS = {
    "N", "L", "R", "A", "a", "J", "S", "V", "r", "F", "e", "j", "n", "E", "/", "f", "Q", "?"
}


@dataclass
class ECGAncSegment:
    record_name: str
    fs: int
    clean_mv: np.ndarray
    noisy_primary_mv: np.ndarray
    reference_noise_mv: np.ndarray
    qrs_reference_samples: np.ndarray


@dataclass
class QRSResult:
    bandpassed: np.ndarray
    integrated: np.ndarray
    r_peaks: np.ndarray
    threshold: float
    mean_hr_bpm: float


@dataclass
class DetectionEvaluation:
    tp: int
    fp: int
    fn: int
    sensitivity: float
    ppv: float
    f1: float
    mean_abs_error_ms: float


@dataclass
class FrameResult:
    frame_id: int
    denoised_norm: np.ndarray
    beat_flags: np.ndarray
    beat_count: int
    latest_hr_bpm: float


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


def load_segment(record_name: str = "100", duration_s: float = 30.0) -> tuple[np.ndarray, np.ndarray]:
    sampto = int(duration_s * ECG_FS)
    record = wfdb.rdrecord(record_name, pn_dir="mitdb", sampfrom=0, sampto=sampto, channels=[0])
    ann = wfdb.rdann(record_name, "atr", pn_dir="mitdb", sampfrom=0, sampto=sampto)
    clean = record.p_signal[:, 0].astype(np.float64)
    qrs = np.array([s for s, sym in zip(ann.sample, ann.symbol) if sym in QRS_SYMBOLS], dtype=np.int32)
    return clean, qrs


def generate_correlated_noise(clean_mv: np.ndarray, seed: int = 7) -> tuple[np.ndarray, np.ndarray, dict[str, float]]:
    rng = np.random.default_rng(seed)
    t = np.arange(clean_mv.size, dtype=np.float64) / ECG_FS
    noise_sos = signal.butter(3, [8.0, 20.0], btype="bandpass", fs=ECG_FS, output="sos")
    ref = signal.sosfilt(noise_sos, rng.standard_normal(clean_mv.size))
    ref /= np.max(np.abs(ref)) + 1e-12
    noise_path = np.array([0.9, 0.15], dtype=np.float64)
    correlated = signal.lfilter(noise_path, [1.0], ref)
    powerline = 0.005 * np.sin(2.0 * np.pi * 50.0 * t)
    primary_noise = 0.70 * correlated + powerline
    noisy = clean_mv + primary_noise
    meta = {
        "reference_band_hz": [8.0, 20.0],
        "powerline_amp_mv": 0.005,
        "noise_path": noise_path.tolist(),
    }
    return noisy, ref * 0.70, meta


def build_segment(record_name: str = "100", duration_s: float = 30.0, seed: int = 7) -> ECGAncSegment:
    clean_mv, qrs = load_segment(record_name, duration_s)
    noisy, reference, _ = generate_correlated_noise(clean_mv, seed=seed)
    return ECGAncSegment(
        record_name=record_name,
        fs=ECG_FS,
        clean_mv=clean_mv,
        noisy_primary_mv=noisy,
        reference_noise_mv=reference,
        qrs_reference_samples=qrs,
    )


def snr_db(reference: np.ndarray, estimate: np.ndarray) -> float:
    noise = estimate - reference
    return float(10.0 * np.log10(np.sum(reference**2) / (np.sum(noise**2) + 1e-12)))


def nlms(primary: np.ndarray, reference: np.ndarray, filter_len: int = ANC_FILTER_LEN, mu: float = 0.05, eps: float = 1e-6):
    weights = np.zeros(filter_len, dtype=np.float64)
    buf = np.zeros(filter_len, dtype=np.float64)
    enhanced = np.zeros_like(primary)
    estimated_noise = np.zeros_like(primary)
    for i in range(primary.size):
        buf[1:] = buf[:-1]
        buf[0] = reference[i]
        y = float(np.dot(weights, buf))
        e = primary[i] - y
        weights += (mu / (eps + float(np.dot(buf, buf)))) * e * buf
        estimated_noise[i] = y
        enhanced[i] = e
    return enhanced, estimated_noise, weights


def pan_tompkins(signal_mv: np.ndarray) -> QRSResult:
    bandpassed = signal.sosfilt(BANDPASS_SOS, signal_mv)
    derivative = signal.lfilter(DERIVATIVE_TAPS, [1.0], bandpassed)
    squared = derivative**2
    integrated = signal.lfilter(MWI_TAPS, [1.0], squared)
    threshold = float(np.mean(integrated) + 0.45 * np.std(integrated))
    peaks, _ = signal.find_peaks(integrated, distance=int(0.2 * ECG_FS), height=threshold)
    search = int(0.08 * ECG_FS)
    r_peaks = []
    for p in peaks:
        lo = max(0, p - search)
        hi = min(signal_mv.size, p + 1)
        r_peaks.append(lo + int(np.argmax(np.abs(bandpassed[lo:hi]))))
    r_peaks = np.array(r_peaks, dtype=np.int32)
    if r_peaks.size >= 2:
        mean_hr = float(np.mean(60.0 * ECG_FS / np.diff(r_peaks)))
    else:
        mean_hr = 0.0
    return QRSResult(bandpassed=bandpassed, integrated=integrated, r_peaks=r_peaks, threshold=threshold, mean_hr_bpm=mean_hr)


def evaluate(reference: np.ndarray, detected: np.ndarray, tolerance_ms: float = 150.0) -> DetectionEvaluation:
    tol = int(tolerance_ms / 1000.0 * ECG_FS)
    used = np.zeros(reference.size, dtype=bool)
    matched_errors = []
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
    return DetectionEvaluation(tp=tp, fp=fp, fn=fn, sensitivity=float(se), ppv=float(ppv), f1=float(f1), mean_abs_error_ms=mae_ms)


def normalize_for_q15(primary: np.ndarray, reference: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    peak = max(float(np.max(np.abs(primary))), float(np.max(np.abs(reference))), 1e-12)
    gain = 0.9 / peak
    return np.clip(primary * gain, -1.0, 1.0), np.clip(reference * gain, -1.0, 1.0), gain


def float_to_q15(x: np.ndarray) -> np.ndarray:
    return np.round(np.clip(x, -1.0, 1.0) * 32767.0).astype(np.int16)


def q15_to_float(x: np.ndarray) -> np.ndarray:
    return x.astype(np.float64) / 32768.0


def export_input_stream(primary_mv: np.ndarray, reference_mv: np.ndarray, output_dir: Path) -> dict[str, object]:
    output_dir.mkdir(parents=True, exist_ok=True)
    primary_norm, reference_norm, gain = normalize_for_q15(primary_mv, reference_mv)
    interleaved = np.empty(primary_norm.size * 2, dtype=np.int16)
    interleaved[0::2] = float_to_q15(primary_norm)
    interleaved[1::2] = float_to_q15(reference_norm)
    (output_dir / "input_q15.bin").write_bytes(interleaved.astype("<i2").tobytes())

    packets = []
    frame_samples = FRAME_LEN * 2
    for frame_id, start in enumerate(range(0, interleaved.size, frame_samples)):
        payload = interleaved[start : start + frame_samples]
        if payload.size < frame_samples:
            padded = np.zeros(frame_samples, dtype=np.int16)
            padded[: payload.size] = payload
            payload = padded
        payload_bytes = payload.astype("<i2").tobytes()
        header = struct.pack("<HHH", INPUT_SYNC_WORD, frame_id, len(payload_bytes))
        crc = crc16_ccitt(header + payload_bytes)
        packets.append(header + payload_bytes + struct.pack("<H", crc))
    stream_path = output_dir / "input_stream.bin"
    stream_path.write_bytes(b"".join(packets))

    meta = {
        "sample_rate_hz": ECG_FS,
        "frame_len": FRAME_LEN,
        "frame_count": len(packets),
        "sample_count": int(primary_mv.size),
        "input_gain_mv_to_unit": gain,
        "input_inverse_gain_unit_to_mv": 1.0 / gain,
    }
    (output_dir / "input_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


class StreamingANC:
    def __init__(self, filter_len: int = ANC_FILTER_LEN, mu: float = 0.05, eps: float = 1e-6):
        self.weights = np.zeros(filter_len, dtype=np.float64)
        self.buf = np.zeros(filter_len, dtype=np.float64)
        self.mu = mu
        self.eps = eps

    def process(self, primary: np.ndarray, reference: np.ndarray) -> np.ndarray:
        enhanced = np.zeros_like(primary)
        for i in range(primary.size):
            self.buf[1:] = self.buf[:-1]
            self.buf[0] = reference[i]
            y = float(np.dot(self.weights, self.buf))
            e = primary[i] - y
            self.weights += (self.mu / (self.eps + float(np.dot(self.buf, self.buf)))) * e * self.buf
            enhanced[i] = e
        return enhanced


class StreamingPanTompkins:
    def __init__(self):
        self.bandpass_zi = signal.sosfilt_zi(BANDPASS_SOS) * 0.0
        self.deriv_zi = np.zeros(DERIVATIVE_TAPS.size - 1, dtype=np.float64)
        self.mwi_zi = np.zeros(MWI_TAPS.size - 1, dtype=np.float64)
        self.sample_index = 0
        self.prev2 = 0.0
        self.prev1 = 0.0
        self.last_peak = -10**9
        self.signal_level = 0.0
        self.noise_level = 0.0
        self.threshold = 0.0
        self.warmup = ECG_FS
        self.rr = []
        self.latest_hr = 0.0

    def process(self, frame: np.ndarray) -> tuple[np.ndarray, int, float]:
        bandpassed, self.bandpass_zi = signal.sosfilt(BANDPASS_SOS, frame, zi=self.bandpass_zi)
        derivative, self.deriv_zi = signal.lfilter(DERIVATIVE_TAPS, [1.0], bandpassed, zi=self.deriv_zi)
        squared = derivative**2
        integrated, self.mwi_zi = signal.lfilter(MWI_TAPS, [1.0], squared, zi=self.mwi_zi)
        beat_flags = np.zeros(frame.size, dtype=np.uint8)
        for local_idx, value in enumerate(integrated):
            idx = self.sample_index + local_idx
            if idx < 2:
                self.prev2, self.prev1 = self.prev1, float(value)
                continue
            candidate_idx = idx - 1
            candidate_val = self.prev1
            is_peak = self.prev1 > self.prev2 and self.prev1 >= value
            if idx < self.warmup:
                if is_peak:
                    self.noise_level = 0.125 * candidate_val + 0.875 * self.noise_level
                if idx == self.warmup - 1:
                    self.signal_level = 0.35 * candidate_val
                    self.threshold = self.noise_level + 0.25 * (self.signal_level - self.noise_level)
            elif is_peak:
                if candidate_val > self.threshold and (candidate_idx - self.last_peak) > int(0.2 * ECG_FS):
                    flag_idx = min(frame.size - 1, max(0, candidate_idx - self.sample_index))
                    beat_flags[flag_idx] = 1
                    self.signal_level = 0.125 * candidate_val + 0.875 * self.signal_level
                    if self.last_peak > 0:
                        self.rr.append(candidate_idx - self.last_peak)
                        self.rr = self.rr[-8:]
                        self.latest_hr = 60.0 * ECG_FS / float(np.mean(self.rr))
                    self.last_peak = candidate_idx
                else:
                    self.noise_level = 0.125 * candidate_val + 0.875 * self.noise_level
                self.threshold = self.noise_level + 0.25 * (self.signal_level - self.noise_level)
            self.prev2, self.prev1 = self.prev1, float(value)
        self.sample_index += frame.size
        return beat_flags, int(beat_flags.sum()), float(self.latest_hr)


class StreamingBoardEmulator:
    def __init__(self):
        self.anc = StreamingANC()
        self.qrs = StreamingPanTompkins()

    def process_frame(self, frame_id: int, primary_q15: np.ndarray, reference_q15: np.ndarray) -> FrameResult:
        primary = q15_to_float(primary_q15)
        reference = q15_to_float(reference_q15)
        denoised = self.anc.process(primary, reference)
        beat_flags, beat_count, hr = self.qrs.process(denoised)
        return FrameResult(frame_id=frame_id, denoised_norm=denoised, beat_flags=beat_flags, beat_count=beat_count, latest_hr_bpm=hr)


def emulate_result_stream(input_stream: bytes, output_dir: Path) -> bytes:
    emulator = StreamingBoardEmulator()
    packets = []
    offset = 0
    while offset + INPUT_HEADER_SIZE + CRC_SIZE <= len(input_stream):
        sync_word, frame_id, payload_len = struct.unpack_from("<HHH", input_stream, offset)
        if sync_word != INPUT_SYNC_WORD:
            offset += 1
            continue
        packet_len = INPUT_HEADER_SIZE + payload_len + CRC_SIZE
        if offset + packet_len > len(input_stream):
            break
        packet = input_stream[offset : offset + packet_len]
        crc_recv = struct.unpack_from("<H", packet, INPUT_HEADER_SIZE + payload_len)[0]
        crc_calc = crc16_ccitt(packet[: INPUT_HEADER_SIZE + payload_len])
        if crc_recv != crc_calc:
            offset += 1
            continue
        payload = np.frombuffer(packet[INPUT_HEADER_SIZE : INPUT_HEADER_SIZE + payload_len], dtype="<i2").astype(np.int16)
        primary_q15 = payload[0::2]
        reference_q15 = payload[1::2]
        result = emulator.process_frame(frame_id, primary_q15, reference_q15)
        denoised_q15 = float_to_q15(result.denoised_norm)
        payload_bytes = (
            struct.pack("<Hf", result.beat_count, float(result.latest_hr_bpm))
            + denoised_q15.astype("<i2").tobytes()
            + result.beat_flags.astype(np.uint8).tobytes()
        )
        header = struct.pack("<HHH", RESULT_SYNC_WORD, frame_id, len(payload_bytes))
        crc = crc16_ccitt(header + payload_bytes)
        packets.append(header + payload_bytes + struct.pack("<H", crc))
        offset += packet_len
    stream = b"".join(packets)
    (output_dir / "board_result_stream.bin").write_bytes(stream)
    return stream


def parse_result_stream(result_stream: bytes, sample_count: int, inverse_gain: float) -> tuple[np.ndarray, np.ndarray, list[float]]:
    denoised = np.zeros(sample_count, dtype=np.float64)
    beat_indices = []
    hr_values = []
    offset = 0
    while offset + RESULT_HEADER_SIZE + CRC_SIZE <= len(result_stream):
        sync_word, frame_id, payload_len = struct.unpack_from("<HHH", result_stream, offset)
        if sync_word != RESULT_SYNC_WORD:
            offset += 1
            continue
        packet_len = RESULT_HEADER_SIZE + payload_len + CRC_SIZE
        if offset + packet_len > len(result_stream):
            break
        packet = result_stream[offset : offset + packet_len]
        crc_recv = struct.unpack_from("<H", packet, RESULT_HEADER_SIZE + payload_len)[0]
        crc_calc = crc16_ccitt(packet[: RESULT_HEADER_SIZE + payload_len])
        if crc_recv != crc_calc:
            offset += 1
            continue
        payload = memoryview(packet)[RESULT_HEADER_SIZE : RESULT_HEADER_SIZE + payload_len]
        _, hr = struct.unpack_from("<Hf", payload, 0)
        cursor = struct.calcsize("<Hf")
        den = np.frombuffer(payload[cursor : cursor + FRAME_LEN * 2], dtype="<i2").astype(np.int16)
        cursor += FRAME_LEN * 2
        flags = np.frombuffer(payload[cursor : cursor + FRAME_LEN], dtype=np.uint8)
        start = frame_id * FRAME_LEN
        stop = min(sample_count, start + FRAME_LEN)
        length = stop - start
        denoised[start:stop] = q15_to_float(den[:length]) * inverse_gain
        local_flags = np.where(flags[:length] > 0)[0]
        beat_indices.extend((start + local_flags).tolist())
        hr_values.append(float(hr))
        offset += packet_len
    return denoised, np.array(beat_indices, dtype=np.int32), hr_values
