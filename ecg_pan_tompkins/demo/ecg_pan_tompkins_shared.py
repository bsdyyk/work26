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
ECG_FRAME_LEN = 64
MWI_SAMPLES = 54
INPUT_SYNC_WORD = 0x55AA
RESULT_SYNC_WORD = 0xA55A
INPUT_HEADER_SIZE = 6
RESULT_HEADER_SIZE = 6
CRC_SIZE = 2
RESULT_FLAGS_LEN = ECG_FRAME_LEN
RESULT_PAYLOAD_SIZE = 2 + 4 + (ECG_FRAME_LEN * 2) + (ECG_FRAME_LEN * 2) + RESULT_FLAGS_LEN

# Butterworth band-pass, designed for 5-15 Hz at fs=360 Hz.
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
DERIVATIVE_TAPS = (np.array([-1.0, -2.0, 0.0, 2.0, 1.0], dtype=np.float64) * (ECG_FS / 8.0))
MWI_TAPS = np.ones(MWI_SAMPLES, dtype=np.float64) / MWI_SAMPLES
QRS_SYMBOLS = {
    "N",
    "L",
    "R",
    "A",
    "a",
    "J",
    "S",
    "V",
    "r",
    "F",
    "e",
    "j",
    "n",
    "E",
    "/",
    "f",
    "Q",
    "?",
}


@dataclass
class ECGSegment:
    record_name: str
    fs: int
    signal_clean_mv: np.ndarray
    qrs_reference_samples: np.ndarray
    annotation_symbols: list[str]


@dataclass
class PanTompkinsOfflineResult:
    noisy_mv: np.ndarray
    bandpassed: np.ndarray
    derivative: np.ndarray
    squared: np.ndarray
    integrated: np.ndarray
    integrated_peaks: np.ndarray
    r_peaks: np.ndarray
    threshold: float
    hr_bpm_per_peak: np.ndarray
    mean_hr_bpm: float


@dataclass
class PeakEvaluation:
    tp: int
    fp: int
    fn: int
    sensitivity: float
    positive_predictive_value: float
    f1_score: float
    mean_abs_error_ms: float
    matched_reference: np.ndarray
    matched_detected: np.ndarray


@dataclass
class EmulatedFrameResult:
    frame_id: int
    filtered_norm: np.ndarray
    integrated_norm: np.ndarray
    beat_flags: np.ndarray
    beat_count: int
    latest_hr_bpm: float
    peak_indices_global: list[int]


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


def load_mitdb_segment(
    record_name: str = "100",
    duration_s: float = 30.0,
    start_s: float = 0.0,
    channel: int = 0,
    pn_dir: str = "mitdb",
) -> ECGSegment:
    sampfrom = int(start_s * ECG_FS)
    sampto = sampfrom + int(duration_s * ECG_FS)

    record = wfdb.rdrecord(record_name, pn_dir=pn_dir, sampfrom=sampfrom, sampto=sampto, channels=[channel])
    annotation = wfdb.rdann(record_name, "atr", pn_dir=pn_dir, sampfrom=sampfrom, sampto=sampto)

    signal_clean_mv = record.p_signal[:, 0].astype(np.float64)
    qrs_samples: list[int] = []
    qrs_symbols: list[str] = []
    for sample, symbol in zip(annotation.sample, annotation.symbol):
        if symbol in QRS_SYMBOLS:
            qrs_samples.append(int(sample - sampfrom))
            qrs_symbols.append(symbol)

    return ECGSegment(
        record_name=record_name,
        fs=int(record.fs),
        signal_clean_mv=signal_clean_mv,
        qrs_reference_samples=np.array(qrs_samples, dtype=np.int32),
        annotation_symbols=qrs_symbols,
    )


def add_ecg_noise(
    clean_mv: np.ndarray,
    fs: int,
    seed: int = 7,
    baseline_amp_mv: float = 0.12,
    baseline_freq_hz: float = 0.33,
    powerline_amp_mv: float = 0.03,
    powerline_freq_hz: float = 50.0,
    emg_noise_std_mv: float = 0.02,
) -> tuple[np.ndarray, dict[str, float]]:
    rng = np.random.default_rng(seed)
    t = np.arange(clean_mv.size, dtype=np.float64) / fs

    baseline = baseline_amp_mv * np.sin(2.0 * np.pi * baseline_freq_hz * t)
    powerline = powerline_amp_mv * np.sin(2.0 * np.pi * powerline_freq_hz * t)
    emg = emg_noise_std_mv * rng.standard_normal(clean_mv.size)

    noisy_mv = clean_mv + baseline + powerline + emg
    noise_meta = {
        "baseline_amp_mv": baseline_amp_mv,
        "baseline_freq_hz": baseline_freq_hz,
        "powerline_amp_mv": powerline_amp_mv,
        "powerline_freq_hz": powerline_freq_hz,
        "emg_noise_std_mv": emg_noise_std_mv,
    }
    return noisy_mv, noise_meta


def run_offline_pan_tompkins(noisy_mv: np.ndarray, fs: int) -> PanTompkinsOfflineResult:
    bandpassed = signal.sosfilt(BANDPASS_SOS, noisy_mv)
    derivative = signal.lfilter(DERIVATIVE_TAPS, [1.0], bandpassed)
    squared = derivative**2
    integrated = signal.lfilter(MWI_TAPS, [1.0], squared)

    threshold = float(np.mean(integrated) + 0.45 * np.std(integrated))
    integrated_peaks, _ = signal.find_peaks(
        integrated,
        distance=int(0.2 * fs),
        height=threshold,
    )
    r_peaks = refine_r_locations(bandpassed, integrated_peaks, fs)
    hr_bpm_per_peak, mean_hr_bpm = compute_heart_rate(r_peaks, fs)

    return PanTompkinsOfflineResult(
        noisy_mv=noisy_mv,
        bandpassed=bandpassed,
        derivative=derivative,
        squared=squared,
        integrated=integrated,
        integrated_peaks=integrated_peaks,
        r_peaks=r_peaks,
        threshold=threshold,
        hr_bpm_per_peak=hr_bpm_per_peak,
        mean_hr_bpm=mean_hr_bpm,
    )


def refine_r_locations(bandpassed: np.ndarray, integrated_peaks: np.ndarray, fs: int) -> np.ndarray:
    search_radius = int(0.08 * fs)
    refined: list[int] = []
    for peak in integrated_peaks:
        lo = max(0, int(peak) - search_radius)
        hi = min(bandpassed.size, int(peak) + 1)
        if hi <= lo:
            continue
        refined.append(lo + int(np.argmax(np.abs(bandpassed[lo:hi]))))
    return np.array(refined, dtype=np.int32)


def compute_heart_rate(r_peaks: np.ndarray, fs: int) -> tuple[np.ndarray, float]:
    if r_peaks.size < 2:
        return np.array([], dtype=np.float64), 0.0
    rr_samples = np.diff(r_peaks).astype(np.float64)
    hr_bpm = 60.0 * fs / rr_samples
    return hr_bpm, float(np.mean(hr_bpm))


def evaluate_detection(reference: np.ndarray, detected: np.ndarray, fs: int, tolerance_ms: float = 150.0) -> PeakEvaluation:
    tolerance_samples = int((tolerance_ms / 1000.0) * fs)
    used = np.zeros(reference.size, dtype=bool)
    matched_reference: list[int] = []
    matched_detected: list[int] = []
    tp = 0

    for peak in detected:
        candidates = np.where((np.abs(reference - peak) <= tolerance_samples) & (~used))[0]
        if candidates.size == 0:
            continue
        best = int(candidates[np.argmin(np.abs(reference[candidates] - peak))])
        used[best] = True
        matched_reference.append(int(reference[best]))
        matched_detected.append(int(peak))
        tp += 1

    fp = int(detected.size - tp)
    fn = int(reference.size - tp)
    sensitivity = tp / (tp + fn) if (tp + fn) else 0.0
    ppv = tp / (tp + fp) if (tp + fp) else 0.0
    f1 = (2.0 * sensitivity * ppv / (sensitivity + ppv)) if (sensitivity + ppv) else 0.0

    if matched_reference:
        mae_ms = float(np.mean(np.abs(np.array(matched_detected) - np.array(matched_reference))) * 1000.0 / fs)
    else:
        mae_ms = 0.0

    return PeakEvaluation(
        tp=tp,
        fp=fp,
        fn=fn,
        sensitivity=float(sensitivity),
        positive_predictive_value=float(ppv),
        f1_score=float(f1),
        mean_abs_error_ms=mae_ms,
        matched_reference=np.array(matched_reference, dtype=np.int32),
        matched_detected=np.array(matched_detected, dtype=np.int32),
    )


def normalize_for_q15(signal_mv: np.ndarray) -> tuple[np.ndarray, float]:
    peak = float(np.max(np.abs(signal_mv)))
    gain = 0.9 / peak if peak > 0.0 else 1.0
    normalized = signal_mv * gain
    return np.clip(normalized, -1.0, 1.0), gain


def float_to_q15(x: np.ndarray) -> np.ndarray:
    clipped = np.clip(x, -1.0, 1.0)
    return np.round(clipped * 32767.0).astype(np.int16)


def q15_to_float(x: np.ndarray) -> np.ndarray:
    return x.astype(np.float64) / 32768.0


def split_into_frames(signal_q15: np.ndarray, frame_len: int = ECG_FRAME_LEN) -> np.ndarray:
    frame_count = int(np.ceil(signal_q15.size / frame_len))
    padded = np.zeros(frame_count * frame_len, dtype=np.int16)
    padded[: signal_q15.size] = signal_q15
    return padded.reshape(frame_count, frame_len)


def pack_input_frame(frame_id: int, samples_q15: np.ndarray) -> bytes:
    payload = samples_q15.astype("<i2", copy=False).tobytes()
    header = struct.pack("<HHH", INPUT_SYNC_WORD, frame_id & 0xFFFF, len(payload))
    crc = crc16_ccitt(header + payload)
    return header + payload + struct.pack("<H", crc)


def pack_result_frame(
    frame_id: int,
    filtered_norm: np.ndarray,
    integrated_norm: np.ndarray,
    beat_flags: np.ndarray,
    latest_hr_bpm: float,
    beat_count: int,
) -> bytes:
    filtered_q15 = float_to_q15(filtered_norm)
    integrated_q15 = float_to_q15(integrated_norm)
    payload = (
        struct.pack("<Hf", beat_count & 0xFFFF, float(latest_hr_bpm))
        + filtered_q15.astype("<i2", copy=False).tobytes()
        + integrated_q15.astype("<i2", copy=False).tobytes()
        + beat_flags.astype(np.uint8, copy=False).tobytes()
    )
    header = struct.pack("<HHH", RESULT_SYNC_WORD, frame_id & 0xFFFF, len(payload))
    crc = crc16_ccitt(header + payload)
    return header + payload + struct.pack("<H", crc)


def iter_input_packets(stream: bytes) -> Iterable[tuple[int, np.ndarray]]:
    offset = 0
    while offset + INPUT_HEADER_SIZE + CRC_SIZE <= len(stream):
        sync_word, frame_id, payload_len = struct.unpack_from("<HHH", stream, offset)
        if sync_word != INPUT_SYNC_WORD:
            offset += 1
            continue
        packet_len = INPUT_HEADER_SIZE + payload_len + CRC_SIZE
        if offset + packet_len > len(stream):
            break
        packet = stream[offset : offset + packet_len]
        crc_recv = struct.unpack_from("<H", packet, INPUT_HEADER_SIZE + payload_len)[0]
        crc_calc = crc16_ccitt(packet[: INPUT_HEADER_SIZE + payload_len])
        if crc_recv != crc_calc:
            offset += 1
            continue
        payload = packet[INPUT_HEADER_SIZE : INPUT_HEADER_SIZE + payload_len]
        samples = np.frombuffer(payload, dtype="<i2").astype(np.int16)
        yield frame_id, samples
        offset += packet_len


def iter_result_packets(stream: bytes) -> Iterable[EmulatedFrameResult]:
    offset = 0
    while offset + RESULT_HEADER_SIZE + CRC_SIZE <= len(stream):
        sync_word, frame_id, payload_len = struct.unpack_from("<HHH", stream, offset)
        if sync_word != RESULT_SYNC_WORD:
            offset += 1
            continue
        packet_len = RESULT_HEADER_SIZE + payload_len + CRC_SIZE
        if offset + packet_len > len(stream):
            break
        packet = stream[offset : offset + packet_len]
        crc_recv = struct.unpack_from("<H", packet, RESULT_HEADER_SIZE + payload_len)[0]
        crc_calc = crc16_ccitt(packet[: RESULT_HEADER_SIZE + payload_len])
        if crc_recv != crc_calc:
            offset += 1
            continue

        payload = memoryview(packet)[RESULT_HEADER_SIZE : RESULT_HEADER_SIZE + payload_len]
        beat_count, latest_hr_bpm = struct.unpack_from("<Hf", payload, 0)
        cursor = struct.calcsize("<Hf")
        filtered = np.frombuffer(payload[cursor : cursor + ECG_FRAME_LEN * 2], dtype="<i2").astype(np.int16)
        cursor += ECG_FRAME_LEN * 2
        integrated = np.frombuffer(payload[cursor : cursor + ECG_FRAME_LEN * 2], dtype="<i2").astype(np.int16)
        cursor += ECG_FRAME_LEN * 2
        flags = np.frombuffer(payload[cursor : cursor + RESULT_FLAGS_LEN], dtype=np.uint8).astype(np.uint8)
        yield EmulatedFrameResult(
            frame_id=frame_id,
            filtered_norm=q15_to_float(filtered),
            integrated_norm=q15_to_float(integrated),
            beat_flags=flags,
            beat_count=int(beat_count),
            latest_hr_bpm=float(latest_hr_bpm),
            peak_indices_global=[],
        )
        offset += packet_len


def export_stm32_input_stream(noisy_mv: np.ndarray, output_dir: Path, frame_len: int = ECG_FRAME_LEN) -> dict[str, object]:
    output_dir.mkdir(parents=True, exist_ok=True)
    normalized, gain = normalize_for_q15(noisy_mv)
    q15 = float_to_q15(normalized)
    float_path = output_dir / "ecg_input_float32.bin"
    q15_path = output_dir / "ecg_input_q15.bin"
    float_path.write_bytes(normalized.astype("<f4").tobytes())
    q15_path.write_bytes(q15.astype("<i2").tobytes())

    frames = split_into_frames(q15, frame_len)
    packets = [pack_input_frame(frame_id=i, samples_q15=frame) for i, frame in enumerate(frames)]
    stream_path = output_dir / "ecg_input_stream.bin"
    stream_path.write_bytes(b"".join(packets))

    meta = {
        "sample_rate_hz": ECG_FS,
        "frame_len": frame_len,
        "frame_count": int(frames.shape[0]),
        "sample_count": int(noisy_mv.size),
        "input_gain_mv_to_unit": gain,
        "input_inverse_gain_unit_to_mv": (1.0 / gain) if gain != 0.0 else 0.0,
        "float32_file": float_path.name,
        "q15_file": q15_path.name,
        "stream_file": stream_path.name,
        "input_packet_payload_bytes": int(frame_len * 2),
        "result_packet_payload_bytes": RESULT_PAYLOAD_SIZE,
    }
    (output_dir / "ecg_input_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


class StreamingPanTompkinsBoardEmulator:
    def __init__(self, fs: int = ECG_FS, frame_len: int = ECG_FRAME_LEN):
        self.fs = fs
        self.frame_len = frame_len
        self.bandpass_zi = signal.sosfilt_zi(BANDPASS_SOS) * 0.0
        self.deriv_zi = np.zeros(DERIVATIVE_TAPS.size - 1, dtype=np.float64)
        self.mwi_zi = np.zeros(MWI_TAPS.size - 1, dtype=np.float64)

        self.sample_index = 0
        self.last_peak_index = -10**9
        self.prev2 = 0.0
        self.prev1 = 0.0
        self.signal_level = 0.0
        self.noise_level = 0.0
        self.threshold = 0.0
        self.warmup_samples = fs
        self.warmup_peaks: list[float] = []
        self.refractory_samples = int(0.2 * fs)
        self.recent_rr: list[int] = []
        self.latest_hr_bpm = 0.0

    def process_frame_q15(self, frame_id: int, samples_q15: np.ndarray) -> EmulatedFrameResult:
        input_norm = q15_to_float(samples_q15)
        bandpassed, self.bandpass_zi = signal.sosfilt(BANDPASS_SOS, input_norm, zi=self.bandpass_zi)
        derivative, self.deriv_zi = signal.lfilter(DERIVATIVE_TAPS, [1.0], bandpassed, zi=self.deriv_zi)
        squared = derivative**2
        integrated, self.mwi_zi = signal.lfilter(MWI_TAPS, [1.0], squared, zi=self.mwi_zi)

        beat_flags = np.zeros(self.frame_len, dtype=np.uint8)
        peak_indices_global: list[int] = []

        for local_idx, sample in enumerate(integrated):
            current_index = self.sample_index + local_idx
            detected = self._process_detector_sample(float(sample), current_index)
            if detected is not None:
                beat_global_index = max(self.sample_index, detected)
                flag_index = min(self.frame_len - 1, max(0, beat_global_index - self.sample_index))
                beat_flags[flag_index] = 1
                peak_indices_global.append(beat_global_index)

        self.sample_index += self.frame_len
        return EmulatedFrameResult(
            frame_id=frame_id,
            filtered_norm=bandpassed,
            integrated_norm=integrated,
            beat_flags=beat_flags,
            beat_count=int(beat_flags.sum()),
            latest_hr_bpm=float(self.latest_hr_bpm),
            peak_indices_global=peak_indices_global,
        )

    def _process_detector_sample(self, current_value: float, current_index: int) -> int | None:
        detected_peak: int | None = None
        if current_index < 2:
            self.prev2, self.prev1 = self.prev1, current_value
            return None

        candidate_index = current_index - 1
        candidate_value = self.prev1
        is_local_peak = self.prev1 > self.prev2 and self.prev1 >= current_value

        if current_index < self.warmup_samples:
            if is_local_peak:
                self.warmup_peaks.append(candidate_value)
                self.noise_level = 0.125 * candidate_value + 0.875 * self.noise_level
            if current_index == self.warmup_samples - 1:
                if self.warmup_peaks:
                    warm = np.asarray(self.warmup_peaks, dtype=np.float64)
                    self.signal_level = 0.35 * float(np.max(warm))
                    self.noise_level = 0.5 * float(np.median(warm))
                    self.threshold = self.noise_level + 0.25 * (self.signal_level - self.noise_level)
        else:
            if is_local_peak:
                if candidate_value > self.threshold and (candidate_index - self.last_peak_index) > self.refractory_samples:
                    detected_peak = candidate_index
                    self.signal_level = 0.125 * candidate_value + 0.875 * self.signal_level
                    if self.last_peak_index > 0:
                        rr = candidate_index - self.last_peak_index
                        self.recent_rr.append(rr)
                        self.recent_rr = self.recent_rr[-8:]
                        self.latest_hr_bpm = 60.0 * self.fs / float(np.mean(self.recent_rr))
                    self.last_peak_index = candidate_index
                else:
                    self.noise_level = 0.125 * candidate_value + 0.875 * self.noise_level
                self.threshold = self.noise_level + 0.25 * (self.signal_level - self.noise_level)

        self.prev2, self.prev1 = self.prev1, current_value
        return detected_peak


def emulate_result_stream(input_stream: bytes) -> bytes:
    emulator = StreamingPanTompkinsBoardEmulator()
    packets: list[bytes] = []
    for frame_id, samples in iter_input_packets(input_stream):
        result = emulator.process_frame_q15(frame_id=frame_id, samples_q15=samples)
        packets.append(
            pack_result_frame(
                frame_id=frame_id,
                filtered_norm=result.filtered_norm,
                integrated_norm=result.integrated_norm,
                beat_flags=result.beat_flags,
                latest_hr_bpm=result.latest_hr_bpm,
                beat_count=result.beat_count,
            )
        )
    return b"".join(packets)
